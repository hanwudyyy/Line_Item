from fastapi.testclient import TestClient

from finance_lab.api import create_app


def test_completed_request_can_be_recovered_by_token_without_replay(tmp_path):
    app = create_app(tmp_path / 'recovery.duckdb')
    client = TestClient(app)
    token = 'tok-g63-recovery'
    started = client.post('/api/v1/research/start', json={
        'sample': 'c15', 'question': '2024年贵州茅台的毛利率是多少', 'engine': 'rule', 'mode': 'auto', 'token': token})
    assert started.status_code == 200, started.text
    record = started.json()
    status = client.get(f'/api/v1/research/progress/{token}')
    assert status.status_code == 200
    assert status.json()['run_id'] == record['run_id'] and status.json()['status'] == 'done'
    other = TestClient(app)
    other.get('/api/v1/research-projects')
    assert other.get(f'/api/v1/research/progress/{token}').status_code == 404


def test_unknown_request_never_creates_or_replays_research(tmp_path):
    client = TestClient(create_app(tmp_path / 'unknown.duckdb'))
    client.get('/api/v1/research-projects')
    assert client.get('/api/v1/research/progress/tok-unknown').status_code == 404
    assert client.get('/api/v1/research-projects').json()['total'] == 0
