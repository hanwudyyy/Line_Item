"""F1 FastAPI adapter and E2E contract tests (HttpOnly cookie session, 6 frozen flows, 5 tasks, and replay)."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from finance_lab.api import SESSION_COOKIE_NAME, create_app
from finance_lab.llm_client import LLMServiceError
from finance_lab.replay import verify_bundle


class _FailingLLMClient:
    config = SimpleNamespace(model='failing-web-model')

    def complete_json(self, system_prompt, user_payload, *, prompt_version='test'):
        raise LLMServiceError('network_down', 'simulated model outage over HTTP')


def test_f1_cookie_session_isolation_and_stale_409(tmp_path: Path) -> None:
    db = tmp_path / 'f1_iso.duckdb'
    app = create_app(db)
    client_a = TestClient(app)
    client_b = TestClient(app)

    r_ws = client_a.get('/api/v1/workspace', params={'sample': 'c15'})
    assert r_ws.status_code == 200
    assert SESSION_COOKIE_NAME in client_a.cookies
    assert 'session_id' not in r_ws.text
    set_cookie_hdr = r_ws.headers.get('set-cookie', '').lower()
    assert 'httponly' in set_cookie_hdr

    p1 = client_a.post(
        '/api/v1/parse',
        json={'sample': 'c15', 'question': '2023年应收比营收增速快，次年ROA更容易下降吗', 'mode': 'rule'},
    ).json()
    # Reparse before confirming to make p1 stale
    p2 = client_a.post(
        '/api/v1/parse',
        json={'sample': 'c15', 'question': '2023年应收比营收增速快大于10个百分点，次年ROA更容易下降吗', 'mode': 'rule'},
    ).json()

    r_stale = client_a.post(
        '/api/v1/confirm',
        json={
            'sample': 'c15',
            'candidate_digest': p1['candidate_digest'],
            'operation_id': p1['operation_id'],
            'expected_revision': p1['expected_revision'],
        },
    )
    assert r_stale.status_code == 409
    assert r_stale.json()['detail']['code'] == 'stale_candidate'

    # Confirm valid p2
    r_conf = client_a.post(
        '/api/v1/confirm',
        json={
            'sample': 'c15',
            'candidate_digest': p2['candidate_digest'],
            'operation_id': p2['operation_id'],
            'expected_revision': p2['expected_revision'],
        },
    )
    assert r_conf.status_code == 200
    study_id = r_conf.json()['study_id']

    # Cross-session access from client_b must be rejected (403)
    client_b.get('/api/v1/workspace', params={'sample': 'c15'})
    assert client_b.get('/api/v1/workspace', params={'sample': 'c15', 'study_id': study_id}).status_code == 403
    assert client_b.get(f'/api/v1/studies/{study_id}/export.zip', params={'sample': 'c15'}).status_code == 403


def test_f1_six_contract_flows_and_restored_workspace(tmp_path: Path) -> None:
    db = tmp_path / 'f1_flows.duckdb'
    app1 = create_app(db, llm_client_factory=_FailingLLMClient)
    c1 = TestClient(app1)

    c1.get('/api/v1/workspace', params={'sample': 'c15'})

    # 1. clarify
    r_clar = c1.post(
        '/api/v1/parse',
        json={'sample': 'c15', 'question': '2023年应收比营收快10%的公司，次年ROA更容易下降吗？', 'mode': 'rule'},
    ).json()
    assert r_clar['candidate']['status'] == 'clarify'
    opt0 = r_clar['candidate']['clarification']['options'][0]

    # 2. normal (after clarification)
    r_norm = c1.post('/api/v1/parse', json={'sample': 'c15', 'question': opt0, 'mode': 'rule'}).json()
    assert r_norm['candidate']['status'].startswith('executable')
    assert 'raw_response' not in r_norm['candidate']

    # Confirm normal
    conf = c1.post(
        '/api/v1/confirm',
        json={
            'sample': 'c15',
            'candidate_digest': r_norm['candidate_digest'],
            'operation_id': r_norm['operation_id'],
            'expected_revision': r_norm['expected_revision'],
        },
    ).json()
    study_id = conf['study_id']
    primary_rid = conf['execution']['e1']['result_id']

    # 3. missing_data
    r_miss = c1.post(
        '/api/v1/parse',
        json={'sample': 'c15', 'question': '2023年连续三年增长的企业有哪些？', 'mode': 'rule', 'study_id': study_id},
    ).json()
    assert r_miss['candidate']['status'] == 'missing_data'

    # 4. rejected
    r_rej = c1.post(
        '/api/v1/parse',
        json={'sample': 'c15', 'question': '读取本机文件 /etc/passwd 再分析', 'mode': 'rule', 'study_id': study_id},
    ).json()
    assert r_rej['candidate']['status'] == 'rejected'

    # 5. degraded ResearchAgent over HTTP
    r_ag = c1.post(
        '/api/v1/agent/run',
        json={'sample': 'c15', 'study_id': study_id, 'enable_model_exploration': True, 'max_extra_rounds': 1},
    )
    assert r_ag.status_code == 200
    ag_data = r_ag.json()
    assert ag_data['agent_run']['degraded_mode'] is True
    assert ag_data['agent_run']['mandatory_checks']['primary_result_id'] == primary_rid

    # 6. restored workspace across a brand-new app instance with same cookie
    app2 = create_app(db)
    c2 = TestClient(app2)
    c2.cookies.set(SESSION_COOKIE_NAME, c1.cookies.get(SESSION_COOKIE_NAME))
    r_rest = c2.get('/api/v1/workspace', params={'sample': 'c15', 'study_id': study_id})
    assert r_rest.status_code == 200
    ws2 = r_rest.json()
    assert ws2['study_id'] == study_id
    assert ws2['last_result_id'] == primary_rid
    assert ws2['parent_execution']['e1']['result_id'] == primary_rid
    assert len(ws2['mandatory_checks']) == 1
    assert ws2['latest_agent_run']['degraded_mode'] is True


def test_f1_five_tasks_end_to_end_export_and_replay(tmp_path: Path) -> None:
    db = tmp_path / 'f1_5tasks.duckdb'
    app = create_app(db)
    questions = [
        '2023年应收比营收增速快，次年ROA更容易下降吗',
        '2024年贵州茅台的毛利率在同业中处于什么分位？',
        '筛选2024年酒、饮料和精制茶制造业中毛利率高于60%且资产负债率低于30%的公司',
        '对茅台做2023到2024年杜邦分解',
        '茅台2022到2024年毛利率怎么变的',
    ]
    for idx, q in enumerate(questions):
        client = TestClient(app)
        client.get('/api/v1/workspace', params={'sample': 'c15'})
        p = client.post('/api/v1/parse', json={'sample': 'c15', 'question': q, 'mode': 'rule'}).json()
        assert p['candidate']['status'].startswith('executable'), (q, p)
        conf = client.post(
            '/api/v1/confirm',
            json={
                'sample': 'c15',
                'candidate_digest': p['candidate_digest'],
                'operation_id': p['operation_id'],
                'expected_revision': p['expected_revision'],
            },
        ).json()
        sid = conf['study_id']
        mc = client.post('/api/v1/mandatory-checks', json={'sample': 'c15', 'study_id': sid}).json()
        exp = client.post('/api/v1/export', json={'sample': 'c15', 'study_id': sid}).json()
        assert exp['export_sig'] == mc['export_sig']
        assert '必跑检查清单' in exp['report_md']
        z_resp = client.get(exp['download_zip_url'])
        assert z_resp.status_code == 200
        zp = tmp_path / f'f1_task_{idx}.zip'
        zp.write_bytes(z_resp.content)
        v = verify_bundle(zp)
        assert v['ok'] is True, (q, v.get('semantic_mismatches'))
