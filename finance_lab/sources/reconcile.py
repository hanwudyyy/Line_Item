"""B6-2：先判可比性，再选值。

对账只比较同一主体、同一实际期间、同一原表含义、同一范围与币种的值：
- 按报告期累计差分得到的单季值 与 来源单季表；
- 年报（按报告期接口） 与 年度样本（年报接口）；
- 来源单季表四季之和 与 年报全年值；
- 年报期末余额 与 年度样本。

容差只按可核实的精度计算（东方财富金额精确到分，差分有两个输入时容差 0.02 元），不按金额末尾的零推断。
超出容差的记为冲突：冻结各候选与差额，阻断受影响的单季值，人工裁决前不选值。
同一上游的两个接口一致只算一致性检查，不算独立核实。
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from typing import Any, Iterable

from ..quarters import single_quarter
from .registry import independent

POLICY = 'reconcile-v1'
CENT = Fraction(1, 100)


def _f(v) -> Fraction:
    return v if isinstance(v, Fraction) else Fraction(Decimal(str(v)))


def _cmp(a: Fraction, b: Fraction, tol: Fraction) -> tuple[str, Fraction]:
    d = a - b
    if d == 0:
        return 'match', d
    return ('rounding' if abs(d) <= tol else 'conflict'), d


def reconcile_company(code: str, facts: Iterable, quarterly: dict[tuple, dict], annual: dict[int, dict[str, Any]],
                      sources: tuple[str, ...] = ('em_report', 'em_quarterly')) -> dict[str, Any]:
    """返回 {'checks': [...], 'blocked': {key: reason}, 'summary': {...}}。"""
    obs: dict[tuple, Any] = {}
    for f in facts:
        p = f.period
        obs[(f.field, p.fiscal_year, p.fiscal_quarter or 4)] = f
    checks: list[dict] = []
    blocked: dict[str, str] = {}

    def add(kind, field, fy, q, a, b, tol, la, lb):
        status, d = _cmp(a, b, tol)
        item = {'kind': kind, 'field': field, 'fiscal_year': fy, 'quarter': q, 'status': status,
                'values': {la: str(a if a.denominator != 1 else a.numerator), lb: str(b if b.denominator != 1 else b.numerator)},
                'difference': str(float(d)) if d.denominator != 1 else str(d.numerator), 'tolerance': str(float(tol))}
        checks.append(item)
        return status, item

    for (fld, fy, q), qv in sorted(quarterly.items()):
        cur = obs.get((fld, fy, q))
        if cur is None:
            continue
        prev = obs.get((fld, fy, q - 1)) if q > 1 else None
        if q > 1 and prev is None:
            continue
        try:
            sq = single_quarter(cur, prev)
        except ValueError:
            continue
        status, item = add('single_quarter', fld, fy, q, sq.value, _f(qv['value']), 2 * CENT if q > 1 else CENT,
                           'em_report 差分', 'em_quarterly 单季')
        if status == 'conflict':
            blocked[f'{fy}Q{q}:{fld}'] = (f'{fy} 年第{"一二三四"[q - 1]}季度累计差分与来源单季表相差 {item["difference"]} 元，'
                                         '超出取整范围，待人工核对原文')
    for fy, vals in sorted(annual.items()):
        for fld, av in vals.items():
            if av is None:
                continue
            cur = obs.get((fld, fy, 4))
            if cur is None:
                continue
            status, item = add('annual', fld, fy, 4, _f(cur.value), _f(av), CENT, 'em_report 年报', '年度样本')
            if status == 'conflict':
                blocked[f'{fy}Q4:{fld}'] = f'{fy} 年报{fld}与年度样本不一致（相差 {item["difference"]} 元），待人工核对'
    for fld in {k[0] for k in quarterly}:
        for fy in {k[1] for k in quarterly if k[0] == fld}:
            qs = [quarterly.get((fld, fy, q)) for q in range(1, 5)]
            fy_obs = obs.get((fld, fy, 4))
            if all(qs) and fy_obs is not None:
                add('four_quarters', fld, fy, 4, sum((_f(x['value']) for x in qs), Fraction()), _f(fy_obs.value),
                    4 * CENT, 'em_quarterly 四季合计', 'em_report 全年')
    summary: dict[str, int] = {}
    for c in checks:
        summary[c['status']] = summary.get(c['status'], 0) + 1
    return {'code': code, 'policy': POLICY, 'checks': checks, 'blocked': blocked, 'summary': summary,
            'independent_sources': independent(sources),
            'note': '两个接口来自同一上游（定期报告经东方财富整理），一致只说明整理过程没有出错，不算独立核实'
            if independent(sources) == 1 else ''}
