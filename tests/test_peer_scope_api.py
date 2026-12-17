"""Verify the actual model/confirmation boundary using an offline Chat Completions transport."""
import csv
import json
from fractions import Fraction
from statistics import median
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.llm_client import LLMConfig, LLMServiceError
from finance_lab.replay import verify_bundle
from finance_lab.samples import load_sample

FIRST = '只看白酒企业，2024年山西汾酒的资产负债率从高到低排第几？'
ALL = dict(task='peer_compare', sample='c15', industry='酒、饮料和精制茶制造业',
           company_code='600809', metric='debt_to_assets', order='desc', year=2023)
WHITE = dict(ALL, year=2024, sub_industry='白酒')
CLEAR = {'status': 'executable', 'changes': {'year': 2023, 'sub_industry': None, 'peer_codes': None}}


class OfflineModel:
    def __init__(self):
        self.calls = []
        self.reply = None

    def transport(self, url, headers, payload, timeout_s):
        self.calls.append(json.loads(payload['messages'][-1]['content']))
        if isinstance(self.reply, LLMServiceError):
            raise self.reply
        text = self.reply if isinstance(self.reply, str) else json.dumps(self.reply, ensure_ascii=False)
        return {'choices': [{'message': {'content': text}}]}


@pytest.fixture(scope='module')
def api(tmp_path_factory):
    fake = OfflineModel()
    db = tmp_path_factory.mktemp('peer_api') / 'test.duckdb'
    with pytest.MonkeyPatch.context() as m:
        config = LLMConfig('offline', 'https://offline.invalid', 'unused', 'stub')
        m.setattr(LLMConfig, 'from_env', classmethod(lambda cls: config))
        m.setattr('socket.create_connection', lambda *a, **kw: pytest.fail('Unexpected remote request'))
        app = create_app(db, llm_transport_factory=lambda cfg: fake.transport)
        with TestClient(app) as client:
            yield client, fake


def parse(api, question, reply, study=None):
    client, fake = api
    fake.reply = reply
    count = len(fake.calls)
    r = client.post('/api/v1/parse', json=dict(sample='c15', mode='model', question=question, study_id=study))
    r.raise_for_status()
    parsed = r.json()
    assert len(fake.calls) == count + 1
    assert fake.calls[-1]['question'] == question and fake.calls[-1]['parent_plan'] == (WHITE if study else None)
    assert parsed['candidate']['mode'] == 'model'
    return parsed


def confirm(api, parsed, expected):
    client, fake = api
    count = len(fake.calls)
    candidate = parsed['candidate']
    assert candidate['requires_confirmation'] and candidate['plan'] == expected
    body = {k: parsed[k] for k in ('study_id', 'candidate_digest', 'operation_id', 'expected_revision')}
    r = client.post('/api/v1/confirm', json={'sample': 'c15', **body})
    r.raise_for_status()
    assert len(fake.calls) == count
    step = r.json()['execution']
    assert step['plan'] == expected
    return r.json()['study_id'], step['result']


def begin(api):
    api[0].cookies.clear()
    first = parse(api, FIRST, {'status': 'executable', 'plan': WHITE})
    sid, result = confirm(api, first, WHITE)
    assert (result['groups'][0]['rank'], len(result['records'])) == (8, 19)
    return sid


@pytest.mark.parametrize('question,expected', [
    ('2023年在C15中排第几？', ALL),
    ('换成2023年', dict(ALL, sub_industry='白酒')),
])
def test_identical_reply_respects_explicit_scope_and_export(api, tmp_path, question, expected):
    client, fake = api
    sid = begin(api)
    parsed = parse(api, question, CLEAR, sid)
    count = len(fake.calls)
    study, result = confirm(api, parsed, expected)
    assert study == sid
    # A self-consistent bundle can still contain the wrong companies. Use the source CSV as oracle.
    blob = load_sample('c15')[0]
    values = {
        row['code']: 100 * Fraction(row['total_liabilities']) / Fraction(row['assets'])
        for row in csv.DictReader(blob.decode('utf-8-sig').splitlines())
        if row['year'] == '2023' and row['industry'] == expected['industry']
        and ('sub_industry' not in expected or row['sub_industry'] == expected['sub_industry'])
    }
    codes = sorted(values, key=values.get, reverse=True)
    group = result['groups'][0]
    assert [r['code'] for r in result['records']] == codes
    assert (group['rank'], group['n']) == (codes.index('600809') + 1, len(codes))
    assert Fraction(group['median_fraction']) == median(values.values())
    export = client.post('/api/v1/export', json={'study_id': sid, 'sample': 'c15'})
    export.raise_for_status()
    path = tmp_path / 'peer.zip'
    path.write_bytes(client.get(export.json()['download_zip_url']).content)
    report = client.get(f'/api/v1/studies/{sid}/report.md?sample=c15')
    report.raise_for_status()
    with ZipFile(path) as z:
        assert z.read('report.md') == report.content and z.read('dataset.csv') == blob
        stored = json.loads(z.read('results.json'))['results'][-1]
        plans = {p['plan_id']: p['params'] for p in json.loads(z.read('plans.json'))['plans']}
        assert plans[stored['plan_id']] == expected
        members = csv.DictReader(z.read('members.csv').decode('utf-8-sig').splitlines())
        assert {m['code'] for m in members if m['eligible'] == 'true'
                and m['result_id'] == stored['result_id']} == set(codes)
    assert verify_bundle(path)['ok']
    assert len(fake.calls) == count


def test_bad_replies_never_change_last_confirmed_result(api):
    client, fake = api
    sid = begin(api)
    query = {'sample': 'c15', 'study_id': sid}
    initial = client.get('/api/v1/workspace', params=query).json()
    for question, reply, status in [
        ('2023年在黄酒企业中呢？', {'status': 'clarify', 'clarification': {
            'kind': 'peer_scope', 'question': '请核对黄酒范围', 'options': []}}, 'clarify'),
        ('2023年梦幻酒业的资产负债率排名呢？', {'status': 'executable', 'changes': {'year': 2023}}, 'clarify'),
        ('2025年在C15中呢？', {'status': 'missing_data', 'missing': {'reason': '缺少2025年'}}, 'missing_data'),
        ('换成2023年', LLMServiceError('timeout', 'offline timeout'), 'backend_error'),
        ('换成2023年', 'not JSON', 'backend_error'),
    ]:
        candidate = parse(api, question, reply, sid)['candidate']
        assert candidate['status'] == status
        assert not candidate.get('plan') and not candidate['requires_confirmation']
        ws = client.get('/api/v1/workspace', params=query).json()
        assert not ws.get('pending_candidate')
        assert ws['revision'] == initial['revision'] and ws['last_result_id'] == initial['last_result_id']
        assert len(ws['executions']) == 1
    parsed = parse(api, '2023年在C15中排第几？', CLEAR, sid)
    study, result = confirm(api, parsed, ALL)
    assert study == sid and len(result['records']) == 36
