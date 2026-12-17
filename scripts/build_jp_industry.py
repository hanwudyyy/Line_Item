"""B7-4：日本按东证 33 业种（EDINET 提出者業種）建年报样本，2016–2025 财年。

先运行 scripts/scan_edinet.py 缓存书类一览。名单来自 EDINET 提交者代码表（data/raw/b7_jp）。
"""
from __future__ import annotations

import argparse
import csv
import io
import json
from datetime import date, timedelta
from pathlib import Path

from finance_lab.sources.jp.build import build_jp_sample, annual_docs
from finance_lab.sources.jp.client import EdinetClient

RAW = Path('data/raw/b7_jp')
YEARS = tuple(range(2016, 2026))
INDUSTRIES = {
    'jp_tse33_transport': {'industry_ja': '輸送用機器', 'label': '运输设备（含整车与零部件）'},
    'jp_tse33_foods': {'industry_ja': '食料品', 'label': '食品（含饮料）'},
}


def code_list():
    p = RAW / 'codelist/EdinetcodeDlInfo.csv'
    text = p.read_bytes().decode('cp932')
    lines = list(csv.reader(io.StringIO(text)))
    as_of = lines[0][1].replace('現在', '').replace('年', '-').replace('月', '-').replace('日', '')
    y, m, d = as_of.split('-')
    return lines[2:], f'{y}-{int(m):02d}-{int(d):02d}'


def build(key, spec, offline):
    rows, as_of = code_list()
    pool = [r for r in rows if r[2] == '上場' and r[1] == '内国法人・組合' and r[10] == spec['industry_ja']]
    cands, excluded = [], []
    for r in pool:
        base = {'code': r[11], 'name': r[6]}
        if r[3] != '有':
            excluded.append({**base, 'reason': 'no_consolidated'})
            continue
        if not r[11]:
            excluded.append({**base, 'reason': 'no_sec_code'})
            continue
        cands.append({'edinet_code': r[0], 'sec_code': r[11], 'name': r[6], 'name_en': r[7], 'fy_end': r[5],
                      'industry': r[10]})
    client = EdinetClient(offline=offline)
    days, d = [], date(2016, 12, 20)
    last = date.today() - timedelta(days=8)
    while d <= last:
        if (client.cache_dir / 'documents' / f'{d.isoformat()}.json').is_file():
            days.append(d.isoformat())
        d += timedelta(days=1)
    docs = annual_docs(client, days, {c['edinet_code'] for c in cands})
    rules = [
        f'EDINET 提交者代码表（{as_of}）中上市的内国法人，提出者業種为「{spec["industry_ja"]}」（{len(pool)} 家）',
        '有合并财务报表',
        f'{YEARS[0]}–{YEARS[-1]} 财年至少 5 年有带 CSV 的有価証券報告書（EDINET 只保留约 10 年）',
        '不按规模筛选；业种为东证 33 业种，没有更细的整车或饮料分类',
    ]
    return build_jp_sample(key, {**spec, 'as_of': as_of}, cands, excluded, docs, years=YEARS, client=client,
                           listed_count=len(pool), selection_rules=rules), len(days)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--key', nargs='+', default=list(INDUSTRIES), choices=list(INDUSTRIES))
    ap.add_argument('--offline', action='store_true')
    a = ap.parse_args()
    for k in a.key:
        r, n = build(k, INDUSTRIES[k], a.offline)
        print(json.dumps({**r, 'document_days': n}, ensure_ascii=False), flush=True)
