from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.continuation import normalize_legacy_quarter_context
from finance_lab.ops import Panel, replay_program, run_program
from finance_lab.research_store import ResearchStore, ensure_snapshot
from finance_lab.samples import load_sample
from tests.legacy_quarter import attach_pilot
from tests.test_g1_research import FakeModel


def _legacy_client(tmp_path, monkeypatch, *, mode='level', quarter='all', fake=None):
    monkeypatch.setattr('finance_lab.research_store.SNAPSHOT_ROOT', tmp_path / 'snapshots')
    blob, _, source_meta = load_sample('us_sic3711')
    meta = attach_pilot('us_sic3711', blob, source_meta)
    panel = Panel.from_blob(blob, meta)
    old = run_program({'steps': [{'id': 'R1', 'op': 'quarter_series', 'args': {
        'company': 'GM', 'metric': 'revenue', 'year': 2025, 'quarter': quarter, 'mode': mode}}]},
        panel, version='g1c-ops-v5')
    old.update(run_id='RR_legacy', sample='us_sic3711', question='通用汽车季度营收', status='done', engine='rule', mode='confirm',
               version='g1-research-v1', created_at='2026-01-01T00:00:00', updated_at='2026-01-01T00:00:00',
               snapshot=ensure_snapshot(blob, meta), guards=[], limitations=[], hypotheses=[], model_calls=[],
               steps=old['program']['steps'])
    store = ResearchStore(tmp_path / 'legacy.duckdb')
    store.save('s', old)
    client = TestClient(create_app(tmp_path / 'legacy.duckdb', llm_transport_factory=(lambda cfg: fake) if fake else None))
    client.cookies.set('fl_session_id', 's')
    if fake is not None:
        with patch('finance_lab.llm_client.socket.getaddrinfo', return_value=[(2, 1, 6, '', ('93.184.216.34', 443))]):
            configured = client.put('/api/v1/model-config', json={
                'source': 'custom', 'base_url': 'https://example.invalid/v1', 'api_key': 'k', 'model': 'fake'})
            assert configured.status_code == 200
        fake.payloads.clear()
    return client, store, old, blob, meta


def _follow(client, old, question, token, engine='rule'):
    response = client.post('/api/v1/research/start', json={
        'sample': 'us_sic3711', 'question': question, 'parent_run_id': old['run_id'],
        'engine': engine, 'mode': 'confirm', 'token': token})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize('mode,quarter,question,basis,transform,metric', [
    ('level', '2', '换成滚动四季', 'ttm', {'type': 'level'}, 'revenue'),
    ('ttm', '2', '换成净利润', 'ttm', {'type': 'level'}, 'profit'),
    ('yoy', '2', '换成净利润', 'single', {'type': 'difference', 'comparison': 'yoy'}, 'profit'),
    ('qoq', '2', '换成净利润', 'single', {'type': 'difference', 'comparison': 'previous'}, 'profit'),
])
def test_legacy_quarter_context_preserves_specific_period_and_transform(tmp_path, monkeypatch,
                                                                        mode, quarter, question, basis, transform, metric):
    client, store, old, blob, meta = _legacy_client(tmp_path, monkeypatch, mode=mode, quarter=quarter)
    assert replay_program(old, blob, meta)['ok']
    record = _follow(client, old, question, f'tok-g64c-{mode}')
    assert record['status'] == 'awaiting_confirmation', record.get('understanding')
    assert record['parent_run_id'] == old['run_id'] and record['ops_version'] == 'g3-ops-v9'
    steps = record['pending']['steps']
    assert len(steps) == 1 and steps[0]['op'] == 'series'
    args = steps[0]['args']
    assert args['company'] == 'GM' and args['metrics'] == [metric]
    assert args['period']['range'] == {'type': 'list', 'periods': ['2025Q2']}
    assert args['period']['basis'] == basis and (args.get('transform') or {'type': 'level'}) == transform
    changes = {x['key']: x['status'] for x in record['continuation']['changes']}
    assert changes['metrics'] == ('kept' if metric == 'revenue' else 'switched')
    assert changes['transform'] == 'kept'
    assert changes['period'] == 'kept' if question == '换成净利润' else changes['period'] == 'changed'
    assert store.load('s', old['run_id'])['results'][0]['digest'] == old['results'][0]['digest']
    confirmed = client.post(f"/api/v1/research/{record['run_id']}/confirm", json={
        'expected_revision': record['revision'], 'token': f'tok-confirm-{mode}'})
    assert confirmed.status_code == 200 and confirmed.json()['status'] == 'done'
    points = confirmed.json()['results'][0]['output']['metrics'][0]['points']
    assert len(points) == 1 and points[0]['key'] == '2025Q2'
    assert replay_program(old, blob, meta)['ok']


def test_legacy_all_quarters_keeps_span_when_switching_to_ttm(tmp_path, monkeypatch):
    client, _, old, _, _ = _legacy_client(tmp_path, monkeypatch)
    record = _follow(client, old, '换成滚动四季', 'tok-g64c-all')
    period = record['pending']['steps'][0]['args']['period']
    assert period['range'] == {'type': 'span', 'start': '2025Q1', 'end': '2025Q4'} and period['basis'] == 'ttm'


def test_model_followup_receives_the_same_normalized_legacy_context(tmp_path, monkeypatch):
    period = {'frequency': 'quarter', 'basis': 'ttm', 'range': {'type': 'list', 'periods': ['2025Q2']}}
    step = {'op': 'series', 'reason': '沿用指定季度与滚动四季口径', 'sub_question': 'Q1',
            'args': {'company': 'GM', 'metrics': ['profit'], 'period': period, 'transform': {'type': 'level'}}}
    fake = FakeModel(planner=[{'status': 'plan', 'intent': '净利润', 'sub_questions': [{'id': 'Q1', 'text': '净利润'}],
                               'steps': [step]}])
    client, _, old, _, _ = _legacy_client(tmp_path, monkeypatch, mode='ttm', quarter='2', fake=fake)
    record = _follow(client, old, '换成净利润', 'tok-g64c-model', engine='auto')
    previous = fake.payloads[-1][1]['previous_plan']
    assert previous['state']['period'] == period and previous['state']['transform'] == {'type': 'level'}
    assert previous['steps'][0]['op'].startswith('quarter_series（旧版')
    assert record['pending']['steps'][0]['args'] == step['args']


def test_legacy_stock_modes_map_to_reported_balance_and_absolute_difference():
    level = normalize_legacy_quarter_context({'year': 2025, 'quarter': '2', 'mode': 'ttm', 'metric': 'assets'})
    yoy = normalize_legacy_quarter_context({'year': 2025, 'quarter': '2', 'mode': 'yoy', 'metric': 'assets'})
    assert level['period']['basis'] == 'reported' and level['transform'] == {'type': 'level'}
    assert yoy['period']['basis'] == 'reported'
    assert yoy['transform'] == {'type': 'difference', 'comparison': 'yoy'}
