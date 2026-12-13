"""Validate a prepared, trusted UTF-8 CSV with an accompanying local metadata file."""
from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from .core import EXPECTED_HEADER, FIELDS, decode_csv_bytes, run, verify
from .schema import (
    STANDARD_FIELDS,
    UNIT_MULTIPLIERS,
    normalize_stock_code,
    parse_decimal_amount,
    to_yuan,
    validate_mapping,
)


def validate_metadata(metadata):
    if not isinstance(metadata, dict):
        raise ValueError('元数据应为 JSON 对象')
    for field in ('source','unit','scope','industry_version','columns','as_of','kind'):
        if not metadata.get(field):
            raise ValueError('缺少元数据 '+field)
    if metadata['scope']!='合并' or metadata['unit'] not in ['元','万元']:
        raise ValueError('检查单位与合并口径')
    if metadata['kind']=='eastmoney':
        validate_mapping(metadata['columns'])
    elif metadata['kind']=='manual':
        required={'ar':'应收账款','revenue':'营业收入','assets':'总资产','profit':'净利润'}
        if metadata['columns']!=required:
            raise ValueError('检查手工字段映射')
    else:
        raise ValueError('未知来源类型')
    return metadata


def parse_and_validate_csv(blob: bytes, metadata: dict) -> dict:
    """Parse and validate a CSV + metadata pair into normalized yuan rows and coverage stats."""
    validated_meta = validate_metadata(metadata)
    unit = validated_meta['unit']
    multiplier = UNIT_MULTIPLIERS[unit]

    text = decode_csv_bytes(blob)

    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != FIELDS:
        raise ValueError(f'列名或顺序不符合模板，正确列名应为：{EXPECTED_HEADER}')

    rows = []
    seen_keys: set[tuple[str, int]] = set()
    missing_by_field = {field: 0 for field in STANDARD_FIELDS}
    zero_by_field = {field: 0 for field in STANDARD_FIELDS}
    negative_by_field = {field: 0 for field in STANDARD_FIELDS}
    years_set: set[int] = set()
    companies_set: set[str] = set()
    industries_by_year: dict[int, set[str]] = defaultdict(set)

    for row_num, raw_row in enumerate(reader, 2):
        if None in raw_row or None in raw_row.values() or not all(raw_row[k].strip() for k in FIELDS[:4]):
            raise ValueError(f'第 {row_num} 行标识或列数有误')
        market, code, company_id = normalize_stock_code(raw_row['code'])
        name = raw_row['name'].strip()
        industry = raw_row['industry'].strip()
        try:
            year = int(raw_row['year'].strip())
        except ValueError as exc:
            raise ValueError(f'第 {row_num} 行年份非整数: {raw_row["year"]!r}') from exc

        key = (code, year)
        if key in seen_keys:
            raise ValueError('重复公司年度，请先核对版本')
        seen_keys.add(key)

        years_set.add(year)
        companies_set.add(company_id)
        industries_by_year[year].add(industry)

        raw_amounts: dict[str, str | None] = {}
        yuan_amounts: dict[str, Decimal | None] = {}
        for field in STANDARD_FIELDS:
            raw_text = raw_row[field].strip()
            parsed = parse_decimal_amount(raw_text, field, row_num)
            if parsed is None:
                missing_by_field[field] += 1
            else:
                if parsed == 0:
                    zero_by_field[field] += 1
                elif parsed < 0:
                    negative_by_field[field] += 1
            raw_amounts[field] = raw_text or None
            yuan_amounts[field] = to_yuan(parsed, unit)

        rows.append(
            {
                'market': market,
                'code': code,
                'company_id': company_id,
                'name': name,
                'industry': industry,
                'year': year,
                'raw_amounts': raw_amounts,
                'yuan_amounts': yuan_amounts,
            }
        )

    if not rows:
        raise ValueError('空样本')

    by_code_industries: dict[str, dict] = {}
    for row in rows:
        ent = by_code_industries.setdefault(row['code'], {'code': row['code'], 'name': row['name'], 'by_year': {}})
        ent['by_year'][row['year']] = row['industry']
    industry_inconsistencies = [
        ent for _, ent in sorted(by_code_industries.items()) if len(set(ent['by_year'].values())) > 1
    ]

    stats = {
        'raw_rows': len(rows),
        'unique_companies': len(companies_set),
        'years': sorted(years_set),
        'industries_by_year': {str(y): sorted(inds) for y, inds in sorted(industries_by_year.items())},
        'industry_inconsistencies': industry_inconsistencies,
        'missing_by_field': missing_by_field,
        'zero_by_field': zero_by_field,
        'negative_by_field': negative_by_field,
        'unit': unit,
        'unit_multiplier': str(multiplier),
    }
    return {'metadata': validated_meta, 'rows': rows, 'stats': stats}


def load_pair(csv_path, meta_path):
    metadata = json.loads(Path(meta_path).read_text(encoding='utf-8'))
    return Path(csv_path).read_bytes(), validate_metadata(metadata)


def compare(path,metadata,year,industry):
    blob,source = load_pair(path,metadata)
    results=[run(blob,year,industry),run(blob,year,industry,'ge',10)]
    for saved in results:
        verify(blob,saved)
    return dict(source=source,runs=results)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('csv')
    parser.add_argument('metadata')
    parser.add_argument('year',type=int)
    parser.add_argument('industry')
    parser.add_argument('--db', type=Path, help='可选：同时将快照写入 DuckDB 数据库')
    a=parser.parse_args()
    try:
        output = compare(a.csv,a.metadata,a.year,a.industry)
        if a.db is not None:
            from .storage import import_snapshot, init_db, sync_indicator_dictionary
            blob, meta = load_pair(a.csv, a.metadata)
            init_db(a.db)
            sync_indicator_dictionary(a.db)
            output['snapshot'] = import_snapshot(a.db, blob, meta)
        print(json.dumps(output,ensure_ascii=False,indent=2))
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, f'导入失败：{exc}\n')
