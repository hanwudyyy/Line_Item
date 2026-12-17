"""B7-2：A 股按证监会（中国上市公司协会）行业分类建样，年报 2016–2025。

选样沿用 C15 官方样本的做法：
1. 候选池：东方财富 2025 年报业绩表中所处行业属于目标细分行业的股票（例如汽车整车 = 乘用车 + 商用车）；
2. 行业确认：巨潮资讯行业变更记录中，截至 2025-12-31 最新的「中国上市公司协会上市公司行业分类标准」（008001）
   行业编码等于目标大类（例如 C36）；
3. 剔除北交所、ST / *ST、2020-12-31 以后上市（截至 2025 年末不满 5 年）的公司；
4. 2016–2025 至少 5 年有年报，缺的年份不补（非平衡面板）。

原始返回缓存在 data/raw/b7_cn（不入库），年报三大表缓存在 data/cache/cn。
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from finance_lab.sources.cn.build import CN_ROOT, build_cn_sample
from finance_lab.sources.cn.client import AkClient

RAW = Path('data/raw/b7_cn')
AS_OF = '2025-12-31'
LISTED_BY = '2020-12-31'
YEARS = tuple(range(2016, 2026))
MIN_YEARS = 5
STANDARD = '中国上市公司协会上市公司行业分类标准 (008001)'

INDUSTRIES = {
    'cn_csrc_c36_vehicles': {'csrc': 'C36', 'csrc_name': '汽车制造业', 'em': ('乘用车', '商用车'), 'label': '汽车整车'},
    'cn_csrc_c39_semis': {'csrc': 'C39', 'csrc_name': '计算机、通信和其他电子设备制造业', 'em': ('半导体',), 'label': '半导体'},
    'cn_csrc_c15_beverages': {'csrc': 'C15', 'csrc_name': '酒、饮料和精制茶制造业', 'em': ('白酒Ⅱ', '非白酒', '饮料乳品'),
                              'label': '酒、饮料和精制茶'},
}


def cached(name, fetch, pause=0.4):
    p = RAW / f'{name}.json'
    if p.is_file():
        return json.loads(p.read_text(encoding='utf-8'))
    import akshare as ak  # noqa: F401  联网时才需要
    df = fetch()
    rows = json.loads(df.to_json(orient='records', force_ascii=False, date_format='iso'))
    RAW.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    time.sleep(pause)
    return rows


def universe():
    import akshare as ak
    yj = cached('yjbb_20251231', lambda: ak.stock_yjbb_em(date='20251231'))
    listed = {}
    for board in ('主板A股', '科创板'):
        for r in cached(f'sh_name_code_{board}', lambda b=board: ak.stock_info_sh_name_code(symbol=b)):
            listed[str(r['证券代码'])] = str(r.get('上市日期') or '')[:10]
    for r in cached('sz_name_code', lambda: ak.stock_info_sz_name_code(symbol='A股列表')):
        listed[str(r['A股代码']).zfill(6)] = str(r.get('A股上市日期') or '')[:10]
    return yj, listed


def csrc_as_of(code):
    import akshare as ak
    rows = cached(f'cninfo_ind_{code}',
                  lambda: ak.stock_industry_change_cninfo(symbol=code, start_date='20100101', end_date='20261231'))
    rows = [r for r in rows if str(r.get('分类标准编码')) == '008001' and _day(r.get('变更日期')) <= AS_OF]
    rows.sort(key=lambda r: _day(r.get('变更日期')))
    return rows[-1] if rows else None


def _day(v):
    if isinstance(v, (int, float)):  # pandas 以毫秒时间戳写出日期
        return time.strftime('%Y-%m-%d', time.gmtime(v / 1000))
    return str(v or '')[:10]


def select(key, spec, yj, listed):
    pool = sorted({str(r['股票代码']): r for r in yj if r.get('所处行业') in spec['em']}.items())
    members, excluded = [], []
    for code, r in pool:
        name = str(r.get('股票简称') or '').replace(' ', '')
        base = {'code': code, 'name': name, 'em_industry': r.get('所处行业')}
        if code.startswith(('4', '8', '92')):
            excluded.append({**base, 'reason': 'beijing_exchange'})
            continue
        if code.startswith(('200', '900')):
            excluded.append({**base, 'reason': 'b_share'})
            continue
        row = csrc_as_of(code)
        if not row or row.get('行业编码') != spec['csrc']:
            excluded.append({**base, 'reason': 'not_in_csrc_industry',
                             'csrc_code': (row or {}).get('行业编码'), 'csrc_name': (row or {}).get('行业大类')})
            continue
        if 'ST' in name.upper():
            excluded.append({**base, 'reason': 'st'})
            continue
        day = listed.get(code)
        if not day or day > LISTED_BY:
            excluded.append({**base, 'reason': 'listed_too_late', 'list_date': day})
            continue
        members.append({**base, 'csrc_code': row['行业编码'], 'csrc_date': _day(row.get('变更日期')), 'list_date': day})
    return pool, members, excluded


def build(key, spec, offline):
    yj, listed = universe()
    pool, members, excluded = select(key, spec, yj, listed)
    codes = [m['code'] for m in members]
    rules = [
        f'候选池：东方财富 2025 年报业绩表所处行业为 {"、".join(spec["em"])} 的股票（{len(pool)} 只）',
        f'截至 {AS_OF}，{STANDARD} 最新记录为 {spec["csrc"]}（{spec["csrc_name"]}）',
        '只取沪深 A 股（含创业板、科创板），剔除北交所、B 股和 ST / *ST 公司',
        f'{LISTED_BY} 以前上市（截至 2025 年末满 5 年）',
        f'{YEARS[0]}–{YEARS[-1]} 至少 {MIN_YEARS} 年有年报，缺的年份不补；报表模板一致',
    ]
    result = build_cn_sample(spec['label'], codes, years=YEARS, client=AkClient(offline=offline), min_years=MIN_YEARS,
                             selection={'key': key, 'title': f'A股·{spec["label"]}（证监会 {spec["csrc"]}） {YEARS[0]}–{YEARS[-1]}',
                                        'industry_standard': STANDARD, 'industry_version': AS_OF,
                                        'csrc_code': spec['csrc'], 'selection_rules': rules,
                                        'selection_members': members})
    meta_p = CN_ROOT / key / 'panel.json'
    meta = json.loads(meta_p.read_text(encoding='utf-8'))
    later = meta['exclusions_summary']['excluded']
    allx = excluded + later
    reasons = {}
    for e in allx:
        reasons[e['reason']] = reasons.get(e['reason'], 0) + 1
    meta['exclusions_summary'] = {'listed_count': len(pool), 'member_count': len(meta['members']),
                                  'excluded_count': len(allx), 'by_reason': reasons, 'excluded': allx}
    meta_p.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding='utf-8')
    return {'sample': key, 'pool': len(pool), 'members': len(meta['members']), 'by_reason': reasons,
            'coverage': {y: v['reports'] for y, v in meta['coverage_by_year'].items()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--key', nargs='+', default=list(INDUSTRIES), choices=list(INDUSTRIES))
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    for key in args.key:
        print(json.dumps(build(key, INDUSTRIES[key], args.offline), ensure_ascii=False))
