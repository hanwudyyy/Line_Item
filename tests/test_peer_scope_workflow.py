"""Quick answers must keep the confirmed group through follow-ups, evidence and exports."""
import json
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient

from finance_lab.api import create_app
from finance_lab.intent import ModelIntentBackend, interpret_question
from finance_lab.replay import verify_bundle
from finance_lab.samples import load_sample
from finance_lab.storage import get_snapshot_coverage, import_snapshot

QUESTION = '2024 年山西汾酒的资产负债率在同业中从高到低排第几？'
WHITE = '只看白酒企业，' + QUESTION
CUSTOM = '只选山西汾酒、贵州茅台、000858、茅台，' + QUESTION


@pytest.fixture(scope='module')
def context(tmp_path_factory):
    db = tmp_path_factory.mktemp('intent') / 'peers.duckdb'
    raw, _, meta = load_sample('c15')
    snapshot = import_snapshot(db, raw, meta, sample_key='c15')['snapshot_id']
    return get_snapshot_coverage(db, snapshot)


@pytest.mark.parametrize('question', [
    '只看啤酒企业，' + QUESTION,
    '只看白酒，啤酒，' + QUESTION,
    QUESTION.replace('在同业中', '在黄酒中'),
    '只看黄酒企业，' + QUESTION,
    '只选贵州茅台、五粮液，' + QUESTION,
    '只选汾酒、五粮液、茅台假名，' + QUESTION,
    '只看白酒企业，只选山西汾酒、茅台，' + QUESTION,
    '只看白酒企业，2024年错误名称的毛利率排第几',
])
def test_bad_scope_never_executes(context, question):
    res = interpret_question(question, context)
    assert res['status'] == 'clarify' and not res['requires_confirmation']
    assert res['plan'] is None and res['clarification']['question']


def test_scope_phrasings(context):
    for question in ('选择白酒企业，' + QUESTION, QUESTION.replace('在同业中', '在白酒细分行业中')):
        plan = interpret_question(question, context)['plan']
        assert plan['sub_industry'] == '白酒'
        beer = interpret_question('换成2024年的啤酒企业，查询青岛啤酒', context, parent_plan=plan)
        assert beer['plan']['company_code'] == '600600' and beer['plan']['sub_industry'] == '啤酒'
    for question in (CUSTOM.replace('、', '，'), QUESTION.replace('在同业中', '在汾酒、茅台、五粮液中')):
        assert interpret_question(question, context)['plan']['peer_codes'] == ['600809', '600519', '000858']


def test_scope_switch_and_clarification(context):
    bad = interpret_question('只看啤酒企业，' + QUESTION, context)
    fixed = interpret_question('只看白酒企业', context, pending_clarification={
        **bad['clarification'], 'original_question': '只看啤酒企业，' + QUESTION,
    })
    plan = fixed['plan']
    assert plan['sub_industry'] == '白酒'
    for typo in ('换成黄酒企业，2023年', '换成梦幻酒业，2023年资产负债率从高到低排第几'):
        assert interpret_question(typo, context, parent_plan=plan)['status'] == 'clarify'
    assert interpret_question('换成去年', context, parent_plan=plan)['plan']['year'] == 2023
    custom = interpret_question('只选汾酒、茅台、五粮液、汾酒', context, parent_plan=plan)
    assert custom['plan']['peer_codes'] == ['600809', '600519', '000858']
    assert 'sub_industry' not in custom['plan'] and not custom['same_universe']
    earlier = interpret_question('换成2023年', context, parent_plan=custom['plan'])
    assert earlier['plan']['peer_codes'] == custom['plan']['peer_codes']
    restored = interpret_question('恢复全部行业', context, parent_plan=earlier['plan'])
    assert restored['plan']['year'] == 2023 and 'peer_codes' not in restored['plan']


class Stub:
    def __init__(self, **candidate):
        self.candidate = {'status': 'executable', **candidate}
        self.call_logs = []

    def complete_json(self, system_prompt, user_payload, *, prompt_version):
        assert 'peer_codes' in system_prompt
        assert '白酒' in user_payload['context_summary']['sub_industries_by_year'][2024]
        return {'parsed': self.candidate, 'meta': {'model': 'offline', 'raw_text': '', 'prompt_version': prompt_version}}


def test_model_cannot_silently_widen_scope(context):
    plan = interpret_question(QUESTION, context)['plan']
    model = ModelIntentBackend(Stub(plan={**plan, 'order': 'asc'}))
    white = interpret_question(WHITE, context, backend=model)
    assert white['plan'] == {**plan, 'sub_industry': '白酒'}
    selected = interpret_question(CUSTOM, context, backend=model)
    assert selected['plan']['peer_codes'] == ['600809', '600519', '000858']
    assert selected['plan']['company_code'] == '600809'
    invalid = interpret_question('只选茅台、五粮液，' + QUESTION, context, backend=model)
    assert invalid['status'] == 'clarify'
    changed = interpret_question('换成2023年', context, parent_plan=white['plan'],
                                 backend=ModelIntentBackend(Stub(changes={'year': 2023, 'sub_industry': None})))
    assert changed['plan'] == {**white['plan'], 'year': 2023}
    restored = interpret_question('恢复全部 C15', context, parent_plan=changed['plan'],
                                  backend=ModelIntentBackend(Stub(changes={'year': 2024})))
    assert restored['plan'] == {**plan, 'year': 2023}
    for mistake in ({'plan': {**plan, 'order': 'asc'}}, {'changes': {'metric': 'roa', 'order': 'asc'}}):
        edit = interpret_question('换成2023年', context, parent_plan=white['plan'], backend=ModelIntentBackend(Stub(**mistake)))
        assert edit['plan'] == changed['plan']


def test_quick_export_and_replay_by_scope(tmp_path):
    client = TestClient(create_app(tmp_path / 'peers.duckdb'))
    study_id = None
    codes_by_result = {}
    for question, rank, n in [(WHITE, 8, 19), ('换成 2023 年', 7, 19), ('恢复全部 C15', 13, 36), (CUSTOM, 1, 3)]:
        body = {'sample': 'c15', 'study_id': study_id}
        parsed = client.post('/api/v1/parse', json={**body, 'mode': 'rule', 'question': question}).json()
        assert parsed['candidate']['requires_confirmation']
        body.update({k: parsed[k] for k in ('operation_id', 'expected_revision', 'candidate_digest')})
        response = client.post('/api/v1/confirm', json=body)
        assert response.is_success, response.text
        study_id = response.json()['study_id']
        ex = response.json()['execution']
        result_id = ex['e1']['result_id']
        group = ex['result']['groups'][0]
        assert (group['rank'], group['n']) == (rank, n)
        codes_by_result[result_id] = {r['code'] for r in ex['result']['records']}
        evidence = client.get(f'/api/v1/studies/{study_id}/evidence/{result_id}?sample=c15').json()
        assert evidence['ops_status'] == 'replayable', evidence
        if question == WHITE:
            checks = client.post('/api/v1/mandatory-checks', json={'sample': 'c15', 'study_id': study_id}).json()
            assert checks['run']['checks'][0]['details']['trimmed_n'] == 17
    export = client.post('/api/v1/export', json={'sample': 'c15', 'study_id': study_id})
    assert export.is_success, export.text
    path = tmp_path / 'scoped.zip'
    path.write_bytes(client.get(export.json()['download_zip_url']).content)
    with ZipFile(path) as bundle:
        report = bundle.read('report.md').decode()
        assert '白酒' in report and '自选' in report and '30.48%' in report and '29.24%' in report
        entries = json.loads(bundle.read('ops.json'))['entries']
        assert len(entries) == 5
        for entry in entries:
            assert entry['status'] == 'replayable', entry.get('reason')
            members = entry['record']['results'][1]['output']['members']
            codes = {r['code'] for r in members}
            if entry['result_id'] in codes_by_result:
                assert codes == codes_by_result[entry['result_id']]
            else:
                assert len(codes) == 17 and codes < next(iter(codes_by_result.values()))
    result = verify_bundle(path)
    assert result['ok'], result.get('semantic_mismatches')


@pytest.mark.parametrize('prefix', ['只看白酒企业，', '请问白酒企业中，'])
def test_polite_scope_first_question(context, prefix):
    question = prefix + '2024年山西汾酒的资产负债率从高到低排第几？'
    base = interpret_question(QUESTION, context)['plan']
    for backend in (None, ModelIntentBackend(Stub(plan=base))):
        result = interpret_question(question, context, backend=backend)
        assert result['plan'] == {**base, 'sub_industry': '白酒'}


@pytest.mark.parametrize('question', [
    '只看白酒企业呢？', '只看白酒呢？', '白酒企业呢？', '那在白酒板块呢？',
    '换成白酒公司吧', '只看白酒企业的排名', '只看汾酒、茅台、五粮液呢？',
])
def test_polite_scope_followup(context, question):
    base = interpret_question(QUESTION, context)['plan']
    scope = {'peer_codes': ['600809', '600519', '000858']} if '五粮液' in question else {'sub_industry': '白酒'}
    for backend in (None, ModelIntentBackend(Stub(changes={'year': 2024}))):
        result = interpret_question(question, context, parent_plan=base, backend=backend)
        assert result['plan'] == {**base, **scope}


@pytest.mark.parametrize('question', [
    '2023年在黄酒企业中呢？', '2023年黄酒板块呢？', '2023年只看汾酒、茅台假名呢？',
    '2023年在白酒企业中，换成啤酒公司吧', '恢复全部C15，白酒企业呢？',
    '2023年黄酒行业呢？', '2023年在黄酒行业呢？', '2023年黄酒呢？',
    '2023年白酒或啤酒行业呢？', '2023年，幽灵酒业呢？', '2023年的幽灵酒业呢？',
    '2023年 999999 呢', '2023年在黄酒行业的资产负债率排名呢', '2023年在黄酒行业里',
    '黄酒按升序', '黄酒行业按升序',
    '2023年，芙蓉股份呢？', '2023年，汾酒假名呢？', '2023年在黄酒中呢？', '2023年只看黄酒的资产负债率', '2023年改成汾酒假名',
])
def test_scope_signal_overrides_year_only_inheritance(context, question):
    white = interpret_question(WHITE, context)['plan']
    for backend in (None, ModelIntentBackend(Stub(changes={'year': 2023}))):
        result = interpret_question(question, context, parent_plan=white, backend=backend)
        assert result['status'] == 'clarify' and not result['plan'] and not result['requires_confirmation']
        valid = interpret_question('2023年呢？', context, parent_plan=white, backend=backend)
        assert valid['plan'] == {**white, 'year': 2023}


def test_scope_cancellation_and_year_with_target(context):
    base = interpret_question(QUESTION, context)['plan']
    white = {**base, 'sub_industry': '白酒'}
    for edit in ('恢复全部公司呢？', '取消白酒限制'):
        assert interpret_question(edit, context, parent_plan=white)['plan'] == base
    for edit in ('2023年改查青岛啤酒', '改看青岛啤酒2023年'):
        assert interpret_question(edit, context, parent_plan=base)['plan'] == {
            **base, 'company_code': '600600', 'year': 2023,
        }

    previous = {**base, 'year': 2023}
    custom = interpret_question('只看汾酒、茅台、五粮液、汾酒，换成2024年', context, parent_plan=previous)
    assert custom['plan'] == {**base, 'peer_codes': ['600809', '600519', '000858']}


@pytest.mark.parametrize('question', ['2023年的呢', '那2023年的情况呢', '换成2023年看看', '2023年还是白酒范围'])
def test_polite_year_only_keeps_scope(context, question):
    white = interpret_question(WHITE, context)['plan']
    for backend in (None, ModelIntentBackend(Stub(changes={'year': 2023}))):
        result = interpret_question(question, context, parent_plan=white, backend=backend)
        assert result['plan'] == {**white, 'year': 2023}


@pytest.mark.parametrize('question,year', [
    ('改为由低到高', 2024), ('换成由小到大', 2024), ('改成从小到大排序', 2024),
    ('2023 年由低到高呢？', 2023), ('2023年，按由低到高排名', 2023), ('2023 年，倒数第几', 2023),
    ('那从低往高排呢', 2024), ('换成年份2023，按升序排', 2023),
])
def test_rank_direction_is_not_a_peer_name(context, question, year):
    white = interpret_question(WHITE, context)['plan']
    for backend in (None, ModelIntentBackend(Stub(changes={'year': 2024}))):
        result = interpret_question(question, context, parent_plan=white, backend=backend)
        assert result['plan'] == {**white, 'order': 'asc', 'year': year}


def test_industry_median_is_not_an_unknown_sector(context):
    for question, code in [('茅台的应收周转天数比行业中位数高多少', '600519'),
                           ('2024年青岛啤酒的ROE与行业中位数相比处于什么位置？', '600600')]:
        plan = interpret_question(question, context)['plan']
        assert plan['task'] == 'peer_compare' and plan['company_code'] == code
        assert 'sub_industry' not in plan and 'peer_codes' not in plan


def test_ticker_before_year_and_industry_ranking(tmp_path):
    db = tmp_path / 'us.duckdb'
    raw, _, meta = load_sample('us_sic3711')
    snapshot = import_snapshot(db, raw, meta, sample_key='us_sic3711')
    us = get_snapshot_coverage(db, snapshot['snapshot_id'])
    for question in ('查询 TSLA 2024 年毛利率同业排名', 'TSLA 2024年毛利率行业排名？', '2024年，特斯拉 在行业里排第几？按毛利率降序。'):
        result = interpret_question(question, us)
        assert result['requires_confirmation'], result['summary_zh']
        plan = result['plan']
        assert plan['company_code'] == 'TSLA' and plan['year'] == 2024
        assert plan['metric'] == 'gross_margin_pct' and 'sub_industry' not in plan
    earlier = interpret_question('改查 TSLA 2023 年', us, parent_plan=plan)
    assert earlier['plan'] == {**plan, 'year': 2023}
