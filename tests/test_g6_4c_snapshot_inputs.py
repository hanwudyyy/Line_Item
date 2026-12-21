import builtins
from fractions import Fraction

import pytest

from finance_lab.dataset_reader import read_rows
from finance_lab.ops import Panel
from finance_lab.query import _load_panel_from_snapshot
from finance_lab.storage import import_snapshot
from finance_lab.tasks import get_task

CSV = '''code,name,industry,year,ar,revenue,assets,profit
SH600519,甲,制造业,2022,100,1000,1000,100
SH600519,甲,制造业,2023,130,1100,1100,120
SH600519,甲,制造业,2024,140,1200,1200,110
SZ000002,乙,制造业,2022,100,1000,1000,80
SZ000002,乙,制造业,2023,105,1100,1100,
SZ000002,乙,制造业,2024,110,1200,1200,140
003,丙,其他,2022,100,1000,1000,100
003,丙,其他,2023,105,1100,1100,100
003,丙,其他,2024,110,1200,1200,120
'''
META = {'kind': 'manual', 'source': 'G6-4C 输入对照', 'as_of': '2026-12-22', 'unit': '元',
        'scope': '合并', 'industry_version': '测试行业', 'columns': {
            'ar': '应收账款', 'revenue': '营业收入', 'assets': '总资产', 'profit': '净利润'}}


def test_csv_snapshot_and_ops_panel_share_company_year_inputs(tmp_path):
    from finance_lab.compat.task_executor import load_panel_from_blob

    blob = CSV.encode()
    data = read_rows(blob)
    assert list(data.rows) == ['600519', '000002', '003']
    assert data.rows['000002'][2023][2]['profit'] is None
    excluded = {}
    sha_csv, csv_selected = load_panel_from_blob(blob, 2023, '制造业', [2022, 2023, 2024], pre_excluded=excluded)
    db = tmp_path / 'inputs.duckdb'
    sid = import_snapshot(db, blob, META, sample_key=None, owner_session='s')['snapshot_id']
    db_excluded = {}
    sha_db, db_selected = _load_panel_from_snapshot(db, sid, 2023, '制造业', [2022, 2023, 2024], 's',
                                                    pre_excluded=db_excluded)
    panel = Panel.from_blob(blob, META)
    panel_selected = [(code, panel.name(code), panel.year_map(code)) for code in panel.members(2023, '制造业')]
    assert sha_csv == sha_db == panel.dataset_sha256
    assert csv_selected == db_selected == panel_selected
    assert [row[0] for row in csv_selected] == ['000002', '600519']
    assert excluded == db_excluded == {'003': '基准年行业为 其他，与所选 制造业 不符'}
    assert csv_selected[0][2][2023]['profit'] is None
    assert panel.metric('000002', 'net_margin', 2023) == (None, '缺当年营收或净利润')
    assert panel.metric('600519', 'net_margin', 2023)[0] == Fraction(120 * 100, 1100)
    assert load_panel_from_blob(blob, 2023, '不存在', [2023])[1] == []
    _, forward_only = _load_panel_from_snapshot(db, sid, 2023, '制造业', [2024], 's')
    assert [row[0] for row in forward_only] == ['000002', '600519']
    assert all(list(row[2]) == [2024] for row in forward_only)


def test_invalid_or_duplicate_normalized_input_is_rejected():
    with pytest.raises(ValueError, match='不是数字'):
        read_rows(CSV.replace('130,1100', 'NA,1100', 1).encode())
    duplicate = CSV + '600519,甲,制造业,2023,130,1100,1100,120\n'
    with pytest.raises(ValueError, match='重复公司年度'):
        read_rows(duplicate.encode())


def test_historical_csv_recompute_uses_shared_primitives_without_legacy_executor():
    plan = {'task': 'compare', 'year': 2023, 'industry': '制造业',
            'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'gt', 'threshold_pp': 0},
            'outcome': {'metric': 'roa', 'horizon': 1, 'event': 'decrease'}, 'summary': 'event_rate'}
    plugin = get_task('compare')
    original = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == 'finance_lab.compat.task_executor' or name.endswith('.compat.task_executor'):
            raise ImportError('legacy executor blocked')
        return original(name, *args, **kwargs)

    builtins.__import__ = blocked
    try:
        result = plugin.recompute_from_csv(CSV.encode(), plan, exclude_codes={'600519'})
    finally:
        builtins.__import__ = original
    assert result['excluded']['600519'] == '已按指定条件移除'
    assert result['excluded']['003'].startswith('基准年行业为 其他')
    assert len(result['groups']) == 2 and result['groups'][0]['n'] == result['groups'][1]['n'] == 0
