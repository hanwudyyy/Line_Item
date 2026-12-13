"""A2 controlled query execution layer bridging validated DSL plans to 0.1/DuckDB engines."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

import duckdb

from .core import EXPECTED_HEADER, FIELDS, decode_csv_bytes, run as run_v01
from .intent import validate_plan
from .storage import RULE_VERSION, _authorize_snapshot, _connect, run_from_snapshot

_OPS = {
    'gt': lambda a, b: a > b,
    'ge': lambda a, b: a >= b,
    'lt': lambda a, b: a < b,
    'le': lambda a, b: a <= b,
}


def _compute_universe_digest(dataset: str, year: int, industry: str, result: dict) -> str:
    payload = {
        'dataset': dataset,
        'year': year,
        'industry': industry,
        'eligible_codes': sorted(r['code'] for r in result['records']),
        'excluded_codes': sorted(result['excluded'].keys()),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    ).hexdigest()[:16]


def _compute_group_diff_pp(result: dict, summary: str | None) -> float | None:
    groups = result.get('groups') or []
    if len(groups) < 2:
        return None
    g0, g1 = groups[0], groups[1]
    if not g0.get('n') or not g1.get('n'):
        return None
    if summary == 'mean_diff':
        m0, m1 = g0.get('mean_change'), g1.get('mean_change')
        if m0 is None or m1 is None:
            return None
        return float(Fraction(str(m0)) - Fraction(str(m1)))
    if 'down' in g0 and 'down' in g1:
        r0 = Fraction(g0['down'], g0['n'])
        r1 = Fraction(g1['down'], g1['n'])
        return float(100 * (r0 - r1))
    return None


def _load_panel_from_snapshot(
    db_path: Path | str,
    snapshot_id: str,
    year: int,
    industry: str,
    years_needed: list[int],
    session_id: str | None,
    *,
    pre_excluded: dict[str, str] | None = None,
) -> tuple[str, list[tuple[str, str, dict[int, dict[str, Fraction | None]]]]]:
    with _connect(db_path, read_only=True) as con:
        info = _authorize_snapshot(con, snapshot_id, session_id=session_id)
        placeholders = ','.join('?' for _ in years_needed)
        rows = con.execute(
            f'''SELECT c.code, t.display_name, t.industry_name, f.year, f.ar, f.revenue, f.assets, f.profit
                FROM financials t
                JOIN companies c ON c.company_id = t.company_id
                LEFT JOIN financials f
                  ON f.snapshot_id = t.snapshot_id
                 AND f.company_id = t.company_id
                 AND f.year IN ({placeholders})
                WHERE t.snapshot_id = ? AND t.year = ?
                ORDER BY c.code, f.year''',
            [*years_needed, snapshot_id, year],
        ).fetchall()

    if not any(r[2] == industry for r in rows):
        return info['dataset_sha256'], []

    by_code: dict[str, tuple[str, dict[int, dict[str, Fraction | None]]]] = {}
    for code, display_name, sector, f_year, ar, rev, assets, profit in rows:
        if sector != industry:
            if pre_excluded is not None and code not in pre_excluded:
                pre_excluded[code] = f'基准年行业为 {sector}，与所选 {industry} 不符'
            continue
        _, year_map = by_code.setdefault(code, (display_name, {}))
        if f_year is not None:
            year_map[int(f_year)] = {
                'ar': Fraction(ar) if ar is not None else None,
                'revenue': Fraction(rev) if rev is not None else None,
                'assets': Fraction(assets) if assets is not None else None,
                'profit': Fraction(profit) if profit is not None else None,
            }
    ordered = [(code, name, ymap) for code, (name, ymap) in sorted(by_code.items())]
    return info['dataset_sha256'], ordered


def _load_panel_from_blob(
    blob: bytes,
    year: int,
    industry: str,
    years_needed: list[int],
    *,
    pre_excluded: dict[str, str] | None = None,
) -> tuple[str, list[tuple[str, str, dict[int, dict[str, Fraction | None]]]]]:
    rows = csv.DictReader(io.StringIO(decode_csv_bytes(blob)))
    if rows.fieldnames != FIELDS:
        raise ValueError(f'列名或顺序不符合模板，正确列名应为：{EXPECTED_HEADER}')
    values = []
    for n, row in enumerate(rows, 2):
        if None in row or None in row.values() or not all(row[k].strip() for k in FIELDS[:4]):
            raise ValueError(f'第 {n} 行标识或列数有误')
        try:
            yr = int(row['year'].strip())
        except ValueError:
            raise ValueError(f'第 {n} 行 year 列的年份“{row["year"].strip()}”不是有效整数') from None
        nums = []
        for field in FIELDS[4:]:
            s = row[field].strip()
            if s:
                try:
                    d = Decimal(s)
                except InvalidOperation:
                    raise ValueError(
                        f'第 {n} 行 {field} 列的值“{s}”不是数字；请去掉千分位逗号、百分号或 NA，缺失请留空'
                    ) from None
                if not d.is_finite():
                    raise ValueError(f'第 {n} 行 {field} 列存在非有限值')
            nums.append(s or None)
        values.append((*[row[k].strip() for k in FIELDS[:3]], yr, *nums))
    if not values:
        raise ValueError('空样本')

    with duckdb.connect(':memory:', config={'enable_external_access': 'false'}) as db:
        db.execute(
            'CREATE TABLE f(code VARCHAR, label VARCHAR, sector VARCHAR, yr INT, '
            'ar VARCHAR, rev VARCHAR, assets VARCHAR, profit VARCHAR)'
        )
        db.executemany('INSERT INTO f VALUES (?,?,?,?,?,?,?,?)', values)
        if db.execute('SELECT code, yr FROM f GROUP BY code, yr HAVING count(*)>1').fetchone():
            raise ValueError('重复公司年度，请先核对版本')
        placeholders = ','.join('?' for _ in years_needed)
        selected = db.execute(
            f'''SELECT t.code, t.label, t.sector, f.yr, f.ar, f.rev, f.assets, f.profit
                FROM f t
                LEFT JOIN f ON f.code = t.code AND f.yr IN ({placeholders})
                WHERE t.yr = ?
                ORDER BY t.code, f.yr''',
            [*years_needed, year],
        ).fetchall()

    dataset_sha256 = hashlib.sha256(blob).hexdigest()
    if not any(r[2] == industry for r in selected):
        return dataset_sha256, []

    by_code: dict[str, tuple[str, dict[int, dict[str, Fraction | None]]]] = {}
    for code, label, sector, f_yr, ar, rev, assets, profit in selected:
        if sector != industry:
            if pre_excluded is not None and code not in pre_excluded:
                pre_excluded[code] = f'基准年行业为 {sector}，与所选 {industry} 不符'
            continue
        _, year_map = by_code.setdefault(code, (label, {}))
        if f_yr is not None:
            year_map[int(f_yr)] = {
                'ar': Fraction(ar) if ar is not None else None,
                'revenue': Fraction(rev) if rev is not None else None,
                'assets': Fraction(assets) if assets is not None else None,
                'profit': Fraction(profit) if profit is not None else None,
            }
    ordered = [(code, name, ymap) for code, (name, ymap) in sorted(by_code.items())]
    return dataset_sha256, ordered


def _compute_metric(
    metric_id: str,
    year_map: dict[int, dict[str, Fraction | None]],
    target_year: int,
) -> tuple[Fraction | None, str | None]:
    curr = year_map.get(target_year)
    prev = year_map.get(target_year - 1)

    if metric_id == 'ar_minus_revenue_growth_pp':
        if not prev or not curr:
            return None, '缺相邻年份或必要字段'
        ar0, rev0 = prev['ar'], prev['revenue']
        ar1, rev1 = curr['ar'], curr['revenue']
        if None in (ar0, rev0, ar1, rev1):
            return None, '缺相邻年份或必要字段'
        if ar0 <= 0 or rev0 <= 0:
            return None, '基期应收、营收或资产非正'
        return 100 * (ar1 / ar0 - rev1 / rev0), None

    if metric_id == 'revenue_growth_pct':
        if not prev or not curr or prev['revenue'] is None or curr['revenue'] is None:
            return None, '缺上年或当年营业收入'
        if prev['revenue'] <= 0:
            return None, '基期营业收入非正'
        return 100 * (curr['revenue'] - prev['revenue']) / prev['revenue'], None

    if metric_id == 'ar_growth_pct':
        if not prev or not curr or prev['ar'] is None or curr['ar'] is None:
            return None, '缺上年或当年应收账款'
        if prev['ar'] <= 0:
            return None, '基期应收账款非正'
        return 100 * (curr['ar'] - prev['ar']) / prev['ar'], None

    if metric_id == 'roa':
        if not prev or not curr:
            return None, '缺相邻年份或必要字段'
        a0, a1, p1 = prev['assets'], curr['assets'], curr['profit']
        if None in (a0, a1, p1):
            return None, '缺相邻年份或必要字段'
        if a0 <= 0 or a1 <= 0:
            return None, '基期应收、营收或资产非正'
        return 200 * p1 / (a0 + a1), None

    if metric_id == 'net_margin':
        if not curr or curr['revenue'] is None or curr['profit'] is None:
            return None, '缺当年营收或净利润'
        if curr['revenue'] <= 0:
            return None, '当年营业收入非正'
        return 100 * curr['profit'] / curr['revenue'], None

    raise ValueError(f'暂不支持执行的指标: {metric_id}')


def _execute_extended_dsl(
    plan: dict,
    *,
    blob: bytes | None,
    db_path: Path | str | None,
    snapshot_id: str | None,
    session_id: str | None,
    exclude_set: set[str],
) -> dict:
    task = plan['task']
    year = plan['year']
    industry = plan['industry']
    gb = plan['group_by']
    g_metric = gb['metric']
    g_op = gb['op']
    threshold = Fraction(str(gb['threshold_pp']))

    years_needed = {year - 1, year}
    if task == 'compare':
        horizon = plan['outcome']['horizon']
        years_needed.update({year + horizon - 1, year + horizon})

    excluded: dict[str, str] = {}
    if db_path is not None and snapshot_id is not None:
        dataset_sha256, selected = _load_panel_from_snapshot(
            db_path, snapshot_id, year, industry, sorted(years_needed), session_id, pre_excluded=excluded
        )
    elif blob is not None:
        dataset_sha256, selected = _load_panel_from_blob(
            blob, year, industry, sorted(years_needed), pre_excluded=excluded
        )
    else:
        raise ValueError('缺少数据源：需提供 blob 或 db_path+snapshot_id')

    if not selected:
        raise ValueError('基准年或行业无数据')

    op_fn = _OPS[g_op]
    records = []
    exact_changes: dict[str, Fraction] = {}

    for code, name, ymap in selected:
        if code in exclude_set:
            excluded[code] = '已按指定条件移除'
            continue

        g_val, g_err = _compute_metric(g_metric, ymap, year)
        if g_err is not None or g_val is None:
            excluded[code] = g_err or '缺少必要字段'
            continue

        observed = op_fn(g_val, threshold)

        if task == 'screen':
            records.append(
                {
                    'code': code,
                    'name': name,
                    'metric_value': float(g_val),
                    'matched': observed,
                    'observed': observed,
                }
            )
            continue

        outcome = plan['outcome']
        o_metric = outcome['metric']
        horizon = outcome['horizon']
        event = outcome['event']

        now_val, now_err = _compute_metric(o_metric, ymap, year)
        later_val, later_err = _compute_metric(o_metric, ymap, year + horizon)
        if now_err is not None or later_err is not None or now_val is None or later_val is None:
            excluded[code] = now_err or later_err or '缺次年结果字段'
            continue

        delta = later_val - now_val
        exact_changes[code] = delta
        if event == 'increase':
            event_hit = later_val > now_val
        else:
            event_hit = later_val < now_val

        rec = {
            'code': code,
            'name': name,
            'metric_value': float(g_val),
            'outcome_pct': float(now_val),
            'next_outcome_pct': float(later_val),
            'change_pct': float(delta),
            'down': later_val < now_val,
            'event': event,
            'event_hit': event_hit,
            'observed': observed,
        }
        if event == 'increase':
            rec['up'] = event_hit
        if g_metric == 'ar_minus_revenue_growth_pp':
            rec['gap_pp'] = float(g_val)
        if o_metric == 'roa':
            rec['roa_pct'] = float(now_val)
            rec['next_roa_pct'] = float(later_val)
        records.append(rec)

    groups = []
    if task == 'screen':
        for flag in (True, False):
            subset = [r for r in records if r['observed'] == flag]
            groups.append(
                {
                    'n': len(subset),
                    'matched': len(subset) if flag else 0,
                    'rate': len(subset) / len(records) if records else None,
                }
            )
    else:
        summary_kind = plan['summary']
        for flag in (True, False):
            subset = [r for r in records if r['observed'] == flag]
            n = len(subset)
            k = sum(1 for r in subset if r['event_hit'])
            mean_chg = (
                float(sum((exact_changes[r['code']] for r in subset), Fraction(0)) / n)
                if n
                else None
            )
            entry: dict = {
                'n': n,
                'event': event,
                'event_count': k,
                'down': k,
                'rate': k / n if n else None,
            }
            if event == 'increase':
                entry['up'] = k
            if summary_kind == 'mean_diff':
                entry['mean_change'] = mean_chg
            groups.append(entry)

    result = {
        'version': RULE_VERSION,
        'dataset': dataset_sha256,
        'params': deepcopy(plan),
        'records': records,
        'excluded': excluded,
        'groups': groups,
    }
    result['id'] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
    return result


def execute_confirmed_plan(
    intent_result: dict,
    *,
    confirmed: bool,
    context: dict,
    blob: bytes | None = None,
    db_path: Path | str | None = None,
    snapshot_id: str | None = None,
    session_id: str | None = None,
    parent_execution: dict | None = None,
    exclude_codes: set[str] | list[str] | None = None,
) -> dict:
    """Execute a user-confirmed, validated DSL plan and compare against parent universe if given."""
    if confirmed is not True:
        raise ValueError('方案尚未经用户确认，禁止执行查询')

    if not isinstance(intent_result, dict):
        raise ValueError('方案未通过校验，禁止执行查询')
    if intent_result.get('status') not in ('executable', 'executable_with_defaults'):
        raise ValueError('方案未通过校验，禁止执行查询')
    validation_flag = intent_result.get('validation')
    if not isinstance(validation_flag, dict) or validation_flag.get('ok') is not True:
        raise ValueError('方案未通过校验，禁止执行查询')
    plan = intent_result.get('plan')
    if not isinstance(plan, dict):
        raise ValueError('方案未通过校验，禁止执行查询')

    recheck = validate_plan(plan, context)
    if not recheck['ok']:
        raise ValueError(
            recheck.get('missing', {}).get('reason')
            or recheck.get('error')
            or '方案未通过校验，禁止执行查询'
        )
    validated_plan = recheck['plan']

    effective_snapshot_id = snapshot_id or context.get('snapshot_id')
    exclude_set = {str(c).strip() for c in (exclude_codes or []) if str(c).strip()}

    is_v01_standard = (
        validated_plan['task'] == 'compare'
        and validated_plan['group_by']['metric'] == 'ar_minus_revenue_growth_pp'
        and validated_plan['group_by']['op'] in ('gt', 'ge')
        and validated_plan.get('outcome') == {'metric': 'roa', 'horizon': 1, 'event': 'decrease'}
        and validated_plan.get('summary') == 'event_rate'
        and not exclude_set
    )

    if is_v01_standard:
        gb = validated_plan['group_by']
        if db_path is not None and effective_snapshot_id is not None:
            result = run_from_snapshot(
                db_path,
                effective_snapshot_id,
                year=validated_plan['year'],
                industry=validated_plan['industry'],
                op=gb['op'],
                threshold_pp=gb['threshold_pp'],
                session_id=session_id,
            )
        elif blob is not None:
            result = run_v01(
                blob,
                year=validated_plan['year'],
                industry=validated_plan['industry'],
                op=gb['op'],
                threshold_pp=gb['threshold_pp'],
            )
        else:
            raise ValueError('缺少数据源：需提供 blob 或 db_path+snapshot_id')
    else:
        result = _execute_extended_dsl(
            validated_plan,
            blob=blob,
            db_path=db_path,
            snapshot_id=effective_snapshot_id,
            session_id=session_id,
            exclude_set=exclude_set,
        )

    universe_digest = _compute_universe_digest(
        result['dataset'],
        validated_plan['year'],
        validated_plan['industry'],
        result,
    )
    summary_kind = validated_plan.get('summary')
    group_diff_pp = _compute_group_diff_pp(result, summary_kind)

    moved_companies: list[dict] = []
    universe_changes = {'added': [], 'removed': []}
    sorted_excludes = sorted(exclude_set)

    if parent_execution is not None:
        parent_excludes = sorted(parent_execution.get('exclude_codes') or [])
        if intent_result.get('same_universe') is True and sorted_excludes == parent_excludes:
            if universe_digest != parent_execution.get('universe_digest'):
                raise ValueError('仅修改分组条件时母样本摘要发生意外变化')

        prev_records = {r['code']: r for r in parent_execution['result']['records']}
        curr_records = {r['code']: r for r in result['records']}
        prev_codes = set(prev_records)
        curr_codes = set(curr_records)
        universe_changes = {
            'added': sorted(curr_codes - prev_codes),
            'removed': sorted(prev_codes - curr_codes),
        }
        for code in sorted(prev_codes & curr_codes):
            if prev_records[code]['observed'] != curr_records[code]['observed']:
                moved_companies.append(
                    {
                        'code': code,
                        'name': curr_records[code]['name'],
                        'from_observed': prev_records[code]['observed'],
                        'to_observed': curr_records[code]['observed'],
                    }
                )

    return {
        'plan': validated_plan,
        'parent_plan_id': intent_result.get('parent_plan_id'),
        'diff': deepcopy(intent_result.get('diff') or []),
        'same_universe': intent_result.get('same_universe'),
        'mode': intent_result.get('mode'),
        'model_version': intent_result.get('model_version'),
        'prompt_version': intent_result.get('prompt_version'),
        'confirmed': True,
        'snapshot_id': effective_snapshot_id,
        'result': result,
        'universe_digest': universe_digest,
        'moved_companies': moved_companies,
        'universe_changes': universe_changes,
        'group_diff_pp': group_diff_pp,
        'exclude_codes': sorted_excludes,
    }
