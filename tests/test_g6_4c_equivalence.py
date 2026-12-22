from copy import deepcopy

import pytest

from finance_lab.compat.task_executor import execute_extended_dsl
from finance_lab.ops import Panel, replay_program
from finance_lab.ops.compile import check_equivalence
from finance_lab.ops.confirmed import execute
from finance_lab.samples import load_sample
from finance_lab.tasks import get_task


def _case(sample, plan, drop=()):
    blob, _, meta = load_sample(sample)
    return sample, blob, meta, plan, set(drop)


CASES = [
    _case('c15', {'task': 'company_lookup', 'year': 2024, 'industry': '酒、饮料和精制茶制造业', 'company_code': '600519',
                  'metrics': ['revenue', 'net_margin', 'gross_margin_pct'], 'years': [2021, 2023, 2024]}),
    _case('c15', {'task': 'peer_compare', 'year': 2024, 'industry': '酒、饮料和精制茶制造业', 'company_code': '600519',
                  'metric': 'net_margin', 'order': 'desc'}, ['000858']),
    _case('c15', {'task': 'screen', 'year': 2024, 'industry': '酒、饮料和精制茶制造业',
                  'conditions': [{'metric': 'gross_margin_pct', 'op': 'ge', 'threshold': 60},
                                 {'metric': 'debt_to_assets', 'op': 'le', 'threshold': 30}],
                  'sort_by': {'metric': 'net_margin', 'order': 'desc'}, 'top_n': 3}, ['600809']),
    _case('c15', {'task': 'dupont', 'year': 2024, 'base_year': 2023, 'industry': '酒、饮料和精制茶制造业',
                  'company_code': '600519'}),
    _case('c15', {'task': 'compare', 'year': 2023, 'industry': '酒、饮料和精制茶制造业',
                  'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'gt', 'threshold_pp': 0},
                  'outcome': {'metric': 'roa', 'horizon': 1, 'event': 'decrease'}, 'summary': 'event_rate'}, ['600809']),
    _case('demo', {'task': 'compare', 'year': 2023, 'industry': '制造业',
                   'group_by': {'metric': 'net_margin', 'op': 'gt', 'threshold_pp': 0},
                   'outcome': {'metric': 'roa', 'horizon': 1, 'event': 'change_magnitude'},
                   'summary': 'mean_diff', 'permutation_seed': 42, 'n_permutations': 500}),
]


def _change_first_fraction(value):
    if isinstance(value, dict):
        if isinstance(value.get('fraction'), str):
            value['fraction'] = '999999/1'
            return True
        return any(_change_first_fraction(v) for v in value.values())
    if isinstance(value, list):
        return any(_change_first_fraction(v) for v in value)
    return False


def _compare(case):
    sample, blob, meta, plan, drop = case
    panel = Panel.from_blob(blob, meta)
    template = (meta or {}).get('statement_template') or 'general'
    legacy = execute_extended_dsl(plan, blob=blob, db_path=None, snapshot_id=None, session_id=None,
                                  exclude_set=drop, metadata=meta)
    current, saved = execute(plan, get_task(plan['task']), blob, meta, template, '0.1', exclude=drop)
    assert current == legacy  # 快答当前结果与兼容任务路径逐字段一致
    assert saved['entry']['status'] == 'replayable' and saved['dataset'] == panel.dataset_sha256
    legacy_for_ops = deepcopy(legacy)
    for code in drop:
        legacy_for_ops.get('excluded', {}).pop(code, None)
    differences = check_equivalence(plan, legacy_for_ops, saved['entry']['record'])
    assert not differences, (plan, differences)
    assert replay_program(saved['entry']['record'], blob, meta)['ok']
    for value in saved['input_values']:
        assert value.get('company') or value.get('code'), value
        if value.get('value') is not None:
            assert value['value'].get('fraction'), value
    tampered = deepcopy(saved['entry']['record'])
    assert _change_first_fraction(tampered)
    assert not replay_program(tampered, blob, meta)['ok']
    return current, legacy, saved


@pytest.mark.parametrize('case', CASES, ids=lambda c: c[3]['task'] + ('_mean_diff' if c[3].get('summary') == 'mean_diff' else ''))
def test_current_confirmed_ops_matches_legacy_task_exactly(case):
    _compare(case)


def test_decimal_peer_case_preserves_precision_and_ranking_on_both_paths():
    from tests.test_g6_4c_snapshot_inputs import DECIMAL_CSV, DECIMAL_META

    case = ('decimal', DECIMAL_CSV.encode(), DECIMAL_META,
            {'task': 'peer_compare', 'year': 2024, 'industry': '制造业', 'company_code': '001',
             'metric': 'revenue', 'order': 'desc'}, set())
    current, _, _ = _compare(case)
    assert {r['code']: r['rank'] for r in current['records']} == {'001': 2, '002': 1}
