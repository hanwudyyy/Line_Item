"""B6-0：来源登记。

每个来源说明原始发布方、传输渠道、适配器版本、支持的市场与报表、限额、授权和再分发范围。
``upstream`` 是原始发布链：同一上游的两个接口只算一致性检查，不算两份独立证据。

研究与复算只读本地冻结快照，这里的信息只用于取数、对账和导出时按授权过滤。
"""
from __future__ import annotations

from typing import Any

SOURCE_CONTRACT = 'source-v1'

SOURCES: dict[str, dict[str, Any]] = {
    'sec_companyfacts': {
        'name': 'SEC XBRL Company Facts',
        'publisher': 'SEC EDGAR（公司向 SEC 报送的 10-K/10-Q XBRL）',
        'upstream': 'sec_edgar_filing',
        'channel': 'data.sec.gov/api/xbrl/companyfacts',
        'adapter': 'finance_lab.sources.edgar.quarters@1',
        'markets': ['us'],
        'statements': ['income', 'balance', 'cashflow'],
        'reports': ['10-K', '10-Q'],
        'rate_limit': 'SEC 公平访问：每秒不超过 10 次，须带联系方式（取自本机 .env）',
        'license': '美国政府公开数据',
        'redistribution': 'allowed',
        'locator': '申报编号（accession）+ XBRL 标签',
        'history': '每份申报单独保留，可按申报日取历史版本',
        'status': 'active',
    },
    'sec_filing': {
        'name': 'SEC 申报原文',
        'publisher': 'SEC EDGAR',
        'upstream': 'sec_edgar_filing',
        'channel': 'www.sec.gov/Archives/edgar/data',
        'adapter': 'finance_lab.filing_evidence@1',
        'markets': ['us'],
        'statements': ['text'],
        'reports': ['10-K', '10-Q'],
        'rate_limit': '同上',
        'license': '美国政府公开数据',
        'redistribution': 'allowed',
        'locator': '申报编号 + 段落位置',
        'history': '原文不可变',
        'status': 'active',
    },
    'em_report': {
        'name': '东方财富数据中心·按报告期三大表',
        'publisher': '沪深北交易所上市公司定期报告（经东方财富整理）',
        'upstream': 'cn_periodic_report',
        'channel': 'AKShare stock_{profit,balance,cash_flow}_sheet_by_report_em',
        'adapter': 'finance_lab.sources.cn.quarters@1',
        'markets': ['cn'],
        'statements': ['income', 'balance', 'cashflow'],
        'reports': ['一季报', '中报', '三季报', '年报'],
        'rate_limit': '本地自限：每次请求间隔不少于 0.6 秒',
        'license': '公开定期报告数据，经第三方整理，仅供研究使用',
        'redistribution': 'restricted',  # 分享包只带标准化数值与定位，不附原始返回
        'locator': '证券代码 + 报告期 + 报表 + 列名（无公告编号）',
        'history': '只提供当前版本；UPDATE_DATE 晚于公告日时可能已按后续报告调整，历史原值无法从该接口取得',
        'status': 'active',
    },
    'em_quarterly': {
        'name': '东方财富数据中心·单季度利润表与现金流量表',
        'publisher': '沪深北交易所上市公司定期报告（经东方财富整理）',
        'upstream': 'cn_periodic_report',
        'channel': 'AKShare stock_{profit,cash_flow}_sheet_by_quarterly_em',
        'adapter': 'finance_lab.sources.cn.quarters@1',
        'markets': ['cn'],
        'statements': ['income', 'cashflow'],
        'reports': ['单季'],
        'rate_limit': '同上',
        'license': '同上',
        'redistribution': 'restricted',
        'locator': '证券代码 + 报告期 + 列名',
        'history': '只提供当前版本；单季值由东方财富整理，不是独立披露',
        'status': 'active',
    },
    'em_yearly': {
        'name': '东方财富数据中心·年报三大表',
        'publisher': '沪深北交易所上市公司年报（经东方财富整理）',
        'upstream': 'cn_periodic_report',
        'channel': 'AKShare stock_*_sheet_by_yearly_em',
        'adapter': 'finance_lab.sources.cn.build@1',
        'markets': ['cn'],
        'statements': ['income', 'balance', 'cashflow'],
        'reports': ['年报'],
        'rate_limit': '同上',
        'license': '同上',
        'redistribution': 'restricted',
        'locator': '证券代码 + 报告期 + 列名',
        'history': '只提供当前版本',
        'status': 'active',
    },
    'cninfo': {
        'name': '巨潮资讯公告原文',
        'publisher': '沪深北交易所上市公司公告',
        'upstream': 'cn_periodic_report',
        'channel': 'www.cninfo.com.cn',
        'adapter': None,
        'markets': ['cn'],
        'statements': ['text'],
        'reports': ['一季报', '中报', '三季报', '年报', '更正公告'],
        'rate_limit': '未评估',
        'license': '未评估',
        'redistribution': 'unknown',
        'locator': '公告编号',
        'history': '更正公告单独发布',
        'status': 'candidate',  # 尚未接入，见 B6-3
    },
}

SOURCES['cninfo_table'] = dict(SOURCES['cninfo'], name='巨潮资讯·本地年报分季度表',
    adapter='finance_lab.sources.cn.originals@1', status='offline', reports=['年报'],
    statements=['income', 'cashflow'], locator='公告 URL、页码及文件 SHA-256',
    history='仅按已保存原文的公告日可用', license='本地核验，未确认再分发授权')
SOURCES['tushare_pro'] = dict(SOURCES['em_report'], name='Tushare Pro', channel='tushare.pro',
    adapter=None, status='candidate', rate_limit='按账号权限', license='待确认账号与授权范围',
    redistribution='unknown', history='尚未核验', locator='证券代码、报告期、公告日')

REDISTRIBUTION_ZH = {'allowed': '可随包分享', 'restricted': '只分享数值与定位', 'unknown': '授权未评估'}


def source(sid: str) -> dict[str, Any]:
    if sid not in SOURCES:
        raise KeyError(f'未登记的来源：{sid}')
    return SOURCES[sid]


def independent(sids) -> int:
    """独立来源数按原始发布链计：同一上游的多个接口只算一个。"""
    return len({source(s)['upstream'] for s in sids})


def public_view(sid: str) -> dict[str, Any]:
    """导出和页面可展示的登记信息（不含任何凭证）。"""
    s = source(sid)
    return {'id': sid, **{k: s[k] for k in ('name', 'publisher', 'channel', 'license', 'redistribution', 'history', 'status')},
            'redistribution_zh': REDISTRIBUTION_ZH[s['redistribution']]}
