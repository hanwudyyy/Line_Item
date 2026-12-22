"""B-26：研究执行期间重新打开页面，要能看出它正在运行；重复确认不得再执行一遍。"""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.research import ResearchEngine


@pytest.fixture
def held(tmp_path, monkeypatch):
    """确认后停在执行中，直到 release；calls 记录引擎实际执行了几次。"""
    app = create_app(tmp_path / 'running.duckdb')
    client = TestClient(app)
    rec = client.post('/api/v1/research/start', json={
        'sample': 'c15', 'question': '五粮液2021到2024年净现比和资产负债率', 'engine': 'rule',
        'mode': 'confirm', 'token': 'tok-b26-start'}).json()
    assert rec['status'] == 'awaiting_confirmation' and 'running' not in rec
    entered, release, calls = threading.Event(), threading.Event(), []
    original = ResearchEngine.confirm

    def slow(self, record):
        calls.append(record['run_id'])
        entered.set()
        assert release.wait(20)
        if getattr(slow, 'fail', False):
            raise RuntimeError('模拟执行失败')
        return original(self, record)

    monkeypatch.setattr(ResearchEngine, 'confirm', slow)
    out: dict = {}
    url = f"/api/v1/research/{rec['run_id']}"

    def confirm():
        try:
            out['r'] = client.post(url + '/confirm', json={'expected_revision': rec['revision'], 'token': 'tok-b26-confirm'})
        except RuntimeError as exc:
            out['error'] = exc

    worker = threading.Thread(target=confirm)
    worker.start()
    assert entered.wait(20)
    try:
        yield {'app': app, 'client': client, 'rec': rec, 'url': url, 'calls': calls, 'out': out, 'slow': slow,
               'finish': lambda: (release.set(), worker.join(30))}
    finally:
        release.set()
        worker.join(30)


def test_reopened_research_reports_the_running_job(held):
    got = held['client'].get(held['url']).json()
    assert got['running']['token'] == 'tok-b26-confirm' and got['running']['elapsed'] >= 0
    assert held['client'].get('/api/v1/research/progress/tok-b26-confirm').status_code == 200  # 可接上进度与停止
    held['finish']()
    assert held['out']['r'].status_code == 200
    after = held['client'].get(held['url']).json()
    assert after['status'] == 'done' and 'running' not in after


@pytest.mark.parametrize('action', ['confirm', 'decline'])
def test_second_action_is_refused_before_any_execution(held, action):
    second = held['client'].post(f"{held['url']}/{action}", json={
        'expected_revision': held['rec']['revision'], 'token': 'tok-b26-second'})
    assert second.status_code == 409
    assert second.json()['detail']['code'] == 'research_running'
    held['finish']()
    assert held['out']['r'].json()['status'] == 'done'
    assert len(held['calls']) == 1


def test_failed_run_can_be_confirmed_again(held):
    held['slow'].fail = True
    held['finish']()
    held['slow'].fail = False
    got = held['client'].get(held['url']).json()
    assert got['status'] == 'awaiting_confirmation' and 'running' not in got
    again = held['client'].post(held['url'] + '/confirm', json={'expected_revision': got['revision'], 'token': 'tok-b26-again'})
    assert again.status_code == 200 and again.json()['status'] == 'done'


def test_other_session_cannot_see_the_running_job(held):
    other = TestClient(held['app'])
    other.get('/api/v1/research-projects')
    r = other.get(held['url'])
    assert r.status_code in (403, 404) and 'tok-b26-confirm' not in r.text
