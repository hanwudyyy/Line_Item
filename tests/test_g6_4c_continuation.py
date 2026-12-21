import json

from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.ops import Panel, replay_program, run_program
from finance_lab.research_store import ResearchStore, ensure_snapshot
from finance_lab.samples import load_sample
from tests.legacy_quarter import attach_pilot


def test_legacy_quarter_record_replays_and_followup_writes_only_current_period_ops(tmp_path, monkeypatch):
    monkeypatch.setattr('finance_lab.research_store.SNAPSHOT_ROOT', tmp_path / 'snapshots')
    blob, _, source_meta = load_sample('us_sic3711')
    meta = attach_pilot('us_sic3711', blob, source_meta)
    panel = Panel.from_blob(blob, meta)
    old = run_program({'steps': [{'id': 'R1', 'op': 'quarter_series', 'args': {
        'company': 'GM', 'metric': 'revenue', 'year': 2025, 'quarter': 'all', 'mode': 'level'}}]},
        panel, version='g1c-ops-v5')
    old.update(run_id='RR_legacy', sample='us_sic3711', question='通用汽车 2025 年各季度营收', status='done', engine='rule', mode='confirm',
               version='g1-research-v1', created_at='2026-01-01T00:00:00', updated_at='2026-01-01T00:00:00',
               snapshot=ensure_snapshot(blob, meta), guards=[], limitations=[], hypotheses=[], model_calls=[],
               steps=old['program']['steps'])
    store = ResearchStore(tmp_path / 'legacy.duckdb')
    store.save('s', old)
    assert replay_program(old, blob, meta)['ok']

    client = TestClient(create_app(tmp_path / 'legacy.duckdb'))
    client.cookies.set('fl_session_id', 's')
    opened = client.get('/api/v1/research/' + old['run_id'])
    assert opened.status_code == 200
    follow = client.post('/api/v1/research/start', json={
        'sample': 'us_sic3711', 'question': '换成滚动四季', 'parent_run_id': old['run_id'],
        'engine': 'rule', 'mode': 'confirm', 'token': 'tok-g64c-legacy'})
    assert follow.status_code == 200, follow.text
    record = follow.json()
    assert record['status'] == 'awaiting_confirmation' and record['ops_version'] == 'g3-ops-v9', record.get('understanding')
    assert record['parent_run_id'] == old['run_id']
    steps = record['pending']['steps']
    assert len(steps) == 1 and steps[0]['op'] == 'series'
    assert steps[0]['args']['period']['frequency'] == 'quarter'
    assert steps[0]['args']['period']['basis'] == 'ttm'
    assert all(step['op'] != 'quarter_series' for step in steps)
    assert store.load('s', old['run_id'])['results'][0]['digest'] == old['results'][0]['digest']
    confirmed = client.post(f"/api/v1/research/{record['run_id']}/confirm", json={
        'expected_revision': record['revision'], 'token': 'tok-g64c-confirm'})
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()['status'] == 'done'
    assert replay_program(old, blob, meta)['ok']
