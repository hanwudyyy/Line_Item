import json
from copy import deepcopy
from pathlib import Path

import duckdb
import pytest

from finance_lab.agent import ResearchAgent, run_research_session
from finance_lab.evidence import create_study, get_result_record
from finance_lab.intent import interpret_question
from finance_lab.llm_client import LLMClient, LLMConfig, LLMServiceError
from finance_lab.samples import load_sample
from finance_lab.skills import SKILLS_VERSION, get_skill, list_skills, select_skills_for_stage
from finance_lab.storage import get_snapshot_coverage, import_snapshot


def _setup_snapshot(tmp_path, sample_key: str = 'demo', session_id: str = 'sess_c2'):
    db = tmp_path / f'{sample_key}_c2.duckdb'
    blob, _, meta = load_sample(sample_key)
    snap = import_snapshot(db, blob, meta, sample_key=sample_key, owner_session=session_id)
    sid = snap['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id=session_id)
    return db, sid, ctx


def test_c2_research_skills_contract():
    skills = list_skills()
    assert len(skills) == 6
    expected_ids = {
        'financial_semantics',
        'research_design',
        'eda',
        'statistical_analysis',
        'robustness_critique',
        'research_writing',
    }
    assert {s['skill_id'] for s in skills} == expected_ids
    for sk in skills:
        assert sk['version'] == SKILLS_VERSION
        assert sk['trigger'] and sk['methods'] and sk['counterexamples'] and sk['exit_conditions']
        assert len(sk['test_cases']) >= 2
    assert get_skill('eda')['stage'] == 'explore'
    assert select_skills_for_stage('primary')


def test_c2_unconfirmed_primary_plan_refused(tmp_path):
    db, sid, ctx = _setup_snapshot(tmp_path, 'demo')
    intent = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)

    agent = ResearchAgent(db, session_id='sess_c2', snapshot_id=sid)
    with pytest.raises(ValueError, match='未经用户确认'):
        agent.run(intent, confirmed=False)

    with duckdb.connect(str(db), read_only=True) as con:
        assert con.execute('SELECT COUNT(*) FROM studies').fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM plans').fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM results').fetchone()[0] == 0


def test_c2_demo_six_company_full_loop_and_counterexamples(tmp_path):
    db, sid, ctx = _setup_snapshot(tmp_path, 'demo')
    q = '制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？'
    intent = interpret_question(q, ctx)

    out = run_research_session(
        db,
        session_id='sess_c2',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        question=q,
        chart_dir=tmp_path / 'charts',
    )

    assert out['run_mode'] == 'offline_heuristic'
    assert out['stop_reason'] == 'max_extra_rounds_reached'
    assert out['degraded_mode'] is False
    assert out['budget']['used_calls'] <= 12

    # Step 1: primary 2/3 vs 1/3 (ea6adbd58d620bf1), followed by 3 exploratory checks
    steps = out['steps']
    assert len(steps) == 4
    assert steps[0]['is_primary'] is True and steps[0]['exploratory'] is False
    assert [(g['down'], g['n']) for g in steps[0]['groups']] == [(2, 3), (1, 3)]
    assert all(s['is_primary'] is False and s['exploratory'] is True and s['parent_plan_id'] == out['primary_plan_id'] for s in steps[1:])

    # Threshold >=10pp finds only 丙 moving & diff disappearing -> contrary_evidence
    step_th = next(s for s in steps[1:] if s['check_type'] == 'threshold_sensitivity')
    assert [m['name'] for m in step_th['moved_companies']] == ['丙']
    assert [(g['down'], g['n']) for g in step_th['groups']] == [(1, 2), (2, 4)]

    # Leave-one-out removes 003 (丙) -> 1/2 vs 1/3 (~16.67pp)
    step_loo = next(s for s in steps[1:] if s['check_type'] == 'leave_one_out')
    assert step_loo['removed_codes'] == ['003']
    assert step_loo['group_diff_pp'] == pytest.approx(100 / 6)

    # Contrary & alternative evidence cleanly separated (net_margin NOT misclassified as contrary reversal)
    assert any(c['check_type'] == 'threshold_sensitivity' and c['diff_disappeared'] for c in out['contrary_evidence'])
    assert any(a['check_type'] == 'alternative_outcome_metric' and a['comparable'] is False for a in out['alternative_perspective_evidence'])

    # Single base year 2023 explicitly recorded as skipped cross-year check
    assert any(s['check'] == 'cross_year_recompute' for s in out['skipped_checks'])

    # Charts generated and linked to files
    assert len(out['charts']) >= 2
    assert all(Path(c['chart_path']).exists() and Path(c['table_path']).exists() for c in out['charts'])

    # DB plans retain is_primary & parent_plan_id integrity
    with duckdb.connect(str(db), read_only=True) as con:
        plan_flags = con.execute(
            'SELECT plan_id, parent_plan_id, is_primary FROM plans WHERE study_id = ? ORDER BY created_at ASC',
            [out['study_id']],
        ).fetchall()
    assert plan_flags[0] == (out['primary_plan_id'], None, True)
    assert all(row[1] == out['primary_plan_id'] and row[2] is False for row in plan_flags[1:])


def test_c2_annual_two_companies_triggers_small_sample_stop(tmp_path):
    db, sid, ctx = _setup_snapshot(tmp_path, 'annual')
    q = '2023年白酒样本中，应收增速减营收增速大于0个百分点的企业，次年ROA更容易下降吗？'
    intent = interpret_question(q, ctx)

    out = run_research_session(
        db,
        session_id='sess_c2',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        question=q,
    )
    assert out['stop_reason'] == 'small_sample_stop'
    assert len(out['steps']) == 1
    assert len(out['per_company_summary']) == 2
    assert {c['code'] for c in out['per_company_summary']} == {'600519', '600809'}


def test_c2_model_driven_checks_and_harness_blocks_disallowed_actions(tmp_path):
    db, sid, ctx = _setup_snapshot(tmp_path, 'demo')
    q = '制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？'
    intent = interpret_question(q, ctx)

    responses = iter(
        [
            json.dumps(
                {
                    'action': 'run_check',
                    'skill_id': 'eda',
                    'reason': '尝试联网检索公司新闻',
                    'expected_criterion': '外部信息',
                    'tool_name': 'web_fetch',
                    'params': {'url': 'https://example.com'},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    'action': 'run_check',
                    'skill_id': 'robustness_critique',
                    'reason': '检查至少10个百分点门槛下的换组情况',
                    'expected_criterion': '仅丙换组且差异消失',
                    'tool_name': 'group_compare',
                    'params': {'year': 2023, 'industry': '制造业', 'op': 'ge', 'threshold_pp': 10, 'is_primary': True},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    'action': 'stop',
                    'reason': '已观察到阈值敏感性反例，终止进一步探索',
                },
                ensure_ascii=False,
            ),
        ]
    )

    def mock_transport(_url, _headers, _payload, _timeout):
        return {'choices': [{'message': {'content': next(responses)}}]}

    client = LLMClient(
        LLMConfig('mock', 'https://offline.invalid', 'k', 'mock-c2'),
        transport=mock_transport,
    )

    out = run_research_session(
        db,
        session_id='sess_c2',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        question=q,
        llm_client=client,
    )

    assert out['stop_reason'] == 'model_stopped'
    assert out['degraded_mode'] is False
    assert len(client.call_logs) == 3

    # Disallowed web_fetch was intercepted and retained in failed_checks + DB calls
    assert len(out['failed_checks']) == 1
    assert out['failed_checks'][0]['error_code'] == 'disallowed_tool'

    # Valid follow-up had is_primary forced to False by Harness and landed in contrary_evidence
    assert len(out['steps']) == 2
    assert out['steps'][1]['is_primary'] is False and out['steps'][1]['exploratory'] is True
    assert out['steps'][1]['parent_plan_id'] == out['primary_plan_id']
    assert out['contrary_evidence'][0]['diff_disappeared'] is True


def test_c2_model_service_error_degrades_gracefully_keeping_primary(tmp_path):
    db, sid, ctx = _setup_snapshot(tmp_path, 'demo')
    q = '制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？'
    intent = interpret_question(q, ctx)

    def failing_transport(_url, _headers, _payload, _timeout):
        raise LLMServiceError('timeout', '模拟模型服务超时')

    client = LLMClient(
        LLMConfig('mock', 'https://offline.invalid', 'k', 'mock-c2'),
        transport=failing_transport,
    )

    out = run_research_session(
        db,
        session_id='sess_c2',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        question=q,
        llm_client=client,
    )

    assert out['degraded_mode'] is True
    assert out['run_mode'] == 'degraded_fallback'
    assert out['stop_reason'] == 'model_unavailable_fallback'
    assert 'timeout' in (out['service_error'] or '')
    assert out['primary_result_id'] is not None
    # Primary result remains intact & readable offline in E1
    rec = get_result_record(db, out['primary_result_id'], session_id='sess_c2')
    assert rec['summary']['result_id_v01'] == 'ea6adbd58d620bf1'


def test_c2_study_budget_persists_across_restarts_and_cancel(tmp_path):
    db, sid, ctx = _setup_snapshot(tmp_path, 'demo')
    q = '制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？'
    intent = interpret_question(q, ctx)

    study_id = create_study(db, session_id='sess_c2', question=q, snapshot_id=sid)

    # Pre-seed budget consumption of 2 calls on first agent (max_calls=4 -> allows inspect + primary = 2 calls)
    agent1 = ResearchAgent(
        db,
        session_id='sess_c2',
        snapshot_id=sid,
        study_id=study_id,
        max_extra_rounds=0,
        max_calls=4,
    )
    out1 = agent1.run(intent, confirmed=True, question=q)
    assert out1['primary_result_id'] is not None
    assert out1['budget']['used_calls'] == 2

    # Second agent instance on same study_id inherits DB calls (2 already used, max_calls=3 -> 1 call left -> budget_exhausted on primary)
    agent2 = ResearchAgent(
        db,
        session_id='sess_c2',
        snapshot_id=sid,
        study_id=study_id,
        max_extra_rounds=2,
        max_calls=3,
    )
    out2 = agent2.run(intent, confirmed=True, question=q)
    assert out2['stop_reason'] == 'budget_exhausted'
    assert out2['budget']['used_calls'] >= 3

    # Cancelled agent stops before running any tools
    agent3 = ResearchAgent(db, session_id='sess_c2', snapshot_id=sid)
    agent3.cancel('测试手动中止')
    out3 = agent3.run(intent, confirmed=True, question=q)
    assert out3['stop_reason'] == 'cancelled'
    assert out3['steps'] == []


def _run_scripted_agent(tmp_path, actions, *, max_calls: int = 12):
    db, sid, ctx = _setup_snapshot(tmp_path, 'demo')
    q = '制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？'
    intent = interpret_question(q, ctx)
    captured_prompts: list[dict] = []
    stop_msg = {'action': 'stop', 'reason': '脚本结束'}
    script = iter(actions + [stop_msg])

    def transport(_url, _headers, payload, _timeout):
        prompt_obj = json.loads(payload['messages'][-1]['content'])
        captured_prompts.append(prompt_obj)
        nxt = next(script, stop_msg)
        ans = nxt(prompt_obj) if callable(nxt) else nxt
        return {'choices': [{'message': {'content': json.dumps(ans, ensure_ascii=False)}}]}

    client = LLMClient(LLMConfig('mock', 'https://offline.invalid', 'k', 'mock-c2'), transport=transport)
    out = ResearchAgent(db, session_id='sess_c2', snapshot_id=sid, llm_client=client, max_calls=max_calls).run(
        intent, confirmed=True, question=q
    )
    return db, sid, out, captured_prompts


def test_c2_model_observes_describe_and_comparability_feedback(tmp_path):
    # 1. Model sees describe stats in completed_steps[-1]['output_summary'] and acts on it
    def react_to_describe(prompt_obj):
        last_step = prompt_obj['completed_steps'][-1]
        if (last_step.get('output_summary') or {}).get('stats'):
            return {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '观察到分布中位数与极值后收紧至10pp',
                'expected_criterion': '检验边界企业换组',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', 'op': 'ge', 'threshold_pp': 10},
            }
        return {'action': 'stop', 'reason': '未获得统计摘要'}

    _, _, out_desc, prompts_desc = _run_scripted_agent(
        tmp_path / 'desc',
        [
            {
                'action': 'run_check',
                'skill_id': 'eda',
                'reason': '先看分组指标分布',
                'expected_criterion': '获取均值与极值',
                'tool_name': 'describe',
                'params': {'year': 2023, 'industry': '制造业'},
            },
            react_to_describe,
        ],
    )
    assert out_desc['steps'][1]['output_summary']['stats'] is not None
    assert prompts_desc[1]['completed_steps'][-1]['output_summary']['stats'] is not None
    assert out_desc['contrary_evidence'][0]['diff_disappeared'] is True

    # 2. Model sees comparable=False feedback when switching outcome metric
    _, _, out_comp, prompts_comp = _run_scripted_agent(
        tmp_path / 'comp',
        [
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '改看销售净利率',
                'expected_criterion': '检验不同盈利口径',
                'tool_name': 'group_compare',
                'params': {
                    'year': 2023,
                    'industry': '制造业',
                    'outcome': {'metric': 'net_margin', 'event': 'decrease', 'horizon': 1},
                },
            }
        ],
    )
    assert out_comp['alternative_perspective_evidence']
    assert not out_comp['contrary_evidence'] and not out_comp['supporting_evidence']
    assert prompts_comp[1]['completed_steps'][-1]['comparison']['comparable'] is False


def test_c2_empty_group_goes_to_inconclusive_evidence(tmp_path):
    _, _, out, _ = _run_scripted_agent(
        tmp_path,
        [
            {
                'action': 'run_check',
                'skill_id': 'statistical_analysis',
                'reason': '测试极高阈值',
                'expected_criterion': '检查是否出现空组',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', 'op': 'ge', 'threshold_pp': 200},
            }
        ],
    )
    assert len(out['inconclusive_evidence']) == 1
    assert out['inconclusive_evidence'][0]['empty_group'] is True
    assert not out['contrary_evidence'] and not out['supporting_evidence']


def test_c2_duplicate_primary_plan_and_flat_params_deduplicated(tmp_path):
    _, _, out_full, _ = _run_scripted_agent(
        tmp_path / 'full',
        [
            lambda p: {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '重复提交完整主方案',
                'expected_criterion': '验证去重拦截',
                'tool_name': 'group_compare',
                'params': {'plan': deepcopy(p['primary_plan'])},
            }
        ],
    )
    assert not out_full['supporting_evidence']
    assert any(s.get('check') == 'duplicate_group_compare' for s in out_full['skipped_checks'])

    _, _, out_flat, _ = _run_scripted_agent(
        tmp_path / 'flat',
        [
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '以平铺参数重复主方案',
                'expected_criterion': '验证平铺等价去重',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', 'op': 'gt', 'threshold_pp': 0},
            }
        ],
    )
    assert not out_flat['supporting_evidence']
    assert any(s.get('check') == 'duplicate_group_compare' for s in out_flat['skipped_checks'])


def test_c2_bad_proposal_types_and_budget_pair_reservation(tmp_path):
    # Invalid params list rejected cleanly without AttributeError
    _, _, out_bad, _ = _run_scripted_agent(
        tmp_path / 'bad',
        [
            {
                'action': 'run_check',
                'skill_id': 'eda',
                'reason': '类型错误响应',
                'tool_name': 'group_compare',
                'params': ['not', 'a', 'dict'],
            }
        ],
    )
    assert out_bad['primary_result_id'] is not None
    assert any(f.get('error_code') == 'invalid_proposal_type' for f in out_bad['failed_checks'])

    # Budget=3: inspect(1) + primary(1) -> 1 left (<2 required for group_compare+compare_results)
    _, _, out_bgt, _ = _run_scripted_agent(
        tmp_path / 'bgt',
        [
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '预算仅余1次时尝试补充比较',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', 'op': 'ge', 'threshold_pp': 10},
            }
        ],
        max_calls=3,
    )
    assert out_bgt['budget']['used_calls'] <= 3
    assert out_bgt['stop_reason'] == 'budget_exhausted'
    assert out_bgt['skipped_checks']


def test_c2_lower_tail_offline_tightening_and_nearest_boundary(tmp_path):
    db, sid, ctx = _setup_snapshot(tmp_path, 'demo')
    base = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    lower = interpret_question('改为低于五个百分点', ctx, parent_plan=base['plan'], parent_plan_id='P01')
    assert lower['plan']['group_by']['op'] == 'lt' and lower['plan']['group_by']['threshold_pp'] == 5

    out = ResearchAgent(db, session_id='sess_c2', snapshot_id=sid).run(lower, confirmed=True)
    by_type = {s.get('check_type'): s for s in out['steps']}

    th_rec = get_result_record(db, by_type['threshold_sensitivity']['result_id'], session_id='sess_c2')
    th_gb = th_rec['params']['group_by']
    assert th_gb['op'] in ('lt', 'le') and th_gb['threshold_pp'] < 5

    # Nearest observed member to threshold 5 among {004: 0, 005: -5, 006: -10} is 004 (丁)
    assert by_type['leave_one_out']['removed_codes'] == ['004']


@pytest.mark.parametrize(
    'bad_patch',
    [
        {'threshold_pp': '百分之十'},
        {'outcome': {'metric': 'roa', 'horizon': [1], 'event': 'decrease'}},
        {'group_by': ['invalid']},
    ],
    ids=['str_threshold', 'list_horizon', 'list_group_by'],
)
def test_c2_malformed_group_compare_params_fail_cleanly_before_dedup(tmp_path, bad_patch):
    _, _, out, _ = _run_scripted_agent(
        tmp_path,
        [
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '非法字段请求应先被参数校验拦截',
                'expected_criterion': '不应抛出异常或误判为重复',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', **bad_patch},
            },
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '随后执行合法10pp敏感性检查',
                'expected_criterion': '丙换组且差异消失',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', 'op': 'ge', 'threshold_pp': 10},
            },
        ],
    )
    assert out['primary_result_id'] is not None
    assert len(out['failed_checks']) == 1
    assert out['failed_checks'][0]['error_code'] in ('invalid_params', 'invalid_plan')
    assert not out['supporting_evidence']
    assert not any(s.get('check') == 'duplicate_group_compare' for s in out['skipped_checks'])
    assert len(out['steps']) == 2 and out['contrary_evidence'][0]['diff_disappeared'] is True


def test_c2_exclusion_unmatched_and_partial_match_tracking(tmp_path):
    # 1. Completely unmatched exclude_codes=['999999'] must be skipped and never generate supporting_evidence
    _, _, out_none, _ = _run_scripted_agent(
        tmp_path / 'none',
        [
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '尝试移除不存在企业',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', 'exclude_codes': ['999999']},
            }
        ],
    )
    assert not out_none['supporting_evidence']
    assert len(out_none['steps']) == 1
    assert any(
        s.get('check') == 'exclusion_no_match' and s.get('unmatched_exclude_codes') == ['999999']
        for s in out_none['skipped_checks']
    )

    # 2. Partial match ['003', '999999'] removes actual '003' and explicitly warns about '999999'
    _, _, out_partial, _ = _run_scripted_agent(
        tmp_path / 'partial',
        [
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '尝试同时移除 003 与不存在的 999999',
                'tool_name': 'group_compare',
                'params': {'year': 2023, 'industry': '制造业', 'exclude_codes': ['003', '999999']},
            }
        ],
    )
    assert len(out_partial['steps']) == 2
    step = out_partial['steps'][1]
    assert step['removed_codes'] == ['003']
    assert step['requested_exclude_codes'] == ['003', '999999']
    assert step['unmatched_exclude_codes'] == ['999999']
    assert step['partial_exclusion_warning']
    assert step['group_diff_pp'] == pytest.approx(100 / 6)


@pytest.mark.parametrize('boundary_down', [True, False], ids=['negative_gap', 'positive_gap'])
def test_c2_zero_baseline_gap_emerged_and_both_zero_classification(tmp_path, boundary_down):
    rows = ['code,name,industry,year,ar,revenue,assets,profit']
    design = [(14, 1), (-8, 0), (3, boundary_down), (-1, 1), (11, 0), (7, not boundary_down), (-5, 0), (-4, 1)]
    for i, (gap, down) in enumerate(design):
        for year, ar, rev, profit in [(2022, 100, 1000, 70), (2023, 110 + gap, 1100, 80), (2024, 125, 1200, 60 if down else 100)]:
            rows.append(f'{801 + i},厂{i + 1},制造业,{year},{ar},{rev},1000,{profit}')
    blob = ('\n'.join(rows) + '\n').encode('utf-8')
    _, _, meta = load_sample('demo')
    meta = dict(meta, source='八家测试样本')
    db = tmp_path / 'zero.duckdb'
    sid = import_snapshot(db, blob, meta, sample_key='demo', owner_session='sess_c2')['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id='sess_c2')
    intent = interpret_question('2023年制造业里，应收账款增速减营收增速大于0个百分点的公司，次年ROA更容易下降吗？', ctx)

    # 1. Heuristic run: primary diff is 0 (2/4 vs 2/4); removing 803 yields non-zero negative/positive diff -> contrary_evidence
    out_h = ResearchAgent(db, session_id='sess_c2', snapshot_id=sid).run(intent, confirmed=True)
    assert out_h['steps'][0]['group_diff_pp'] == 0
    step_803 = next(s for s in out_h['steps'] if s.get('removed_codes') == ['803'])
    assert step_803['comparison']['diff_emerged'] is True
    assert not any(e['result_id'] == step_803['result_id'] for e in out_h['supporting_evidence'])
    assert any(
        e['result_id'] == step_803['result_id'] and e['diff_emerged'] and e['sensitivity_flag'] == 'gap_emerged_from_zero'
        for e in out_h['contrary_evidence']
    )

    # 2. Both-zero comparison (gt 0 vs ge 0) goes to inconclusive_evidence, never supporting_evidence
    # Also verify prompt includes tool_schemas, failure_kind/allowed_fields on bad request, and run_metrics counts
    captured: list[dict] = []
    actions = iter(
        [
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '错误将 sample 放在顶层以验证回执字段',
                'tool_name': 'group_compare',
                'params': {'sample': 'demo', 'year': 2023, 'industry': '制造业', 'op': 'ge', 'threshold_pp': 0},
            },
            {
                'action': 'run_check',
                'skill_id': 'robustness_critique',
                'reason': '改用 ge 0pp 验证零基准是否变化',
                'tool_name': 'group_compare',
                'params': {
                    'plan': {**deepcopy(intent['plan']), 'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'ge', 'threshold_pp': 0}},
                    'exclude_codes': [],
                },
            },
            {'action': 'stop', 'reason': '两次均为零差值，未观察到变化'},
        ]
    )

    def transport(_url, _headers, payload, _timeout):
        captured.append(json.loads(payload['messages'][-1]['content']))
        return {'choices': [{'message': {'content': json.dumps(next(actions), ensure_ascii=False)}}]}

    client = LLMClient(LLMConfig('mock', 'https://offline.invalid', 'k', 'mock-c2'), transport=transport)
    out_m = ResearchAgent(db, session_id='sess_c2', snapshot_id=sid, llm_client=client).run(intent, confirmed=True)

    assert 'group_compare' in captured[0]['tool_schemas']
    assert captured[0]['tool_schemas']['group_compare']['allowed_params'] == ['plan', 'exclude_codes']
    assert out_m['failed_checks'][0]['failure_kind'] == 'request_error'
    assert out_m['failed_checks'][0]['allowed_fields'] == ['plan', 'exclude_codes']
    assert not out_m['supporting_evidence']
    assert len(out_m['inconclusive_evidence']) == 1 and out_m['inconclusive_evidence'][0]['both_zero'] is True
    assert out_m['run_metrics'] == {
        'model_requests': 3,
        'valid_proposals': 1,
        'executed_checks': 1,
        'completed_comparisons': 1,
        'rejected_requests': 1,
        'skipped_requests': 0,
    }
