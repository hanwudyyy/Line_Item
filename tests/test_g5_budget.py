"""G5-1 B1/B3：预算协议与调度。

- model_calls 正整数严格校验，移除写死 10 次上限；部署上限明确报错。
- 未指定 review_rounds 时按实时余额推导，每轮新证据可超过旧 3 轮默认与 5 轮上限。
- 1 次预算：规划后余额耗尽，保留已算结果并给出部分结论。
"""
from __future__ import annotations

import pytest

from finance_lab.research import normalize_budget
from tests.g3_baseline import environment, research_chain
from tests.test_g1_research import FakeModel, _plan, _SERIES_ONE_YEAR


def test_default_budget_unchanged():
    b = normalize_budget(None)
    assert b['model_calls'] == 5 and b['op_steps'] == 20
    assert b['review_rounds'] is None  # B3：未指定时由实时余额决定


@pytest.mark.parametrize('v', [True, False, 0, -1, 2.5, '5'])
def test_invalid_model_calls_rejected(v):
    with pytest.raises(ValueError):
        normalize_budget({'model_calls': v})


def test_explicit_values_beyond_old_cap_allowed():
    assert normalize_budget({'model_calls': 30})['model_calls'] == 30
    assert normalize_budget({'model_calls': 1})['model_calls'] == 1
    assert normalize_budget({'review_rounds': 12})['review_rounds'] == 12


def test_deploy_cap_reports_reason(monkeypatch):
    monkeypatch.setenv('FINANCE_LAB_MAX_MODEL_CALLS', '10')
    with pytest.raises(ValueError, match='上限为 10'):
        normalize_budget({'model_calls': 30})
    assert normalize_budget({'model_calls': 10})['model_calls'] == 10


def _series(year: int) -> dict:
    return {'op': 'series', 'args': {'company': '600519', 'metrics': ['roe'], 'years': [year]},
            'reason': f'补 {year} 年证据', 'sub_question': 'Q1'}


def _series(year: int) -> dict:
    return {'op': 'series', 'args': {'company': '600519', 'metrics': ['roe'], 'years': [year]},
            'reason': f'补 {year} 年证据', 'sub_question': 'Q1'}


def _series_metric(metric: str) -> dict:
    return {'op': 'series', 'args': {'company': '600519', 'metrics': [metric], 'years': [2024]},
            'reason': f'补 {metric} 证据', 'sub_question': 'Q1'}


def test_review_can_exceed_legacy_round_cap_with_fresh_evidence():
    """每轮都有新证据（逐指标补充）：8 轮审视 + 规划 + 写作，超过旧 3 轮默认与 5 轮上限。"""
    metrics = ['roa', 'net_margin', 'asset_turnover', 'ar_turnover_days',
               'revenue_growth_pct', 'profit_growth_pct', 'assets_growth_pct', 'ar_growth_pct']
    reviewer = [{'action': 'add_steps', 'reason': f'补 {m}', 'steps': [_series_metric(m)]} for m in metrics]
    reviewer.append({'action': 'finish', 'reason': '证据充分'})
    fake = FakeModel(planner=[_plan(_SERIES_ONE_YEAR)], reviewer=reviewer)
    with environment(fake) as env:
        r = env.client.post('/api/v1/research/start', json={
            'sample': 'c15', 'question': '茅台的股东回报到底怎么样，值不值得关注', 'mode': 'auto',
            'budget': {'model_calls': 30}})
        assert r.status_code == 200, r.text
        rec = r.json()
    assert rec['status'] == 'done'
    assert len(rec['results']) >= 8  # 8 轮各补一个指标：超过旧 3 轮默认与 5 轮上限
    assert rec['usage']['model_calls'] > 10  # 旧写死 10 次上限已移除


def test_budget_one_keeps_computed_results():
    """1 次预算：规划用掉唯一一次，保留已确认计算结果并说明预算耗尽。"""
    fake = FakeModel(planner=[_plan(_SERIES_ONE_YEAR)])
    with environment(fake) as env2:
        r = env2.client.post('/api/v1/research/start', json={
            'sample': 'c15', 'question': '茅台的股东回报到底怎么样', 'mode': 'auto', 'budget': {'model_calls': 1}})
        assert r.status_code == 200, r.text
        rec2 = r.json()
        assert rec2['status'] == 'budget_exhausted'
        assert rec2['results']  # 已算结果保留
        assert rec2['usage']['model_calls'] == 1
