"""G3-7：兼容代码的隔离边界，以及新计算不再经过旧执行器。"""
import ast
import json
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.compat import task_executor
from finance_lab.ops.confirmed import execute
from finance_lab.ops.engine import OpsValidationError, replay_program, run_program
from finance_lab.ops.equivalence import generate_plans
from finance_lab.ops.golden import edge_plans
from finance_lab.ops.panel import Panel
from finance_lab.query import resolve_ops_source
from finance_lab.replay import verify_bundle
from finance_lab.samples import load_sample
from finance_lab.storage import RULE_VERSION, import_snapshot
from finance_lab.tasks import get_task

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / 'finance_lab'

# 允许引用兼容模块的文件，以及各自的理由
ALLOWED = {
    'query.py': '没有登记样本原文的历史快照',
    'tasks/base.py': '历史研究包复算',
    'ops/engine.py': '按旧版本复算 quarter_series',
    'continuation.py': '读取旧季度研究的口径名称',
    'ops/golden.py': '等价核对',
    'ops/equivalence.py': '等价核对',
}

QUESTIONS = [
    '2023年应收比营收增速快，次年ROA更容易下降吗',
    '2024年贵州茅台的毛利率在同业中处于什么分位？',
    '筛选2024年酒、饮料和精制茶制造业中毛利率高于60%且资产负债率低于30%的公司',
    '对茅台做2023到2024年杜邦分解',
    '茅台2022到2024年毛利率怎么变的',
]


def _imports(path):
    for n in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(n, ast.Import):
            yield from ((0, a.name) for a in n.names)
        elif isinstance(n, ast.ImportFrom):
            yield n.level, n.module or ''
            yield from ((n.level, f'{n.module or ""}.{a.name}'.strip('.')) for a in n.names)


def test_only_listed_modules_import_compat():
    used = {str(p.relative_to(PKG)) for p in PKG.rglob('*.py') if p.parent.name != 'compat'
            for level, m in _imports(p) if re.match(r'compat(\.|$)' if level else r'finance_lab\.compat(\.|$)', m)}
    assert used == set(ALLOWED)


def test_third_party_imports_are_declared_and_locked():
    """旧页面移除后，pandas 与 requests 不能再靠 Streamlit 间接安装。"""
    files = [*PKG.rglob('*.py'), *(ROOT / 'tests').glob('*.py')]
    names = {m.split('.')[0] for p in files for level, m in _imports(p) if not level}
    # akshare 在独立的 .source 取数环境里；starlette、pydantic 由 fastapi 固定带入
    third = names - set(sys.stdlib_module_names) - {'finance_lab', 'tests', 'scripts', 'evals', 'akshare', 'starlette', 'pydantic'}
    req = {re.split(r'[=<>]', x)[0] for x in (ROOT / 'requirements.txt').read_text().split()}
    lock = {x.split('==')[0] for x in (ROOT / 'requirements.lock.txt').read_text().split()}
    assert third <= req and req <= lock
    assert 'streamlit' not in lock and not (ROOT / 'app.py').exists()


def test_browser_no_longer_writes_study_history():
    src = ''.join(p.read_text(encoding='utf-8') for p in (ROOT / 'frontend/src').rglob('*.ts*'))
    assert 'fl_study_history' not in src and 'upsertHistory' not in src


def _ask(c, q, **extra):
    p = c.post('/api/v1/parse', json=dict(question=q, sample='c15', mode='rule', **extra)).json()
    r = c.post('/api/v1/confirm', json={'sample': 'c15', **extra, **{k: p[k] for k in (
        'candidate_digest', 'operation_id', 'expected_revision')}})
    assert r.status_code == 200, r.text
    return r.json()


def test_checks_and_assistant_run_on_ops_and_bundles_replay(tmp_path, monkeypatch):
    """确认、稳健性检查、研究助手都不碰旧执行器；导出包仍由旧执行器独立复算。"""
    app = create_app(tmp_path / 'ops.duckdb')
    for i, q in enumerate(QUESTIONS):
        c = TestClient(app)
        with monkeypatch.context() as m:
            def refuse(*a, **kw):
                raise AssertionError('新计算不应使用旧执行器')
            m.setattr(task_executor, 'execute_extended_dsl', refuse)
            m.setattr('finance_lab.query.run_from_snapshot', refuse)
            m.setattr('finance_lab.query.run_v01', refuse)
            sid = _ask(c, q)['study_id']
            mc = c.post('/api/v1/mandatory-checks', json={'sample': 'c15', 'study_id': sid})
            assert mc.status_code == 200, mc.text
            checks = mc.json()['run']['checks']
            assert checks and all('旧执行器' not in json.dumps(x, ensure_ascii=False) for x in checks)
            assert not [x for x in checks if x['status'] in ('failed', 'error')], (q, checks)
            ag = c.post('/api/v1/agent/run', json=dict(sample='c15', study_id=sid, enable_model_exploration=False,
                                                       max_extra_rounds=1))
            assert ag.status_code == 200, ag.text
        exp = c.post('/api/v1/export', json={'sample': 'c15', 'study_id': sid}).json()
        z = tmp_path / f'{i}.zip'
        z.write_bytes(c.get(exp['download_zip_url']).content)
        v = verify_bundle(z)
        assert v['ok'], (q, v)


@pytest.mark.parametrize('sample', ['c15', 'us_sic3711'])
def test_excluding_companies_matches_old_executor(sample):
    """移除公司的方案改走 Ops 后，结果与旧执行器逐字段相同（含排除原因和内容编号）。"""
    blob, _, meta = load_sample(sample)
    panel = Panel.from_blob(blob, meta)
    template = (meta or {}).get('statement_template') or 'general'
    cases = [(p, d) for p, d in edge_plans(panel, sample) if d]
    for plan in list(generate_plans(panel, sample))[::7]:
        target = {plan.get('company_code'), *(plan.get('company_codes') or [])}
        cases.append((plan, [c for c in panel.members(plan['year'], plan['industry']) if c not in target][:2]))
    tasks = set()
    for plan, drop in cases:
        try:
            new = execute(plan, get_task(plan['task']), blob, meta, template, RULE_VERSION, exclude=set(drop))[0]
        except ValueError:
            continue  # 缺数据或目标公司被移除：新路径拒绝，不写结果
        old = task_executor.execute_extended_dsl(plan, blob=blob, db_path=None, snapshot_id=None, session_id=None,
                                                 exclude_set=set(drop))
        assert json.loads(json.dumps(new)) == json.loads(json.dumps(old)), (plan, drop)
        tasks.add(plan['task'])
    assert tasks >= {'peer_compare', 'screen', 'compare', 'dupont', 'company_lookup'}


def test_unregistered_snapshot_falls_back_to_compat(tmp_path):
    """旧页面上传的数据没有登记样本，快照仍可计算。"""
    blob, _, meta = load_sample('demo')
    db = tmp_path / 'up.duckdb'
    up = import_snapshot(db, blob, meta, sample_key='upload', owner_session='s1')
    assert resolve_ops_source(db, up['snapshot_id'], 's1') is None
    plan = {'task': 'screen', 'sample': 'upload', 'year': 2023, 'industry': '制造业',
            'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'gt', 'threshold_pp': 0}}
    got = task_executor.execute_extended_dsl(plan, blob=None, db_path=db, snapshot_id=up['snapshot_id'],
                                             session_id='s1', exclude_set=set())
    assert got['records']


def test_quarter_series_only_replays_under_old_version():
    from tests.legacy_quarter import attach_pilot
    blob, _, meta = load_sample('us_sic3711')
    meta = attach_pilot('us_sic3711', blob, meta)
    panel = Panel.from_blob(blob, meta)
    prog = {'steps': [{'id': 'R1', 'op': 'quarter_series',
                       'args': dict(company='TSLA', metric='revenue', year=2025, quarter='4', mode='level')}]}
    with pytest.raises(OpsValidationError, match='旧版操作'):
        run_program(prog, panel)
    old = run_program(prog, panel, version='g1c-ops-v5')
    assert replay_program(old, blob, meta)['ok']


def test_followup_changes_export_signature(tmp_path):
    """追问后旧导出不再是最新（原由旧页面用例覆盖）。"""
    c = TestClient(create_app(tmp_path / 'sig.duckdb'))
    first = _ask(c, QUESTIONS[0])
    sid = first['study_id']
    exp = c.post('/api/v1/export', json={'sample': 'c15', 'study_id': sid}).json()
    second = _ask(c, '至少快十个百分点呢？', study_id=sid)
    assert second['study_id'] == sid and second['export_sig'] != exp['export_sig']
    again = c.post('/api/v1/export', json={'sample': 'c15', 'study_id': sid}).json()
    assert again['export_sig'] == second['export_sig']
