"""Exercise the quick-answer workflow with the real API and an offline model transport."""
import hashlib
import json
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.llm_client import LLMConfig, LLMServiceError
from finance_lab.replay import verify_bundle

INDUSTRY = '酒、饮料和精制茶制造业'
FIRST = '帮我看看口子窖 2024 年的财务表现有哪些值得注意的变化。'
START = '只看白酒企业，2024 年山西汾酒的资产负债率从高到低排第几？'
FINISH = '只看啤酒企业，2024 年青岛啤酒资产负债率从高到低排第几？'
UNKNOWN = '换成梦幻酒业，查 2024 年的五项变化。'
RECOVER = '改查五粮液 2024 年的五项财务变化。'


def plan(code='603589', year=2024, **extra):
    return {'task': 'financial_checks', 'sample': 'c15', 'company_code': code,
            'year': year, 'industry': INDUSTRY, **extra}


def peer(code, label):
    return {**plan(code), 'task': 'peer_compare', 'metric': 'debt_to_assets',
            'order': 'desc', 'sub_industry': label}


def proposed(*, full=None, changes=None):
    return {'status': 'executable', **({'plan': full} if full is not None else {'changes': changes})}


class OfflineModel:
    reply = None

    def __init__(self):
        self.prompts = []

    def transport(self, url, headers, payload, timeout_s):
        self.prompts.append(json.loads(payload['messages'][-1]['content']))
        if isinstance(self.reply, Exception):
            raise self.reply
        content = self.reply if isinstance(self.reply, str) else json.dumps(self.reply, ensure_ascii=False)
        return {'choices': [{'message': {'content': content}}]}


@pytest.fixture(scope='module')
def workbench(tmp_path_factory):
    db = tmp_path_factory.mktemp('f2_api') / 'test.duckdb'
    stub = OfflineModel()
    config = LLMConfig('offline', 'https://offline.invalid', 'unused', 'stub')
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(LLMConfig, 'from_env', classmethod(lambda cls: config))
        patch.setattr('socket.create_connection', lambda *a, **kw: pytest.fail('Unexpected remote request'))
        with TestClient(create_app(db, llm_transport_factory=lambda cfg: stub.transport)) as client:
            yield client, stub


def parse(client, stub, question, reply=None, study_id=None, mode='model', *, retry=False):
    stub.reply = reply
    count = len(stub.prompts)
    response = client.post('/api/v1/parse', json={
        'sample': 'c15', 'mode': mode, 'question': question, 'study_id': study_id,
    })
    response.raise_for_status()
    parsed = response.json()
    assert parsed['candidate']['mode'] == mode
    assert len(stub.prompts) - count in ((1, 2) if retry and mode == 'model' else (int(mode == 'model'),))
    if mode == 'model':
        assert stub.prompts[-1]['question'] == question
    return parsed


def confirm(client, stub, parsed, expected):
    count = len(stub.prompts)
    assert parsed['candidate']['requires_confirmation'], parsed['candidate']
    assert parsed['candidate']['plan'] == expected
    body = {k: parsed[k] for k in ('study_id', 'candidate_digest', 'operation_id', 'expected_revision')}
    response = client.post('/api/v1/confirm', json={'sample': 'c15', **body})
    response.raise_for_status()
    data = response.json()
    assert len(stub.prompts) == count
    assert data['execution']['plan'] == expected
    return data['study_id'], data['execution']['result']


def assert_checks(result, code, year, triggered):
    row, = result['records']
    assert (row['code'], row['year']) == (code, year)
    assert [check['id'] for check in row['checks']] == [1, 2, 3, 4, 5]
    assert [check['id'] for check in row['checks'] if check['status'] == '触发'] == triggered
    return row


def check_archive(client, stub, study, dest, focused):
    count = len(stub.prompts)
    response = client.post('/api/v1/export', json={'study_id': study, 'sample': 'c15'})
    response.raise_for_status()
    downloaded = client.get(response.json()['download_zip_url'])
    downloaded.raise_for_status()
    dest.write_bytes(downloaded.content)
    report = client.get(f'/api/v1/studies/{study}/report.md?sample=c15')
    report.raise_for_status()
    with ZipFile(dest) as zip_file:
        assert zip_file.read('report.md') == report.content
        results = json.loads(zip_file.read('results.json'))['results']
        plans = {p['plan_id']: p['params'] for p in json.loads(zip_file.read('plans.json'))['plans']}
        assert [plans[r['plan_id']]['task'] for r in results] == [
            'peer_compare', 'financial_checks', 'financial_checks', 'financial_checks',
            'financial_checks', 'peer_compare',
        ]
        assert results[2]['result']['records'][0]['checks'] == focused['checks']
        entries = {e['result_id']: e for e in json.loads(zip_file.read('ops.json'))['entries']}
        assert all(entries[r['result_id']]['status'] == 'replayable' for r in results)
    assert verify_bundle(dest)['ok']
    assert len(stub.prompts) == count


@pytest.mark.parametrize('mode', ['rule', 'model'])
def test_switch_rank_and_fixed_checks_in_one_study(workbench, mode, tmp_path):
    client, stub = workbench
    client.cookies.clear()
    sid = None

    def ask(question, expected, reply):
        nonlocal sid
        parsed = parse(client, stub, question, reply, sid, mode)
        prior = sid
        sid, result = confirm(client, stub, parsed, expected)
        assert not prior or prior == sid
        return result

    white = peer('600809', '白酒')
    beer = peer('600600', '啤酒')
    initial = ask(START, white, proposed(full=white))
    assert (initial['groups'][0]['rank'], initial['groups'][0]['n']) == (8, 19)
    # Even if a model proposes a plain ROA lookup, this explicit question requests five checks.
    old_roa = {**plan('600809', 2023), 'task': 'company_lookup', 'years': [2023], 'metrics': ['roa']}
    original = ask(FIRST, plan(), proposed(full=old_roa))
    first_row = assert_checks(original, '603589', 2024, [1, 3, 4])
    focus = ask('第 3 项比营收快多少个百分点？', plan(focus=3), proposed(changes={'focus': 3}))
    focused = assert_checks(focus, '603589', 2024, [1, 3, 4])
    assert focused['checks'] == first_row['checks']
    assert any(v['unit'] in ('个百分点', 'percentage_point') and round(v['value'], 2) == 160.24
               for v in focused['checks'][2]['derived'])

    year_delta = proposed(changes={'year': 2023})
    earlier = ask('换成 2023 年，还是看这五项。', plan(year=2023), year_delta)
    previous = assert_checks(earlier, '603589', 2023, [3, 4])
    assert any(v['unit'] in ('个百分点', 'percentage_point') and round(v['value'], 2) == 49.70
               for v in previous['checks'][2]['derived'])

    workspace = {'sample': 'c15', 'study_id': sid}
    before = client.get('/api/v1/workspace', params=workspace).raise_for_status().json()
    unknown = parse(client, stub, UNKNOWN, year_delta, sid, mode)
    assert unknown['candidate']['status'] in ('clarify', 'missing_data')
    assert not unknown['candidate']['requires_confirmation'] and not unknown['candidate']['plan']
    after = client.get('/api/v1/workspace', params=workspace).raise_for_status().json()
    assert after['revision'] == before['revision'] and after['last_result_id'] == before['last_result_id']
    assert not after.get('pending_candidate')

    wuliang = ask(RECOVER, plan('000858'), proposed(full=plan('000858')))
    assert_checks(wuliang, '000858', 2024, [2])
    final = ask(FINISH, beer, proposed(full=beer))
    assert (final['groups'][0]['rank'], final['groups'][0]['n']) == (2, 6)
    path = tmp_path / 'checks.zip'
    check_archive(client, stub, sid, path, focused)

    if mode == 'model':
        # Recompute the manifest checksum to exercise semantic replay, rather than only ZIP integrity.
        with ZipFile(path) as zip_file:
            files = {name: zip_file.read(name) for name in zip_file.namelist()}
        for field in ('status', 'evidence'):
            changed = json.loads(files['results.json'])
            row = changed['results'][1]['result']['records'][0]['checks'][0]
            if field == 'status':
                row['status'] = '未触发'
            else:
                row['evidence'][0]['value_fraction'] = '9999999'
            blob = json.dumps(changed, ensure_ascii=False).encode('utf-8')
            manifest = json.loads(files['manifest.json'])
            manifest['files_sha256']['results.json'] = hashlib.sha256(blob).hexdigest()
            target = tmp_path / f'tampered-{field}.zip'
            with ZipFile(target, 'w') as archive:
                for name, data in files.items():
                    archive.writestr(name, blob if name == 'results.json' else
                                     json.dumps(manifest).encode() if name == 'manifest.json' else data)
            assert not verify_bundle(target)['ok']


def test_model_errors_and_unverified_amounts_remain_unconfirmed(workbench):
    client, stub = workbench
    client.cookies.clear()
    parsed = parse(client, stub, FIRST, proposed(full=plan()))
    sid, result = confirm(client, stub, parsed, plan())
    assert_checks(result, '603589', 2024, [1, 3, 4])
    count = client.get('/api/v1/workspace', params={'study_id': sid, 'sample': 'c15'}).raise_for_status().json()['revision']
    for question, invalid, status in [
        ('换成2023年的梦幻酒业', proposed(changes={'year': 2023}), ('clarify', 'missing_data')),
        ('换成2025年', {'status': 'missing_data', 'missing': {'reason': '当前样本缺少 2025 年'}}, ('missing_data',)),
        ('换成另一家企业', {'status': 'clarify', 'clarification': {
            'kind': 'company', 'question': '请提供公司名称或代码', 'options': [],
        }}, ('clarify',)),
        ('换成2023年', LLMServiceError('timeout', 'offline timeout'), ('backend_error',)),
        ('换成2023年', 'not JSON', ('backend_error',)),
    ]:
        result = parse(client, stub, question, invalid, sid)['candidate']
        assert result['status'] in status and not result['requires_confirmation'] and not result['plan']
        ws = client.get('/api/v1/workspace', params={'study_id': sid, 'sample': 'c15'}).raise_for_status().json()
        assert ws['revision'] == count and len(ws['executions']) == 1 and not ws.get('pending_candidate')

    # Even if finalization discards extra model fields, its proposed amounts can never enter results.
    spoof = proposed(changes={'year': 2023, 'checks': [{'id': 1, 'status': '触发', 'value': 9999999999}]})
    parsed = parse(client, stub, '换成2023年', spoof, sid, retry=True)
    if parsed['candidate']['requires_confirmation']:
        _, earlier = confirm(client, stub, parsed, plan(year=2023))
        assert_checks(earlier, '603589', 2023, [3, 4])
    else:
        assert not parsed['candidate']['plan']
