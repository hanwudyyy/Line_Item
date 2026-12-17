"""Fixed annual financial checks and their exact calculation evidence."""
from __future__ import annotations

import hashlib
import json
from copy import deepcopy

from .base import TaskPlugin, fraction_str
from .. import semantics
from ..dictionary import get_metric
from ..schema import UNIT_MULTIPLIERS

CHECKS = (
    ('增收不增利', ('revenue', 'profit'), '营业收入上升且合并净利润下降',
     '核对营业收入与合并净利润，并查看费用、其他收益及相关附注。'),
    ('利润上升、经营现金流下降', ('profit', 'operating_cash_flow'),
     '合并净利润上升且经营活动产生的现金流量净额下降',
     '查看现金流量表及净利润调节为经营活动现金流量的补充资料。'),
    ('应收账款增速高于营收增速', ('ar', 'revenue'),
     '上年两项金额均大于零，应收账款同比增速严格高于营业收入同比增速',
     '核对应收账款、账龄及坏账准备附注。'),
    ('存货增速高于营收增速', ('inventory', 'revenue'),
     '上年两项金额均大于零，存货同比增速严格高于营业收入同比增速',
     '核对存货构成、余额及跌价准备附注。'),
    ('资产负债率连续三个年度上升', ('total_liabilities', 'assets'),
     '三年资产总计均为正且负债合计均有值，前两年比率 < 上年比率 < 本年比率',
     '核对三年合并资产负债表的负债合计、资产总计及负债构成。'),
)
FORMULAS = (
    '本年营业收入 − 上年营业收入 > 0，且本年合并净利润 − 上年合并净利润 < 0',
    '本年合并净利润 − 上年合并净利润 > 0，且本年经营活动产生的现金流量净额 − 上年经营活动产生的现金流量净额 < 0',
    '同比增速 =（本年金额 − 上年金额）÷ 上年金额 × 100%，应收账款同比增速 − 营业收入同比增速 > 0',
    '同比增速 =（本年金额 − 上年金额）÷ 上年金额 × 100%，存货同比增速 − 营业收入同比增速 > 0',
    '各年资产负债率 = 负债合计 ÷ 资产总计 × 100%，前两年比率 < 上年比率 < 本年比率',
)
STATUS = {'触发': 'triggered', '未触发': 'not_triggered', '无法判断': 'undetermined'}
NOTE = '触发仅提示进一步核查，未触发也不能证明没有风险。'
LABELS = {'profit': '合并净利润', 'operating_cash_flow': '经营活动产生的现金流量净额',
          'assets': '资产总计', 'total_liabilities': '负债合计'}


def calculate_checks(code, name, year, industry, years, metric, meta, focus=None):
    """Evaluate exact annual values; callers independently supply the frozen panel."""
    meta = meta or {}
    template = semantics.normalize_template(meta.get('statement_template'))
    scope = meta.get('scope')
    unit = meta.get('unit')
    currency = meta.get('currency') or ('USD' if meta.get('kind') == 'edgar' else None)
    if not currency and unit in ('元', '万元'):
        currency = 'CNY'
    if not currency and unit == 'USD':
        currency = 'USD'
    annual = list(range(year - 2, year + 1))
    checks = []
    counts = dict.fromkeys(STATUS.values(), 0)

    def amount(v):
        return f'{float(v):,.2f}' + (f' {unit}' if unit else '')

    def derived_value(label, value, display_unit, at_year=year):
        return dict(label=label, year=at_year, value=float(value), value_fraction=fraction_str(value), unit=display_unit)

    for idx, (title, fields, rule, hint) in enumerate(CHECKS, 1):
        window = annual if idx == 5 else annual[1:]
        labels = {f: LABELS.get(f) or get_metric(f)['zh_name'] for f in fields}
        rows = {(y, f): years.get(y, {}).get(f) for y in window for f in fields}
        evidence = [dict(year=y, field=f, label=labels[f], value=float(v) if v is not None else None,
                         value_fraction=fraction_str(v), unit=unit, currency=currency, template=template, scope=scope)
                    for (y, f), v in rows.items()]
        derived = []
        substitutions = []
        reasons = [a['reason'] for f in fields if not (a := semantics.applicability(f, template))['ok']]
        if scope != '合并':
            reasons.append('缺少可核对的合并报表口径')
        if unit not in UNIT_MULTIPLIERS or not currency:
            reasons.append('缺少可统一的币种或金额单位')
        for y in window:
            if y not in years:
                reasons.append(f'{y} 年缺少该公司记录')
            else:
                reasons.extend(f'{y} 年缺少{labels[f]}' for f in fields if rows[y, f] is None)
        if idx in (3, 4):
            reasons.extend(f'{year - 1} 年{labels[f]}必须大于零' for f in fields
                           if (value := rows[year - 1, f]) is not None and value <= 0)
        if idx == 5:
            reasons.extend(f'{y} 年资产总计必须大于零' for y in window
                           if (value := rows[y, 'assets']) is not None and value <= 0)

        if reasons:
            status = '无法判断'
            explanation = '。'.join(reasons) + '。'
        elif idx in (1, 2):
            changes = [rows[year, f] - rows[year - 1, f] for f in fields]
            status = '触发' if changes[0] > 0 > changes[1] else '未触发'
            parts = []
            for f, change in zip(fields, changes):
                suffix = '，亏损收窄，仍在亏损' if f == 'profit' and change > 0 > rows[year, f] else ''
                parts.append(f'{labels[f]}由 {amount(rows[year - 1, f])} 变为 {amount(rows[year, f])}{suffix}')
                substitutions.append(f'{labels[f]}变动 = {amount(rows[year, f])} − {amount(rows[year - 1, f])} = {amount(change)}')
                derived.append(derived_value(f'{labels[f]}变动', change, unit))
                if rows[year - 1, f] > 0:
                    growth = 100 * change / rows[year - 1, f]
                    derived.append(derived_value(f'{labels[f]}同比增速', growth, '%'))
            explanation = '。'.join(parts) + '。'
        elif idx in (3, 4):
            growth_id = {'ar': 'ar_growth_pct', 'revenue': 'revenue_growth_pct'}
            growth = []
            for f in fields:
                value = metric(growth_id[f], year)[0] if f in growth_id else (
                    100 * (rows[year, f] - rows[year - 1, f]) / rows[year - 1, f])
                growth.append(value)
                prior, cur = rows[year - 1, f], rows[year, f]
                substitutions.append(f'{labels[f]}同比增速 =（{amount(cur)} − {amount(prior)}）÷ {amount(prior)} × 100% ≈ {float(value):.2f}%')
                derived.append(derived_value(f'{labels[f]}同比增速', value, '%'))
            change, revenue = growth
            gap = change - revenue
            status = '触发' if gap > 0 else '未触发'
            derived.append(derived_value('增速差', gap, '个百分点'))
            suffix = f'，两者均下降，{labels[fields[0]]}降幅较小' if revenue < change < 0 else ''
            explanation = (f'{labels[fields[0]]}同比 {float(change):.2f}%，营业收入同比 {float(revenue):.2f}%，'
                           f'两者增速差为 {float(gap):.2f} 个百分点{suffix}。')
        else:
            ratios = [metric('debt_to_assets', y)[0] for y in window]
            status = '触发' if ratios[0] < ratios[1] < ratios[2] else '未触发'
            for y, ratio in zip(window, ratios):
                liabilities, assets = rows[y, 'total_liabilities'], rows[y, 'assets']
                substitutions.append(f'{y} 年资产负债率 = {amount(liabilities)} ÷ {amount(assets)} × 100% ≈ {float(ratio):.2f}%')
                derived.append(derived_value('资产负债率', ratio, '%', y))
            explanation = '，'.join(f'{y} 年 {float(ratio):.2f}%' for y, ratio in zip(window, ratios)) + (
                '，三年逐年上升。' if status == '触发' else '，未满足三年逐年上升。')
        item = dict(id=idx, title=title, status=status, rule=rule, formula=FORMULAS[idx - 1], explanation=explanation,
                    evidence=evidence, derived=derived, substitutions=substitutions, review_hint=hint)
        if reasons:
            item['reason'] = explanation
        counts[STATUS[status]] += 1
        checks.append(item)

    record = dict(code=code, name=name, industry=industry, year=year, years=annual, observed=True, checks=checks, counts=counts)
    if focus is not None:
        record['focus'] = focus
    return record


class FinancialChecksTask(TaskPlugin):
    task_id = 'financial_checks'
    tool_name = 'group_compare'
    allowed_plan_keys = frozenset({'task', 'sample', 'year', 'industry', 'company_code', 'focus'})

    def validate_plan_fields(self, plan, context, *, available_fields, available_years):
        code, year = plan.get('company_code'), plan['year']
        err = self.validate_change_fields(plan)
        if err or not code:
            return {'ok': False, 'status': 'invalid_plan', 'error': err or '五项财务检查需要公司代码'}
        company = next((c for c in context.get('companies') or [] if c['code'] == code), None)
        if not company:
            reason = f'企业 {code} 不在当前样本中'
        elif year not in company.get('years', [year]):
            reason = f'{company["name"]} 缺少 {year} 年的报表'
        elif plan['industry'] != (company.get('industry_by_year') or {}).get(str(year), company.get('industry')):
            reason = f'{company["name"]} {year} 年的行业与方案不一致'
        else:
            return None
        return {'ok': False, 'status': 'missing_data', 'missing': {'reason': reason}}

    def validate_change_fields(self, changes):
        if 'company_code' in changes and (not isinstance(changes['company_code'], str) or not changes['company_code']):
            return '公司代码必须为非空字符串'
        if 'focus' in changes and (type(changes['focus']) is not int or not 1 <= changes['focus'] <= 5):
            return '聚焦项目必须为 1–5 的整数'
        return super().validate_change_fields(changes)

    def canonical_params_view(self, params):
        return {k: params[k] for k in self.allowed_plan_keys - {'sample'} if k in params}

    def required_years(self, plan):
        return set(range(plan['year'] - 2, plan['year'] + 1))

    def execute(self, plan, *, selected, dataset_sha256, exclude_set, excluded, compute_metric, rule_version, meta=None):
        code = plan['company_code']
        records = []
        excluded = {}
        target = next((r for r in selected if r[0] == code), None)
        if code in exclude_set:
            excluded[code] = '已按指定条件移除'
        elif target:
            _, name, years = target
            records.append(calculate_checks(code, name, plan['year'], plan['industry'], years,
                                            lambda mid, y: compute_metric(mid, years, y), meta, plan.get('focus')))
        else:
            excluded[code] = f'基准年 {plan["year"]} 未找到企业 {code}'
        counts = records[0]['counts'] if records else dict.fromkeys(STATUS.values(), 0)
        result = dict(version=rule_version, dataset=dataset_sha256, params=deepcopy(plan), records=records,
                      excluded=excluded, groups=[dict(n=len(records), company_code=code, **counts)])
        result['id'] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
        return result

    def recompute_from_csv(self, blob, plan, *, exclude_codes, meta=None):
        from ..query import _execute_extended_dsl
        return _execute_extended_dsl(plan, blob=blob, db_path=None, snapshot_id=None, session_id=None,
                                     exclude_set=exclude_codes, meta=meta)

    def compute_exact_stats(self, result, canon_plan):
        records = result.get('records') or []
        return dict(task=self.task_id, summary_kind=self.task_id, event='financial_checks',
                    observed=dict(n=len(records), count=len(records), rate=None, mean_change=None, records=records),
                    control=dict(n=0, count=0, rate=None, mean_change=None, records=[]),
                    exact_diff_pp=None, diff_pp=None)

    def compare_member_record(self, code, expected, actual, add_mismatch):
        for key in ('code', 'name', 'industry', 'year', 'years', 'focus', 'observed', 'counts', 'checks'):
            if expected.get(key) != actual.get(key):
                add_mismatch(key, expected.get(key), actual.get(key), f'企业 {code} 的五项检查 {key} 与重算不一致')
                return False
        return True

    def compare_groups(self, saved_res, expected_res, exp_stats, saved_exact_groups, add_mismatch):
        if saved_res.get('groups') != expected_res.get('groups'):
            add_mismatch('groups', expected_res.get('groups'), saved_res.get('groups'), '五项检查计数与重算不一致')

    def build_auto_claims(self, study_id, primary, make_scoped_claim_id):
        return [
            dict(claim_id=make_scoped_claim_id(study_id, f'K{c["id"]:02d}'), kind='task_claim',
                 subtype='financial_check', result_id=primary['result_id'], company_code=r['code'],
                 check_id=c['id'], status=c['status'], _auto_generated=True)
            for r in primary['summary'].get('records', []) for c in r['checks']
        ]

    def verify_task_claim(self, claim, *, stats, result):
        for row in result.get('records', []):
            if row['code'] != claim.get('company_code'):
                continue
            for check in row['checks']:
                if check['id'] == claim.get('check_id') and check['status'] == claim.get('status'):
                    return {'ok': True, 'rendered_text': f"{row['name']} {row['year']} 年第 {check['id']} 项「{check['title']}」：{check['status']}。{check['explanation']}"}
        return {'ok': False, 'error_code': 'financial_check_mismatch', 'failed_fields': ['check_id', 'status'],
                'reason': '检查编号或状态与结果不一致'}

    def format_condition(self, plan, **kwargs):
        focus = f" · 聚焦第 {plan['focus']} 项" if plan.get('focus') else ''
        return f"五项财务检查 · {plan['company_code']} · {plan['year']} 年{focus}"

    def render_primary_lines(self, primary, summary, recomp):
        note = [NOTE, '']
        for r in summary.get('records', []):
            note.extend([f"**{r['name']}（{r['code']}） · 目标年度 {r['year']} · 样本年度 " +
                         '、'.join(map(str, r['years'])) + '**', ''])
            if r.get('focus'):
                note.extend([f"本轮聚焦第 {r['focus']} 项。", ''])
            for c in r['checks']:
                note.extend([f"#### {c['id']}. {c['title']} · {c['status']}", '',
                             f"- 固定规则：{c['rule']}。", f"- 公式：{c['formula']}。", f"- 判断依据：{c['explanation']}",
                             f"- 人工核验：{c['review_hint']}", '',
                             '| 年度 | 原始报表项目 | 金额 | 单位 | 币种 | 模板 | 口径 |',
                             '| --- | --- | ---: | --- | --- | --- | --- |'])
                for e in c['evidence']:
                    v = f"{e['value']:,.2f}（精确值 {e['value_fraction']}）" if e['value'] is not None else '缺失'
                    note.append(f"| {e['year']} | {e['label']} | {v} | {e['unit'] or '缺失'} | "
                                f"{e['currency'] or '缺失'} | {e['template']} | {e['scope'] or '缺失'} |")
                note.append('')
                note.extend(f'- {line}' for line in c['substitutions'])
                note.extend(f"- {d['year']} 年{d['label']}：{d['value']:.2f} {d['unit']}（精确值 {d['value_fraction']}）"
                            for d in c['derived'])
                note.append('')
        return note
