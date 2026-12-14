"""A4 Phase 2 tests: web-facing StudyService.run_research_agent, persistence, degradation, and app.py compile."""
from __future__ import annotations

import json
import py_compile
import threading
from pathlib import Path
from types import SimpleNamespace

from finance_lab.llm_client import LLMServiceError
from finance_lab.replay import verify_bundle
from finance_lab.samples import load_sample
from finance_lab.storage import get_snapshot_coverage, import_snapshot
from finance_lab.study_service import DuckDBStudyStore, StudyService


class _MockAgentLLMClient:
    config = SimpleNamespace(model='mock-agent-model')

    def __init__(self, responses: list[dict] | None = None, *, fail: bool = False) -> None:
        self._responses = list(responses or [])
        self._fail = fail
        self.calls = 0

    def complete_json(self, system_prompt, user_payload, *, prompt_version='test'):
        self.calls += 1
        if self._fail:
            raise LLMServiceError('service_down', 'simulated web agent outage')
        if self._responses:
            parsed = self._responses.pop(0)
        else:
            parsed = {'action': 'stop', 'skill_id': 'research_writing', 'reason': 'done'}
        return {
            'parsed': parsed,
            'meta': {'model': self.config.model, 'prompt_version': prompt_version, 'raw_text': json.dumps(parsed)},
        }


def _confirm_demo_compare(svc: StudyService, session_id: str, sid: str, ctx: dict) -> dict:
    q = '2023年制造业里，应收账款增速减营收增速大于0个百分点的公司，次年ROA更容易下降吗？'
    parsed = svc.parse_question(session_id, snapshot_id=sid, dataset_key='demo', context=ctx, question=q, mode='rule')
    assert parsed['candidate']['status'].startswith('executable')
    return svc.confirm_and_execute(
        session_id,
        snapshot_id=sid,
        dataset_key='demo',
        context=ctx,
        candidate_digest=parsed['candidate_digest'],
        operation_id=parsed['operation_id'],
        expected_revision=parsed['expected_revision'],
    )


def test_a4_stage2_web_agent_mandatory_only_cancel_and_degraded(tmp_path: Path) -> None:
    db = tmp_path / 'a4_stage2.duckdb'
    blob, _, meta = load_sample('demo')
    sid = import_snapshot(db, blob, meta, sample_key='demo', owner_session='s_web')['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id='s_web')
    svc = StudyService(DuckDBStudyStore(db))
    conf = _confirm_demo_compare(svc, 's_web', sid, ctx)
    study_id = conf['study_id']
    primary_rid = conf['executions'][-1]['e1']['result_id']

    steps_seen: list[str] = []
    res_mand = svc.run_research_agent(
        's_web',
        study_id=study_id,
        snapshot_id=sid,
        dataset_key='demo',
        context=ctx,
        enable_model_exploration=False,
        on_step=steps_seen.append,
    )
    assert res_mand['run_mode'] == 'mandatory_only'
    assert res_mand['stop_reason'] == 'mandatory_checks_completed'
    assert res_mand['mandatory_checks']['primary_result_id'] == primary_rid
    assert len(svc.list_mandatory_checks('s_web', study_id=study_id)) == 1
    assert steps_seen

    cancel_ev = threading.Event()
    cancel_ev.set()
    res_cancel = svc.run_research_agent(
        's_web',
        study_id=study_id,
        snapshot_id=sid,
        dataset_key='demo',
        context=ctx,
        enable_model_exploration=True,
        cancel_event=cancel_ev,
    )
    assert res_cancel['stop_reason'] == 'cancelled_by_user'
    assert res_cancel['mandatory_checks']['run_id'] == res_mand['mandatory_checks']['run_id']

    res_deg = svc.run_research_agent(
        's_web',
        study_id=study_id,
        snapshot_id=sid,
        dataset_key='demo',
        context=ctx,
        enable_model_exploration=True,
        llm_client=_MockAgentLLMClient(fail=True),
    )
    assert res_deg['degraded_mode'] is True
    assert res_deg['run_mode'] in ('degraded_rule', 'degraded_fallback')
    assert res_deg['mandatory_checks']['completed_count'] == 2

    # Parent execution for follow-up remains the user's confirmed primary execution
    ws = svc.open_workspace('s_web', snapshot_id=sid, dataset_key='demo', study_id=study_id)
    assert ws['last_result_id'] == primary_rid
    assert ws['parent_execution']['e1']['result_id'] == primary_rid


def test_a4_stage2_web_agent_exploration_persistence_and_replay(tmp_path: Path) -> None:
    db = tmp_path / 'a4_stage2_exp.duckdb'
    blob, _, meta = load_sample('demo')
    sid = import_snapshot(db, blob, meta, sample_key='demo', owner_session='s_exp')['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id='s_exp')
    svc = StudyService(DuckDBStudyStore(db))
    conf = _confirm_demo_compare(svc, 's_exp', sid, ctx)
    study_id = conf['study_id']
    primary_plan = conf['executions'][-1]['plan']

    alt_plan = {
        **primary_plan,
        'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'ge', 'threshold_pp': 5},
    }
    mock_llm = _MockAgentLLMClient(
        responses=[
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'check_type': 'threshold_sensitivity',
                'reason': '检查 >=5 个百分点的敏感性',
                'expected_criterion': '观察组与对照组事件率差值方向',
                'tool_name': 'group_compare',
                'params': {'plan': alt_plan, 'exclude_codes': []},
            },
            {'action': 'stop', 'skill_id': 'research_writing', 'reason': '已完成探索'},
        ]
    )
    res = svc.run_research_agent(
        's_exp',
        study_id=study_id,
        snapshot_id=sid,
        dataset_key='demo',
        context=ctx,
        max_extra_rounds=1,
        max_calls=12,
        enable_model_exploration=True,
        llm_client=mock_llm,
    )
    assert res['run_mode'] == 'model'
    assert res['degraded_mode'] is False
    assert (res['supporting_evidence'] or res['contrary_evidence'] or res['alternative_perspective_evidence'])

    # Reopen from a brand new StudyService instance and verify persisted agent_run + export + replay
    svc2 = StudyService(DuckDBStudyStore(db))
    loaded = svc2.get_latest_agent_run('s_exp', study_id=study_id)
    assert loaded is not None and loaded['run_id'] == res['run_id']
    exp = svc2.export_study('s_exp', study_id=study_id)
    assert '必跑检查清单' in exp['report_md']
    assert '证据分类与敏感性解读' in exp['report_md']
    zp = tmp_path / 'a4_stage2_bundle.zip'
    zp.write_bytes(exp['zip_bytes'])
    v = verify_bundle(zp)
    assert v['ok'] is True, v


def test_app_py_compiles() -> None:
    app_path = Path(__file__).resolve().parents[1] / 'app.py'
    py_compile.compile(str(app_path), doraise=True)


def test_app_five_tasks_interactive_export_flow(tmp_path: Path, monkeypatch) -> None:
    from streamlit.testing.v1 import AppTest

    cases = [
        ('a4_run_agent_btn', '2023年应收比营收增速快，次年ROA更容易下降吗'),
        ('a4_run_mandatory_btn', '2023年应收比营收增速快，次年ROA更容易下降吗'),
        ('a4_run_agent_btn', '2024年汾酒的毛利率在行业里排第几'),
        ('a4_run_agent_btn', '2024年毛利率高于60%且资产负债率低于30%的公司有哪些'),
        ('a4_run_agent_btn', '对茅台做2023到2024年杜邦分解'),
        ('a4_run_agent_btn', '茅台2022到2024年毛利率怎么变的'),
    ]
    for idx, (btn_key, question) in enumerate(cases):
        monkeypatch.setenv('FINANCE_LAB_DB', str(tmp_path / f'web_{idx}.db'))
        app = AppTest.from_file('app.py', default_timeout=80).run()
        app.radio[0].set_value('c15').run()
        app.text_input(key='nl_question').set_value(question)
        for k in ['nl_parse_btn', 'nl_confirm_btn', 'r1_generate_btn', btn_key, 'r1_generate_btn']:
            app.button(key=k).click().run()
            assert not app.exception, f'{question} @ {k}: {app.exception}'
            assert not app.error, f'{question} @ {k}: {app.error}'
            if k == 'r1_generate_btn':
                bundle = app.session_state['r1_report_bundle']
                assert bundle is not None, f'missing bundle for {question}'
                zp = tmp_path / f'web_{idx}.zip'
                zp.write_bytes(bundle['zip_bytes'])
                assert verify_bundle(zp)['ok'] is True
        assert '必跑检查清单' in app.session_state['r1_report_bundle']['report_md']
