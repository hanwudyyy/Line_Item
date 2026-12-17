"""操作层的数据面板：从样本 CSV 读出全部公司、全部年度的精确分数值。

与任务层 ``query._load_panel_from_blob`` 使用相同的解析规则（代码规范化、
Fraction 精确值、空值即缺失），但不按单一年度和行业预先过滤，
便于操作之间自由组合（同一程序里可以取不同年份、不同参照系）。
"""
from __future__ import annotations

import csv
import hashlib
import io
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from ..core import decode_csv_bytes
from ..import_csv import _detect_csv_layout
from ..metrics_engine import evaluate_metric
from ..dictionary import canonical_metric_id
from ..schema import normalize_stock_code

YearRow = dict[str, Fraction | None]


class Panel:
    def __init__(self, dataset_sha256: str, rows: dict[str, dict[int, tuple[str, str, YearRow]]], fields: list[str],
                 periods: dict[str, dict[int, dict]] | None = None):
        self.dataset_sha256 = dataset_sha256
        self._rows = rows
        self.fields = list(fields)
        self.sub_industries: dict[tuple[str, int], str] = {}
        # D-01：各公司各财年的期末日期与披露日期（样本元数据提供；内置样本没有）
        self.periods = periods or {}
        self.metadata: dict = {}
        self.edgar_ciks: dict[str, str] = {}

    @classmethod
    def from_blob(cls, blob: bytes, meta: dict | None = None) -> 'Panel':
        reader = csv.DictReader(io.StringIO(decode_csv_bytes(blob)))
        _is_v2, _has_sub, value_fields = _detect_csv_layout(reader.fieldnames)
        rows: dict[str, dict[int, tuple[str, str, YearRow]]] = {}
        labels = {}
        for n, row in enumerate(reader, 2):
            if None in row or None in row.values():
                raise ValueError(f'第 {n} 行列数有误')
            code = normalize_stock_code(row['code'])[1]
            year = int(row['year'].strip())
            if year in rows.get(code, {}):
                raise ValueError('重复公司年度，请先核对版本')
            if label := (row.get('sub_industry') or '').strip():
                labels[code, year] = label
            vals: YearRow = {}
            for f in value_fields:
                s = (row[f] or '').strip()
                if not s:
                    vals[f] = None
                    continue
                try:
                    d = Decimal(s)
                except InvalidOperation:
                    raise ValueError(f'第 {n} 行 {f} 列的值不是数字') from None
                if not d.is_finite():
                    raise ValueError(f'第 {n} 行 {f} 列存在非有限值')
                vals[f] = Fraction(s)
            rows.setdefault(code, {})[year] = (row['name'].strip(), row['industry'].strip(), vals)
        if not rows:
            raise ValueError('空样本')
        periods = {str(c): {int(y): dict(v) for y, v in ys.items()}
                   for c, ys in ((meta or {}).get('periods') or {}).items()}
        panel = cls(hashlib.sha256(blob).hexdigest(), rows, value_fields, periods)
        panel.sub_industries = labels
        panel.metadata = dict(meta or {})
        if meta and meta.get('kind') == 'edgar':
            panel.edgar_ciks = {str(m['code']).split('.')[0]: str(m['cik']) for m in meta.get('members') or []
                                if isinstance(m, dict) and m.get('code') and m.get('cik')}
        return panel

    # ---- 基本信息 ----
    @property
    def codes(self) -> list[str]:
        return sorted(self._rows)

    @property
    def years(self) -> list[int]:
        return sorted({y for ym in self._rows.values() for y in ym})

    def period(self, code: str, year: int) -> dict | None:
        return self.periods.get(code, {}).get(year)

    def has_company(self, code: str) -> bool:
        return code in self._rows

    def has_year(self, code: str, year: int) -> bool:
        return year in self._rows.get(code, {})

    def name(self, code: str, year: int | None = None) -> str:
        ym = self._rows[code]
        if year is not None and year in ym:
            return ym[year][0]
        return ym[max(ym)][0]

    def industry(self, code: str, year: int) -> str | None:
        rec = self._rows.get(code, {}).get(year)
        return rec[1] if rec else None

    def industries(self, year: int | None = None) -> list[str]:
        out = {
            rec[1]
            for ym in self._rows.values()
            for y, rec in ym.items()
            if year is None or y == year
        }
        return sorted(out)

    def members(self, year: int, industry: str) -> list[str]:
        """基准年行业归属等于 industry 的公司（与任务层一致：按基准年归属）。"""
        return [c for c in self.codes if self.industry(c, year) == industry]

    def field_has_data(self, field: str) -> bool:
        """该字段在样本中是否至少有一个非空值（有列不等于有数）。"""
        cache = self.__dict__.setdefault('_field_data', {})
        if field not in cache:
            cache[field] = any(rec[2].get(field) is not None for ym in self._rows.values() for rec in ym.values())
        return cache[field]

    def year_map(self, code: str) -> dict[int, YearRow]:
        return {y: dict(rec[2]) for y, rec in self._rows.get(code, {}).items()}

    def raw(self, code: str, field: str, year: int) -> Fraction | None:
        rec = self._rows.get(code, {}).get(year)
        return rec[2].get(field) if rec else None

    def metric(self, code: str, metric_id: str, year: int) -> tuple[Fraction | None, str | None]:
        if year not in self._rows.get(code, {}):
            return None, f'{year} 年无该公司数据'
        val, err = evaluate_metric(canonical_metric_id(metric_id), self.year_map(code), year)
        if err is not None or val is None:
            return None, err or '缺少必要字段'
        return val, None
