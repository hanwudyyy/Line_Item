"""Identical model JSON must yield different scopes for different user instructions."""
from copy import deepcopy

import pytest

from finance_lab.intent import ModelIntentBackend, interpret_question
from finance_lab.llm_client import LLMServiceError
from finance_lab.samples import load_sample
from finance_lab.storage import get_snapshot_coverage, import_snapshot

ALL = dict(task='peer_compare', sample='c15', year=2024, industry='酒、饮料和精制茶制造业',
           company_code='600809', metric='debt_to_assets', order='desc')
WHITE = dict(ALL, sub_industry='白酒')
CUSTOM = dict(ALL, peer_codes=['600809', '600519', '000858'])
CLEAR = dict(year=2023, sub_industry=None, peer_codes=None)


@pytest.fixture(scope='module')
def catalog(tmp_path_factory):
    db = tmp_path_factory.mktemp('reconciliation') / 'c15.duckdb'
    blob, _, meta = load_sample('c15')
    sid = import_snapshot(db, blob, meta, sample_key='c15')['snapshot_id']
    return get_snapshot_coverage(db, sid)


class Reply:
    def __init__(self, candidate):
        self.candidate = candidate
        self.call_logs = []

    def complete_json(self, system, payload, *, prompt_version):
        if isinstance(self.candidate, Exception):
            raise self.candidate
        return {'parsed': deepcopy(self.candidate), 'meta': {
            'model': 'offline', 'raw_text': '', 'prompt_version': prompt_version,
        }}


def ask(catalog, parent, question, candidate=None):
    before = deepcopy(parent)
    backend = ModelIntentBackend(Reply(candidate)) if candidate is not None else None
    result = interpret_question(question, catalog, parent_plan=parent, parent_plan_id='prior', backend=backend)
    assert parent == before and not result.get('confirmed')
    return result


@pytest.mark.parametrize('parent', [WHITE, CUSTOM])
@pytest.mark.parametrize('question,expected', [
    ('2023年在C15中排第几？', ALL),
    ('2023年在酒、饮料和精制茶制造业中排名第几？', ALL),
    ('2023年在整个C15中排第几？', ALL),
    ('换成2023年，比较范围不变', 'inherit'),
    ('换成2023年', 'inherit'),
    ('2023年在同业中排第几？', 'inherit'),
    ('2023年只比较白酒企业', WHITE),
    ('2023年只比较汾酒、茅台、五粮液', CUSTOM),
])
def test_scope_follows_question_not_echo(catalog, parent, question, expected):
    wanted = dict(parent if expected == 'inherit' else expected, year=2023)
    for reply in [None, {'changes': CLEAR}, {'plan': dict(ALL, year=2023)}, {'changes': {'year': 2023}},
                  {'plan': parent}, {'changes': {'year': 2024, 'sub_industry': parent.get('sub_industry'),
                                                 'peer_codes': parent.get('peer_codes')}},
                  {'plan': wanted}, {'plan': {'task': 'peer_compare', 'sample': 'c15'}}]:
        candidate = {'status': 'executable', **reply} if reply else None
        result = ask(catalog, parent, question, candidate)
        assert result['requires_confirmation'] and result['plan'] == wanted, (reply, result['summary_zh'])


@pytest.mark.parametrize('question', [
    '2023年黄酒的资产负债率排名呢？', '2023年梦幻酒业的资产负债率排名呢？', '2023年在黄酒企业中呢？',
    '2023年在黄酒中排名呢？', '2023年只比较白酒和啤酒企业', '2023年比较范围不变，恢复全部C15',
    '2023年只比较茅台和五粮液', '2023年在C15中只看白酒企业', '2023年只看汾酒、梦幻酒业',
    '2023年汾酒和茅台的资产负债率排名呢？',
    '2023年梦幻酒业资产负债率排名呢？', '梦幻酒业2023年的资产负债率排名呢？',
    '2023年黄酒资产负债率排名呢？', '2023年梦幻汾酒的资产负债率排名呢？',
    '2023年在C16排第几？', '2023年在C16中排第几？',
])
def test_unknown_ambiguous_and_conflicting_scopes_block_confirmation(catalog, question):
    for reply in [None, {'status': 'executable', 'changes': {'year': 2023}},
                  {'status': 'executable', 'plan': dict(WHITE, year=2023)}]:
        r = ask(catalog, WHITE, question, reply)
        assert r['status'] in ('clarify', 'missing_data') and not r['requires_confirmation'] and not r.get('plan')
        assert r['summary_zh']


@pytest.mark.parametrize('reply', [
    {'status': 'clarify', 'clarification': {'kind': 'peer_scope', 'question': '请核对范围。', 'options': []}},
    {'status': 'missing_data', 'missing': {'reason': '缺少标签'}},
    {'status': 'executable', 'changes': 'invalid'}, LLMServiceError('timeout', 'offline timeout'),
])
def test_non_executable_model_response_is_not_replaced(catalog, reply):
    r = ask(catalog, WHITE, '2023年在黄酒企业中呢？', reply)
    assert not r['requires_confirmation'] and not r.get('plan')


@pytest.mark.parametrize('question,task', [
    ('2023年应收比营收增速快，次年ROA更容易下降吗？', 'compare'),
    ('筛选2024年毛利率高于60%的公司', 'screen'),
    ('对五粮液做2023到2024年杜邦分解', 'dupont'),
])
def test_actual_task_switch(catalog, question, task):
    plan = interpret_question(question, catalog)['plan']
    assert plan['task'] == task
    for reply in [None, {'status': 'executable', 'scope': 'new', 'plan': plan}]:
        result = ask(catalog, WHITE, question, reply)
        assert result['plan'] == plan and result['requires_confirmation']


@pytest.mark.parametrize('question', ['换成2023年，比较范围不变', '2023年只比较白酒企业'])
def test_model_cannot_redirect_a_peer_edit_to_a_group_study(catalog, question):
    wrong = interpret_question('2023年应收比营收增速快，次年ROA更容易下降吗？', catalog)['plan']
    assert wrong['task'] == 'compare'
    for reply in [{'plan': wrong}, {'scope': 'new', 'plan': wrong}, {'changes': {'task': 'compare', 'year': 2023}}]:
        result = ask(catalog, WHITE, question, {'status': 'executable', **reply})
        assert result['status'] == 'clarify' and not result.get('plan') and not result['requires_confirmation']


@pytest.mark.parametrize('question,wanted', [('换成2023年', WHITE), ('2023年在C15中排第几？', ALL)])
def test_partial_model_plan_does_not_break_followup(catalog, question, wanted):
    for reply in [{'plan': {'year': 2023}}, {'scope': 'new', 'plan': WHITE},
                  {'scope': 'new', 'changes': CLEAR}, {'plan': dict(ALL, **CLEAR)}]:
        result = ask(catalog, WHITE, question, {'status': 'executable', **reply})
        assert result['requires_confirmation'] and result['plan'] == dict(wanted, year=2023)
        assert result['parent_plan_id'] == 'prior'


@pytest.mark.parametrize('name,code', [('梦幻A', None), ('XYZ酒业', None), ('张裕A', '000869')])
def test_mixed_script_company_names(catalog, name, code):
    question = f'2023年{name}的资产负债率排名呢？'
    for reply in [None, {'status': 'executable', 'changes': {'year': 2023}}]:
        candidate = ask(catalog, ALL, question, reply)
        if code:
            assert candidate['requires_confirmation']
            assert candidate['plan'] == dict(ALL, company_code=code, year=2023)
        else:
            assert candidate['status'] == 'clarify'
            assert not candidate['requires_confirmation'] and not candidate.get('plan')
