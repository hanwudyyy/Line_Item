"""Peer scope must be identical for snapshots, CSV execution and report recomputation."""
import csv
import io
from fractions import Fraction
from pathlib import Path
from statistics import median

import pytest

from finance_lab.intent import interpret_question, validate_plan
from finance_lab.query import execute_confirmed_plan
from finance_lab.replay import verify_bundle
from finance_lab.samples import load_sample
from finance_lab.storage import get_snapshot_coverage, import_snapshot
from finance_lab.tasks import get_task
from finance_lab.tasks.peer_compare import peer_target_issue


@pytest.fixture(scope='module')
def panel(tmp_path_factory):
    blob, _, meta = load_sample('c15')
    rows = list(csv.DictReader(io.StringIO(blob.decode('utf-8-sig'))))
    db = tmp_path_factory.mktemp('peer') / 'peer.duckdb'
    sid = import_snapshot(db, blob, meta, sample_key='c15', owner_session='p')['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id='p')
    return rows, blob, ctx, dict(db_path=db, snapshot_id=sid, session_id='p')


def plan(**scope):
    return dict(task='peer_compare', sample='c15', industry='酒、饮料和精制茶制造业',
                metric='debt_to_assets', order='desc', **scope)


@pytest.mark.parametrize('year,code,scope,rank,n', [
    (2024, '600809', {}, 13, 36),
    (2024, '600809', {'sub_industry': '白酒'}, 8, 19),
    (2023, '600809', {'sub_industry': '白酒'}, 7, 19),
    (2024, '600600', {'sub_industry': '啤酒'}, 2, 6),
    (2024, '600809', {'peer_codes': ['600519', '000858', '600809', '000858']}, 1, 3),
])
def test_scope_exact_members(panel, year, code, scope, rank, n):
    rows, blob, ctx, source = panel
    p = plan(year=year, company_code=code, **scope)
    valid = validate_plan(p, ctx)
    assert valid['ok'], valid
    candidate = dict(status='executable', validation=valid, plan=p)
    result = execute_confirmed_plan(candidate, confirmed=True, context=ctx, **source)['result']
    assert result == execute_confirmed_plan(candidate, confirmed=True, context=ctx, blob=blob)['result']
    assert result == get_task('peer_compare').recompute_from_csv(blob, result['params'], exclude_codes=set())
    expected = {r['code']: 100 * Fraction(r['total_liabilities']) / Fraction(r['assets']) for r in rows
                if int(r['year']) == year and r['sub_industry'] == scope.get('sub_industry', r['sub_industry'])
                and r['code'] in scope.get('peer_codes', [r['code']])}
    assert [r['code'] for r in result['records']] == sorted(expected, key=expected.get, reverse=True)
    g = result['groups'][0]
    assert (g['rank'], g['n']) == (rank, n)
    assert Fraction(g['median_fraction']) == median(expected.values())


@pytest.mark.parametrize('scope', [
    {'sub_industry': '啤酒'}, {'sub_industry': '不存在'}, {'peer_codes': ['600600']},
    {'peer_codes': ['600809', '未知']}, {'sub_industry': '白酒', 'peer_codes': ['600809']},
])
def test_scope_cannot_expand(panel, scope):
    check = validate_plan(plan(year=2024, company_code='600809', **scope), panel[2])
    assert not check['ok'] and check['missing']['kind'] == 'peer_scope'


def test_scope_by_year_missing_labels_ties_and_unrounded_values(panel, tmp_path):
    rows = [r.copy() for r in panel[0] if r['code'] in ('600809', '600519', '000858', '600600', '603919')]
    for row in rows:
        if row['year'] == '2024' and row['code'] in ('600809', '600519'):
            row['assets'] = '0' if row['code'] == '600809' else ''
        if row['year'] == '2023':
            row['assets'] = '1000000'
            row['total_liabilities'] = {'600809': '100001', '600519': '100001', '000858': '100000',
                                        '600600': '100002', '603919': ''}[row['code']]
            row['sub_industry'] = '' if row['code'] == '600600' else '甲'
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    p = plan(year=2023, company_code='600809', sub_industry='甲')
    blob = out.getvalue().encode()
    db = tmp_path / 'changed.duckdb'
    sid = import_snapshot(db, blob, load_sample('c15')[2], sample_key='c15', owner_session='p')['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id='p')
    valid = validate_plan(p, ctx)
    assert valid['ok'], valid
    assert peer_target_issue(p, ctx) is None
    assert '总资产非正' in peer_target_issue(plan(year=2024, company_code='600809'), ctx)
    assert '缺少' in peer_target_issue(plan(year=2024, company_code='600519'), ctx)
    assert '缺少' in peer_target_issue({**p, 'company_code': '603919'}, ctx)
    assert not validate_plan({**p, 'year': 2024}, ctx)['ok']
    assert '缺少细分行业标签' in validate_plan({**p, 'company_code': '600600'}, ctx)['missing']['reason']
    task = get_task('peer_compare')
    result = task.recompute_from_csv(blob, p, exclude_codes=set())
    candidate = dict(status='executable', validation=valid, plan=p)
    assert result == execute_confirmed_plan(candidate, confirmed=True, context=ctx, db_path=db,
                                            snapshot_id=sid, session_id='p')['result']
    assert [r['rank'] for r in result['records']] == [1, 1, 3]
    assert set(result['excluded']) == {'600600', '603919'}
    assert result['groups'][0]['tie_count'] == 2

    for codes, n in [(['603919'], 0), (['603919', '600809'], 1)]:
        missing = plan(year=2023, company_code='603919', peer_codes=codes)
        res = task.recompute_from_csv(blob, missing, exclude_codes=set())
        g = res['groups'][0]
        candidate = dict(status='executable', validation=validate_plan(missing, ctx), plan=missing)
        assert res == execute_confirmed_plan(candidate, confirmed=True, context=ctx, blob=blob)['result']
        assert not g['target_available'] and g['rank'] is None
        assert g['n'] == n and (g['median'] is None) == (n == 0)
        assert set(res['excluded']) == {'603919'}
        report = '\n'.join(task.render_primary_lines({}, res, {}))
        assert ('没有有效指标值' if n == 0 else '600809') in report


def test_catalog_includes_yearly_peer_labels(tmp_path):
    from fastapi.testclient import TestClient
    from finance_lab.api import create_app

    client = TestClient(create_app(tmp_path / 'catalog.duckdb'))
    catalog = client.get('/api/v1/catalog', params={'sample': 'c15'}).json()
    assert '_peer_input_issues' not in str(catalog)
    companies = catalog['companies']
    assert sum(c['sub_industry_by_year']['2024'] == '白酒' for c in companies) == 19
    assert all(c['industry_by_year']['2023'] == '酒、饮料和精制茶制造业' for c in companies)


def test_original_peer_bundle_still_replays():
    example = Path(__file__).resolve().parents[1] / 'docs/examples/peer-comparison.zip'
    assert verify_bundle(example)['ok']


@pytest.mark.parametrize('field,issue,reason', [
    ('assets', 'missing', '缺少总资产'),
    ('assets', 'nonpositive', '总资产非正'),
    ('total_liabilities', 'missing', '缺少负债合计'),
])
def test_peer_target_cannot_offer_confirmation_without_inputs(panel, field, issue, reason):
    ctx = {**panel[2], '_peer_input_issues': {'600809': {'2024': {field: issue}}}}
    parsed = interpret_question('只看白酒企业，2024年山西汾酒的资产负债率在同行中排第几？', ctx)
    assert parsed['status'] == 'clarify' and not parsed['requires_confirmation']
    assert reason in parsed['clarification']['question']
    previous = interpret_question('只看白酒企业，2023年山西汾酒的资产负债率在同行中排第几？', ctx)
    assert previous['requires_confirmation']
