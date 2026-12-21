import json
from copy import deepcopy
from pathlib import Path

from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.ops import Panel, run_program
from tests.g6_4c_compare import assert_same_projection, first_difference, result_projection

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'g6_4c'


def test_frozen_ops_fixture_replays_exact_projection_and_locates_difference():
    blob = (FIXTURES / 'panel.csv').read_bytes()
    meta = json.loads((FIXTURES / 'panel.json').read_text())
    program = json.loads((FIXTURES / 'program.json').read_text())
    expected = json.loads((FIXTURES / 'expected.json').read_text())
    actual = run_program(program, Panel.from_blob(blob, meta))
    assert actual['ops_version'] == expected['ops_version'] == 'g3-ops-v9'
    assert actual['dataset'] == expected['dataset']
    for got, frozen in zip(actual['results'], expected['results']):
        assert got['digest'] == frozen['digest']
        assert_same_projection(got, frozen)
    changed = deepcopy(actual['results'][0])
    changed['output']['metrics'][0]['points'][0]['value']['fraction'] = '0'
    difference = first_difference(result_projection(changed), result_projection(expected['results'][0]))
    assert difference and difference[0].endswith('fraction')


def test_registered_quick_confirmation_executes_ops_once_and_replays_same_result(tmp_path, monkeypatch):
    from finance_lab.ops import confirmed

    calls = []
    original = confirmed.execute

    def counted(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(confirmed, 'execute', counted)
    client = TestClient(create_app(tmp_path / 'quick.duckdb'))
    parsed = client.post('/api/v1/parse', json={
        'sample': 'c15', 'question': '2024年贵州茅台的毛利率是多少', 'mode': 'rule'}).json()
    body = {'sample': 'c15', **{k: parsed[k] for k in ('candidate_digest', 'operation_id', 'expected_revision')}}
    first = client.post('/api/v1/confirm', json=body)
    second = client.post('/api/v1/confirm', json=body)
    assert first.status_code == second.status_code == 200
    assert len(calls) == 1
    a = first.json()['execution']
    b = second.json()['execution']
    assert second.json()['status'] == 'already_executed'
    assert a['e1']['result_id'] == b['e1']['result_id']
    assert_same_projection({'op': a['plan']['task'], 'args': a['plan'], 'output': a['result'], 'signals': []},
                           {'op': b['plan']['task'], 'args': b['plan'], 'output': b['result'], 'signals': []})
