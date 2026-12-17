"""Financial checks use a fixed exact-rule suite and preserve valid followups."""
import pytest

from finance_lab.intent import interpret_question
from finance_lab.samples import load_sample
from finance_lab.storage import get_snapshot_coverage, import_snapshot

INDUSTRY = '酒、饮料和精制茶制造业'
MOUTH = dict(task='financial_checks', sample='c15', year=2024, industry=INDUSTRY, company_code='603589')
FIRST = '帮我看看口子窖 2024 年的财务表现有哪些值得注意的变化。'


@pytest.fixture(scope='module')
def coverage(tmp_path_factory):
    db = tmp_path_factory.mktemp('checks') / 'stock.duckdb'
    raw, _, meta = load_sample('c15')
    snap = import_snapshot(db, raw, meta, sample_key='c15')
    return get_snapshot_coverage(db, snap['snapshot_id'])


@pytest.mark.parametrize('question,expected', [
    (FIRST, MOUTH),
    ('口子窖2024年资产负债率近三个年度是否逐年上升？', dict(MOUTH, focus=5)),
])
def test_rule_uses_fixed_checks(coverage, question, expected):
    res = interpret_question(question, coverage)
    assert res['status'] == 'executable'
    assert res['plan'] == expected


@pytest.mark.parametrize('code,year,triggered', [
    ('603589', 2024, [1, 3, 4]),
    ('603589', 2023, [3, 4]),
    ('002461', 2024, [5]),
    ('000858', 2024, [2]),
    ('603369', 2024, []),
])
def test_exact_rules_use_frozen_c15_source(code, year, triggered):
    from finance_lab.ops.panel import Panel
    from finance_lab.ops.quick_record import build_entry
    from finance_lab.query import _execute_extended_dsl

    blob, _, meta = load_sample('c15')
    plan = dict(MOUTH, company_code=code, year=year)
    result = _execute_extended_dsl(plan, blob=blob, db_path=None, snapshot_id=None,
                                  session_id=None, exclude_set=set(), meta=meta)
    checks = result['records'][0]['checks']
    assert len(checks) == 5
    assert [c['id'] for c in checks if c['status'] == '触发'] == triggered
    assert all(c['status'] in ('触发', '未触发') for c in checks)
    assert all(e['value_fraction'] is not None for c in checks for e in c['evidence'])
    entry = build_entry(plan, None, result, Panel.from_blob(blob, meta), 'general')
    assert entry['status'] == 'replayable', entry


def test_missing_amount_and_ratio_are_local_and_negative_values_remain_valid():
    from fractions import Fraction

    from finance_lab.metrics_engine import evaluate_metric
    from finance_lab.tasks.financial_checks import calculate_checks

    exact = [
        (2022, dict(assets=100, total_liabilities=10)),
        (2023, dict(revenue=100, ar=100, profit=-20, operating_cash_flow=5, assets=100, total_liabilities=20)),
        (2024, dict(revenue=80, ar=90, inventory=0, profit=-10, operating_cash_flow=0, assets=100, total_liabilities=20)),
    ]
    years = {y: {k: Fraction(v) for k, v in row.items()} for y, row in exact}
    meta = dict(unit='元', scope='合并', statement_template='general')
    record = calculate_checks('001', '示例', 2024, '示例', years,
                              lambda metric, y: evaluate_metric(metric, years, y), meta)
    checks = record['checks']
    assert [c['status'] for c in checks] == ['未触发', '触发', '触发', '无法判断', '未触发']
    assert '亏损收窄，仍在亏损' in checks[1]['explanation']
    assert '降幅较小' in checks[2]['explanation']
    assert checks[2]['derived'][-1]['value_fraction'] == '10/1'
    assert checks[3]['evidence'][2]['value_fraction'] == '0/1'
    assert '2023 年缺少存货' in checks[3]['reason']
    del years[2022]
    meta['statement_template'] = 'bank'
    record = calculate_checks('001', '示例银行', 2024, '银行', years,
                              lambda metric, y: evaluate_metric(metric, years, y), meta)
    assert '2022 年缺少' in record['checks'][4]['reason']
    assert record['checks'][1]['status'] == '触发'
    assert record['checks'][2]['status'] == '无法判断'
    assert '银行' in record['checks'][2]['reason']


def test_exact_inequality_survives_equal_display_values():
    from fractions import Fraction

    from finance_lab.metrics_engine import evaluate_metric
    from finance_lab.tasks.financial_checks import calculate_checks

    years = {2023: {'revenue': Fraction(100), 'ar': Fraction(100), 'inventory': Fraction(100), 'profit': Fraction(0)},
             2024: {'revenue': Fraction('101.001'), 'ar': Fraction('101.002'),
                    'inventory': Fraction('101.001'), 'profit': Fraction(-1)}}
    record = calculate_checks('001', '示例', 2024, '示例', years,
                              lambda metric, y: evaluate_metric(metric, years, y), dict(unit='元', scope='合并'))
    checks = record['checks']
    assert [c['status'] for c in checks] == ['触发', '无法判断', '触发', '未触发', '无法判断']
    assert checks[2]['derived'][-1]['value_fraction'] == '1/1000'


def test_focus_requires_an_existing_context(coverage):
    parsed = interpret_question('第3项为什么触发？', coverage)
    assert parsed['status'] == 'clarify'
    assert parsed['plan'] is None


@pytest.mark.parametrize('question', [
    '2023年幻影A的五项财务变化',
    '换成梦幻汾酒，查2024年五项财务变化',
    '2023年梦幻汾酒的五项财务变化',
    '换成2023年的梦幻酒业',
])
def test_unavailable_company_never_inherits_or_uses_an_alias_substring(coverage, question):
    parsed = interpret_question(question, coverage, parent_plan=MOUTH, parent_plan_id='PL_prior')
    assert parsed['status'] == 'missing_data'
    assert parsed['plan'] is None


def test_financial_checks_preserve_the_consolidated_profit_rule(coverage):
    parsed = interpret_question('换成归母净利润来做五项财务变化检查', coverage,
                                parent_plan=MOUTH, parent_plan_id='PL_prior')
    assert parsed['status'] == 'clarify'
    assert '合并净利润' in parsed['clarification']['question']
    assert parsed['plan'] is None
    ordinary = interpret_question('口子窖2024年的合并净利润是多少', coverage,
                                  parent_plan=MOUTH, parent_plan_id='PL_prior')
    assert ordinary['plan']['task'] == 'company_lookup'
    assert ordinary['plan']['metrics'] == ['profit']


@pytest.mark.parametrize('question,task', [
    ('筛选2024年资产负债率高于40%的公司', 'screen'),
    ('2023年应收比营收增速快，次年ROA更容易下降吗？', 'compare'),
    ('口子窖2024年的合并净利润是多少', 'company_lookup'),
])
def test_explicit_task_switch_corrects_a_stale_model_choice(coverage, question, task):
    class StaleModel:
        mode = 'model'

        def parse(self, *args, **kwargs):
            return {'status': 'executable', 'plan': MOUTH}

    parsed = interpret_question(question, coverage, backend=StaleModel(), parent_plan=MOUTH,
                                parent_plan_id='PL_prior')
    assert parsed['status'] in ('executable', 'executable_with_defaults')
    assert parsed['plan']['task'] == task
    assert 'focus' not in parsed['plan']


def test_multi_year_check_needs_a_target_year(coverage):
    parsed = interpret_question('换成2023和2024年', coverage, parent_plan=MOUTH, parent_plan_id='PL_prior')
    assert parsed['status'] == 'clarify'
    assert '目标年度' in parsed['clarification']['question']


@pytest.fixture(params=['rule', 'plan', 'changes'])
def check_parser(coverage, request):
    class StaleModel:
        mode = 'model'

        def parse(self, *args, **kwargs):
            wrong = dict(MOUTH, year=2024, company_code='600809')
            fields = {'plan': wrong} if request.param == 'plan' else {
                'changes': {'year': wrong['year'], 'company_code': wrong['company_code']},
            }
            return {'status': 'executable', **fields}

    def parse(question, parent=MOUTH):
        return interpret_question(question, coverage,
                                  backend=None if request.param == 'rule' else StaleModel(),
                                  parent_plan=parent, parent_plan_id='PL_prior')

    return parse


@pytest.mark.parametrize('question', [
    '2023年腾讯呢？',
    '查一下比亚迪2023年的五项',
    '2023年五项财务变化，换成腾讯',
    '2023年宁德时代怎么样？',
    '前一年小米呢',
    '2023年再查星云A呢',
    '2023年还是看星云A',
    '前一年星云A的应收比营收快多少个百分点？',
    '五项财务变化，换成梦幻汾酒',
])
def test_financial_checks_never_replace_an_explicit_unknown_company(check_parser, question):
    result = check_parser(question)
    assert result['status'] in ('missing_data', 'clarify')
    assert result['plan'] is None
    assert not result['requires_confirmation']


@pytest.mark.parametrize('question,code,year', [
    ('那上一年呢', '603589', 2023),
    ('前一年', '603589', 2023),
    ('再往前一年', '603589', 2023),
    ('换到前一年看这五项', '603589', 2023),
    ('上一年五粮液呢？', '000858', 2023),
    ('查一下五粮液2023年的五项', '000858', 2023),
    ('2023年五项财务变化，换成五粮液', '000858', 2023),
    ('2023年呢？', '603589', 2023),
    ('换成2023年，还是看这五项', '603589', 2023),
    ('用2022年查五项，与上一年比', '603589', 2022),
    ('2023年这家公司呢？', '603589', 2023),
])
def test_financial_checks_followup_preserves_verified_company_and_year(check_parser, question, code, year):
    result = check_parser(question, dict(MOUTH, focus=3))
    assert result['plan'] == dict(MOUTH, company_code=code, year=year)
    assert result['requires_confirmation']


def test_financial_checks_relative_year_uses_each_confirmed_plan(check_parser):
    plan = check_parser('那上一年呢')['plan']
    for target in (2022, 2021):
        assert plan is not None
        plan = check_parser('再往前一年', plan)['plan']
        assert plan == dict(MOUTH, year=target)
    result = check_parser('前一年', plan)
    assert result['status'] == 'missing_data'
    assert result['plan'] is None
    assert result['missing']['missing_years'] == [2020]


@pytest.fixture(params=['rule', 'old_plan', 'focus_only', 'year_only'])
def check_focus_parser(coverage, request):
    replies = {
        'old_plan': {'plan': dict(MOUTH, focus=3)},
        'focus_only': {'changes': {'focus': 3}},
        'year_only': {'changes': {'year': 2024}},
    }

    class MockModel:
        mode = 'model'

        def parse(self, *args, **kwargs):
            return {'status': 'executable', **replies[request.param]}

    def parse(question):
        return interpret_question(question, coverage,
                                  backend=None if request.param == 'rule' else MockModel(),
                                  parent_plan=MOUTH, parent_plan_id='PL_prior')

    return parse


@pytest.mark.parametrize('question', [
    '腾讯的第三项呢？',
    '比亚迪第4项呢？',
    '第3项，腾讯呢？',
    '腾讯的应收为什么触发？',
    '五项财务变化看腾讯2023年',
    '第3项比亚迪2023年呢？',
    '腾讯呢？',
    '第 ４ 项：星云A呢？',
    '第3项呢，腾讯？',
    '澄海实业的存货为什么触发？',
    '茅台和五粮液的第三项呢？',
])
def test_focus_cannot_reuse_the_parent_for_an_unverified_company(check_focus_parser, question):
    result = check_focus_parser(question)
    assert result['status'] in ('missing_data', 'clarify')
    assert result['plan'] is None
    assert result['requires_confirmation'] is False


@pytest.mark.parametrize('question,company,year,focus', [
    ('第三项呢', '603589', 2024, 3),
    ('第3项为什么触发', '603589', 2024, 3),
    ('第 ３ 项：为什么触发？', '603589', 2024, 3),
    ('五粮液的第三项呢', '000858', 2024, 3),
    ('第3项五粮液2023年呢？', '000858', 2023, 3),
    ('应收为什么触发？', '603589', 2024, 3),
    ('换成2023', '603589', 2023, None),
    ('上一年也看这五项', '603589', 2023, None),
    ('看一下五粮液2023年的五项', '000858', 2023, None),
])
def test_focus_and_year_followups_keep_the_requested_parameters(check_focus_parser, question, company, year, focus):
    result = check_focus_parser(question)
    expected = dict(MOUTH, company_code=company, year=year)
    if focus is not None:
        expected['focus'] = focus
    assert result['plan'] == expected
    assert result['requires_confirmation'] is True


@pytest.mark.parametrize('question,company', [
    ('能解释一下第三项吗？', '603589'),
    ('第3项怎么计算的？', '603589'),
    ('第3项是怎么算出来的？', '603589'),
    ('第3项的计算公式是什么？', '603589'),
    ('能解释一下五粮液的第三项吗？', '000858'),
    ('解释一下第3项', '603589'),
    ('第3项是怎么触发的', '603589'),
    ('请说明第3项', '603589'),
    ('说一下第3项为什么触发', '603589'),
    ('请解读五粮液的第三项', '000858'),
    ('第三项，五粮液是怎么触发的？', '000858'),
])
def test_explanation_words_are_not_treated_as_company_names(check_focus_parser, question, company):
    result = check_focus_parser(question)
    assert result['plan'] == dict(MOUTH, company_code=company, focus=3)
    assert result['requires_confirmation']


@pytest.mark.parametrize('question', [
    '能解释一下腾讯的第三项吗？',
    '请说明星云A的第3项',
    '第3项，腾讯是怎么触发的？',
    '说一下梦幻汾酒的第3项为什么触发',
])
def test_explanation_words_do_not_hide_unknown_companies(check_focus_parser, question):
    result = check_focus_parser(question)
    assert result['status'] in ('missing_data', 'clarify')
    assert result['plan'] is None
    assert not result['requires_confirmation']
