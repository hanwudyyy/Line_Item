"""B7-3：韩国按 KRX 业种（KSIC）建年报样本，2016–2025。

名单来自 KRX KIND 上市公司名单（一次下载，缓存在 data/raw/b7_kr），公司代码对照来自 OpenDART corpCode.xml，
入选公司再用 OpenDART company.json 的 induty_code 复核行业。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import urllib.request
from pathlib import Path

from finance_lab.sources.kr.build import build_kr_sample
from finance_lab.sources.kr.client import DartClient

RAW = Path('data/raw/b7_kr')
KIND_URL = 'https://kind.krx.co.kr/corpgeneral/corpList.do?method=download&searchType=13'
LISTED_BY = '2020-12-31'
YEARS = tuple(range(2016, 2026))
INDUSTRIES = {
    'kr_ksic_vehicles': {'industry_ko': '자동차용 엔진 및 자동차 제조업', 'ksic': '301', 'ksic_label': '301',
                         'label': '汽车整车'},
    'kr_ksic_semis': {'industry_ko': '반도체 제조업', 'ksic': '261', 'ksic_label': '261', 'label': '半导体'},
}


def kind_list(offline=False):
    p = RAW / 'kind_corplist.html'
    if not p.is_file():
        if offline:
            raise SystemExit('离线模式下没有 KRX 名单缓存')
        RAW.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(KIND_URL, timeout=60) as r:
            p.write_bytes(r.read())
    t = p.read_bytes().decode('euc-kr', errors='replace')
    out = []
    for tr in re.findall(r'<tr>(.*?)</tr>', t, re.S)[1:]:
        tds = [re.sub(r'\s+', ' ', html.unescape(re.sub('<[^>]+>', '', x))).strip()
               for x in re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
        if len(tds) >= 7:
            out.append({'name': tds[0], 'market': tds[1], 'stock_code': tds[2], 'industry': tds[3],
                        'products': tds[4], 'list_date': tds[5], 'fy_end': tds[6]})
    return out, p.stat().st_mtime


def build(key, spec, offline):
    import datetime
    client = DartClient(offline=offline)
    listing, mtime = kind_list(offline)
    as_of = datetime.date.fromtimestamp(mtime).isoformat()
    corp = {r['stock_code']: r for r in client.corp_codes()}
    pool = [r for r in listing if r['industry'] == spec['industry_ko']]
    cands, excluded = [], []
    for r in pool:
        base = {'code': r['stock_code'], 'name': r['name']}
        if r['market'] not in ('유가', '코스닥'):
            excluded.append({**base, 'reason': 'konex'})
            continue
        if r['list_date'] > LISTED_BY:
            excluded.append({**base, 'reason': 'listed_too_late', 'list_date': r['list_date']})
            continue
        if r['fy_end'] != '12월':
            excluded.append({**base, 'reason': 'non_december_fy', 'fy_end': r['fy_end']})
            continue
        c = corp.get(r['stock_code'])
        if not c:
            excluded.append({**base, 'reason': 'no_corp_code'})
            continue
        info = client.company(c['corp_code'])
        ksic = str(info.get('induty_code') or '')
        if not ksic.startswith(spec['ksic']):
            excluded.append({**base, 'reason': 'ksic_mismatch', 'ksic': ksic})
            continue
        cands.append({**r, 'corp_code': c['corp_code'], 'name_en': c.get('corp_eng_name'), 'ksic': ksic,
                      'market': {'유가': 'KOSPI', '코스닥': 'KOSDAQ'}[r['market']]})
    rules = [
        f'KRX 上市公司名单（{as_of} 下载）中业种为「{spec["industry_ko"]}」的公司（{len(pool)} 家）',
        'KOSPI 与 KOSDAQ 上市，剔除 KONEX',
        f'{LISTED_BY} 以前上市（截至 2025 年末满 5 年），12 月结算',
        f'OpenDART 公司信息的 KSIC 产业代码以 {spec["ksic"]} 开头',
        f'{YEARS[0]}–{YEARS[-1]} 至少 5 年有合并报表事业报告，缺的年份不补',
    ]
    spec = {**spec, 'as_of': as_of}
    return build_kr_sample(key, spec, cands, excluded, years=YEARS, client=client, listed_count=len(pool),
                           selection_rules=rules)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--key', nargs='+', default=list(INDUSTRIES), choices=list(INDUSTRIES))
    ap.add_argument('--offline', action='store_true')
    a = ap.parse_args()
    for k in a.key:
        print(json.dumps(build(k, INDUSTRIES[k], a.offline), ensure_ascii=False), flush=True)
