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

from .core import EXPECTED_HEADER, FIELDS, decode_csv_bytes, run as run_v01
from .schema import normalize_stock_code
from .dictionary import canonical_metric_id, get_metric
from .import_csv import _detect_csv_layout
from .intent import validate_plan
from .metrics_engine import evaluate_metric
from .storage import RULE_VERSION, _authorize_snapshot, _connect, run_from_snapshot
from .tasks import get_task, has_task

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
    params = result.get('params') or {}
    task = params.get('task')
    if isinstance(task, str) and has_task(task):
        return get_task(task).compute_group_diff_pp(result, summary)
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
    peer_plan: dict | None = None,
) -> tuple[str, list[tuple[str, str, dict[int, dict[str, Fraction | None]]]]]:
    with _connect(db_path, read_only=True) as con:
        info = _authorize_snapshot(con, snapshot_id, session_id=session_id)
        base_rows = con.execute(
            '''SELECT c.code, t.company_id, t.display_name, t.industry_name, t.sub_industry
               FROM financial_periods t
               JOIN companies c ON c.company_id = t.company_id
               WHERE t.snapshot_id = ? AND t.year = ?
               ORDER BY c.code''',
            [snapshot_id, year],
        ).fetchall()

        if not any(r[3] == industry for r in base_rows):
            return info['dataset_sha256'], []

        placeholders = ','.join('?' for _ in years_needed)
        period_rows = con.execute(
            f'''SELECT company_id, year
                FROM financial_periods
                WHERE snapshot_id = ? AND year IN ({placeholders})''',
            [snapshot_id, *years_needed],
        ).fetchall()
        value_rows = con.execute(
            f'''SELECT company_id, year, field, amount
                FROM financial_values
                WHERE snapshot_id = ? AND year IN ({placeholders}) AND amount IS NOT NULL''',
            [snapshot_id, *years_needed],
        ).fetchall()

    by_comp_periods: dict[str, set[int]] = {}
    for comp_id, p_year in period_rows:
        by_comp_periods.setdefault(comp_id, set()).add(int(p_year))

    by_comp_values: dict[str, dict[int, dict[str, Fraction | None]]] = {}
    for comp_id, v_year, field, amount in value_rows:
        ymap = by_comp_values.setdefault(comp_id, {})
        frow = ymap.setdefault(int(v_year), {})
        frow[field] = Fraction(amount)

    ordered: list[tuple[str, str, dict[int, dict[str, Fraction | None]]]] = []
    labels = {}
    for code, comp_id, display_name, sector, sub in base_rows:
        if sector != industry:
            if pre_excluded is not None and code not in pre_excluded:
                pre_excluded[code] = f'基准年行业为 {sector}，与所选 {industry} 不符'
            continue
        ymap: dict[int, dict[str, Fraction | None]] = {}
        labels[code] = sub
        comp_vals = by_comp_values.get(comp_id, {})
        for yr in sorted(by_comp_periods.get(comp_id, ())):
            ymap[yr] = dict(comp_vals.get(yr, {}))
        ordered.append((code, display_name, ymap))
    return info['dataset_sha256'], _select_peers(ordered, labels, peer_plan, pre_excluded)


def _load_panel_from_blob(
    blob: bytes,
    year: int,
    industry: str,
    years_needed: list[int],
    *,
    pre_excluded: dict[str, str] | None = None,
    peer_plan: dict | None = None,
) -> tuple[str, list[tuple[str, str, dict[int, dict[str, Fraction | None]]]]]:
    rows = csv.DictReader(io.StringIO(decode_csv_bytes(blob)))
    _is_v2, _has_sub, value_fields = _detect_csv_layout(rows.fieldnames)

    records_by_code: dict[str, dict[int, tuple[str, str, dict[str, Fraction | None]]]] = {}
    labels = {}
    seen_keys: set[tuple[str, int]] = set()
    row_count = 0
    for n, row in enumerate(rows, 2):
        if None in row or None in row.values() or not all(row[k].strip() for k in FIELDS[:4]):
            raise ValueError(f'第 {n} 行标识或列数有误')
        row_count += 1
        # 与导入时一致的代码规范化（如 SH600519 → 600519，TSLA.US → TSLA），否则复算找不到企业。
        code = normalize_stock_code(row['code'])[1]
        label = row['name'].strip()
        sector = row['industry'].strip()
        try:
            yr = int(row['year'].strip())
        except ValueError:
            raise ValueError(f'第 {n} 行 year 列的年份“{row["year"].strip()}”不是有效整数') from None

        if (code, yr) in seen_keys:
            raise ValueError('重复公司年度，请先核对版本')
        seen_keys.add((code, yr))
        if yr == year and sector == industry:
            labels[code] = (row.get('sub_industry') or '').strip() or None

        field_vals: dict[str, Fraction | None] = {}
        for field in value_fields:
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
                field_vals[field] = Fraction(s)
            else:
                field_vals[field] = None
        records_by_code.setdefault(code, {})[yr] = (label, sector, field_vals)

    if row_count == 0:
        raise ValueError('空样本')

    dataset_sha256 = hashlib.sha256(blob).hexdigest()
    base_candidates = [
        (code, *yr_map[year])
        for code, yr_map in sorted(records_by_code.items())
        if year in yr_map
    ]
    if not any(sector == industry for _, _, sector, _ in base_candidates):
        return dataset_sha256, []

    years_set = set(years_needed)
    ordered: list[tuple[str, str, dict[int, dict[str, Fraction | None]]]] = []
    for code, label, sector, _ in base_candidates:
        if sector != industry:
            if pre_excluded is not None and code not in pre_excluded:
                pre_excluded[code] = f'基准年行业为 {sector}，与所选 {industry} 不符'
            continue
        ymap: dict[int, dict[str, Fraction | None]] = {}
        for yr, (_, _, vals) in sorted(records_by_code[code].items()):
            if yr in years_set:
                ymap[yr] = dict(vals)
        ordered.append((code, label, ymap))
    return dataset_sha256, _select_peers(ordered, labels, peer_plan, pre_excluded)


def _select_peers(ordered, labels: dict[str, str | None], plan: dict | None, excluded: dict | None):
    if plan is None:
        return ordered
    from .tasks.peer_compare import peer_members

    codes = peer_members(plan, labels, excluded)
    return [row for row in ordered if row[0] in codes]


def _compute_metric(
    metric_id: str,
    year_map: dict[int, dict[str, Fraction | None]],
    target_year: int,
) -> tuple[Fraction | None, str | None]:
    canonical = canonical_metric_id(metric_id)
    try:
        return evaluate_metric(canonical, year_map, target_year)
    except KeyError as exc:
        raise ValueError(f'暂不支持执行的指标: {metric_id}') from exc


def _execute_extended_dsl(
    plan: dict,
    *,
    blob: bytes | None,
    db_path: Path | str | None,
    snapshot_id: str | None,
    session_id: str | None,
    exclude_set: set[str],
    meta: dict | None = None,
) -> dict:
    task = plan['task']
    plugin = get_task(task)
    year = plan['year']
    industry = plan['industry']
    years_needed = sorted(plugin.required_years(plan))

    excluded: dict[str, str] = {}
    peer_plan = plan if task == 'peer_compare' else None
    # DuckDB stores imported amounts at a fixed scale. Check thresholds against the
    # original decimal amounts when the authorized snapshot supplies its CSV.
    use_source_csv = task == 'financial_checks' and blob is not None
    if db_path is not None and snapshot_id is not None and not use_source_csv:
        dataset_sha256, selected = _load_panel_from_snapshot(
            db_path, snapshot_id, year, industry, years_needed, session_id, pre_excluded=excluded, peer_plan=peer_plan
        )
    elif blob is not None:
        dataset_sha256, selected = _load_panel_from_blob(
            blob, year, industry, years_needed, pre_excluded=excluded, peer_plan=peer_plan
        )
    else:
        raise ValueError('缺少数据源：需提供 blob 或 db_path+snapshot_id')

    if not selected:
        raise ValueError('基准年或行业无数据')

    return plugin.execute(
        plan,
        selected=selected,
        dataset_sha256=dataset_sha256,
        exclude_set=exclude_set,
        excluded=excluded,
        compute_metric=_compute_metric,
        rule_version=RULE_VERSION,
        **({'meta': meta} if task == 'financial_checks' else {}),
    )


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

    plugin = get_task(validated_plan['task'])
    is_v01_standard = plugin.is_v01_standard(validated_plan, exclude_set)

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
        meta = None
        if validated_plan['task'] == 'financial_checks':
            blob = context.get('_financial_checks_csv', blob)
            meta = context.get('_financial_checks_meta')
            if meta is None:
                meta = {k: context.get(k) for k in ('scope', 'unit', 'currency', 'statement_template')}
                if blob is None and meta['unit'] == '万元':
                    meta['unit'] = '元'  # Imported snapshot amounts are stored in yuan.
        result = _execute_extended_dsl(
            validated_plan,
            blob=blob,
            db_path=db_path,
            snapshot_id=effective_snapshot_id,
            session_id=session_id,
            exclude_set=exclude_set,
            meta=meta,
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
