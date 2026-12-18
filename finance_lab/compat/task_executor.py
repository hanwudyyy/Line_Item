"""旧任务执行器：从原始输入独立计算五类任务，不经过操作程序。

G3-7 起，已登记样本的新计算（快答确认、稳健性检查、继续探索）都由 ``ops.confirmed`` 执行。这里只服务三种情况：
1. 历史研究包与结果的离线复算（``TaskPlugin.recompute_from_csv``）；
2. 没有登记样本原文的历史快照，例如旧页面上传的 CSV，或样本文件已更新的旧快照；
3. 与操作程序的等价核对（``ops.golden``、``ops.equivalence``）。
不要在这里增加新任务或新口径。
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from ..dictionary import canonical_metric_id
from ..metrics_engine import evaluate_metric
from ..storage import RULE_VERSION
from ..tasks import get_task


def load_panel_from_blob(
    blob: bytes,
    year: int,
    industry: str,
    years_needed: list[int],
    *,
    pre_excluded: dict[str, str] | None = None,
) -> tuple[str, list[tuple[str, str, dict[int, dict[str, Fraction | None]]]]]:
    from ..dataset_reader import read_rows  # G3-2：与操作层 Panel 同一读取接口
    data = read_rows(blob)
    dataset_sha256 = data.dataset_sha256
    records_by_code = data.rows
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
    return dataset_sha256, ordered


def compute_metric(
    metric_id: str,
    year_map: dict[int, dict[str, Fraction | None]],
    target_year: int,
) -> tuple[Fraction | None, str | None]:
    canonical = canonical_metric_id(metric_id)
    try:
        return evaluate_metric(canonical, year_map, target_year)
    except KeyError as exc:
        raise ValueError(f'暂不支持执行的指标: {metric_id}') from exc


def execute_extended_dsl(
    plan: dict,
    *,
    blob: bytes | None,
    db_path: Path | str | None,
    snapshot_id: str | None,
    session_id: str | None,
    exclude_set: set[str],
) -> dict:
    task = plan['task']
    plugin = get_task(task)
    year = plan['year']
    industry = plan['industry']
    years_needed = sorted(plugin.required_years(plan))

    excluded: dict[str, str] = {}
    if db_path is not None and snapshot_id is not None:
        from ..query import _load_panel_from_snapshot
        dataset_sha256, selected = _load_panel_from_snapshot(
            db_path, snapshot_id, year, industry, years_needed, session_id, pre_excluded=excluded
        )
    elif blob is not None:
        dataset_sha256, selected = load_panel_from_blob(
            blob, year, industry, years_needed, pre_excluded=excluded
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
        compute_metric=compute_metric,
        rule_version=RULE_VERSION,
    )
