"""Structured indicator dictionary and availability checks for A1."""
from __future__ import annotations

import json
from copy import deepcopy

DICT_VERSION = '0.2.0'

INDICATOR_DICTIONARY: dict[str, dict] = {
    'ar': {
        'metric_id': 'ar',
        'version': DICT_VERSION,
        'zh_name': '应收账款',
        'aliases': ['应收账款', '应收', '应收款项', '期末应收账款', 'ACCOUNTS_RECE'],
        'kind': 'raw',
        'formula': '年末应收账款账面金额',
        'depends_on': ['ar'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'filter',
        'scope_rule': '合并报表年末余额，单位统一换算为元',
        'anomaly_rule': '作同比基期时要求严格大于 0；空值或非有限值隔离',
        'available_in_v1': True,
        'alternatives': [],
        'test_cases': ['demo:001:2023=130万元', 'annual:600519:2023=60373410.41元'],
    },
    'revenue': {
        'metric_id': 'revenue',
        'version': DICT_VERSION,
        'zh_name': '营业收入',
        'aliases': ['营业收入', '营收', '收入', '销售额', '销售收入', 'OPERATE_INCOME'],
        'kind': 'raw',
        'formula': '全年营业收入',
        'depends_on': ['revenue'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'filter',
        'scope_rule': '合并报表营业收入，不与营业总收入混用',
        'anomaly_rule': '作同比或净利率分母时要求严格大于 0',
        'available_in_v1': True,
        'alternatives': [],
        'test_cases': ['demo:001:2023=1100万元', 'annual:600519:2023=147693604994.14元'],
    },
    'assets': {
        'metric_id': 'assets',
        'version': DICT_VERSION,
        'zh_name': '总资产',
        'aliases': ['总资产', '资产', '年末总资产', '资产总额', 'TOTAL_ASSETS'],
        'kind': 'raw',
        'formula': '年末资产总计',
        'depends_on': ['assets'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'filter',
        'scope_rule': '合并资产负债表年末总资产',
        'anomaly_rule': '计算 ROA 时要求相邻两年总资产均严格大于 0',
        'available_in_v1': True,
        'alternatives': [],
        'test_cases': ['demo:001:2023=1000万元', 'annual:600519:2023=272699660092.25元'],
    },
    'profit': {
        'metric_id': 'profit',
        'version': DICT_VERSION,
        'zh_name': '合并净利润',
        'aliases': ['合并净利润', '净利润', '利润', '净利', 'NETPROFIT'],
        'kind': 'raw',
        'formula': '合并利润表净利润',
        'depends_on': ['profit'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'filter',
        'scope_rule': '合并净利润，不与归属于母公司股东的净利润混用',
        'anomaly_rule': '允许为零或负值，空值或非有限值排除',
        'available_in_v1': True,
        'alternatives': [],
        'test_cases': ['demo:001:2023=80万元', 'annual:600519:2023=77521476277.80元'],
    },
    'ar_and_notes': {
        'metric_id': 'ar_and_notes',
        'version': DICT_VERSION,
        'zh_name': '应收票据及应收账款合计',
        'aliases': ['应收票据及应收账款合计', '应收票据和应收账款合计', '应收票据与应收账款合计', '应收票据及应收账款'],
        'kind': 'raw',
        'formula': 'ar + notes_receivable',
        'depends_on': ['ar', 'notes_receivable'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'filter',
        'scope_rule': '合并资产负债表应收票据与应收账款之和',
        'anomaly_rule': '当前标准面板未包含应收票据字段，缺列时需改用 ar 或补充导入',
        'available_in_v1': False,
        'alternatives': ['ar'],
        'test_cases': [],
    },
    'operating_cash_flow': {
        'metric_id': 'operating_cash_flow',
        'version': DICT_VERSION,
        'zh_name': '经营活动现金流净额',
        'aliases': ['经营活动现金流净额', '经营现金流', '现金流', '经营性现金流', '自由现金流'],
        'kind': 'raw',
        'formula': '合并现金流量表经营活动产生的现金流量净额',
        'depends_on': ['operating_cash_flow'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'outcome',
        'scope_rule': '需单独核对 stock_xjll_em 后再开放',
        'anomaly_rule': '当前标准面板未包含现金流量表字段',
        'available_in_v1': False,
        'alternatives': ['roa', 'net_margin'],
        'test_cases': [],
    },
    'total_liabilities': {
        'metric_id': 'total_liabilities',
        'version': DICT_VERSION,
        'zh_name': '总负债',
        'aliases': ['总负债', '负债合计', '负债总额'],
        'kind': 'raw',
        'formula': '合并资产负债表负债合计',
        'depends_on': ['total_liabilities'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'filter',
        'scope_rule': '合并资产负债表负债合计',
        'anomaly_rule': '当前标准面板未包含负债合计字段',
        'available_in_v1': False,
        'alternatives': [],
        'test_cases': [],
    },
    'parent_profit': {
        'metric_id': 'parent_profit',
        'version': DICT_VERSION,
        'zh_name': '归母净利润',
        'aliases': ['归母净利润', '归属于母公司股东的净利润', 'PARENT_NETPROFIT'],
        'kind': 'raw',
        'formula': '合并利润表归属于母公司所有者的净利润',
        'depends_on': ['parent_profit'],
        'unit': '元',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'outcome',
        'scope_rule': '需与合并净利润严格区分',
        'anomaly_rule': '当前标准面板仅提供合并净利润 profit',
        'available_in_v1': False,
        'alternatives': ['profit'],
        'test_cases': [],
    },
    'ar_growth_pct': {
        'metric_id': 'ar_growth_pct',
        'version': DICT_VERSION,
        'zh_name': '应收账款同比增速',
        'aliases': ['应收增速', '应收同比', '应收账款增速', '应收账款同比增速'],
        'kind': 'derived',
        'formula': '100 * (ar[t] - ar[t-1]) / ar[t-1]',
        'depends_on': ['ar'],
        'unit': '%',
        'window_offsets': [-1, 0],
        'window_years': 2,
        'role': 'both',
        'scope_rule': '仅使用基准年及前一年数据',
        'anomaly_rule': '基期 ar[t-1] <= 0 或缺失时排除',
        'available_in_v1': True,
        'alternatives': [],
        'test_cases': ['demo:001:2023=30%'],
    },
    'revenue_growth_pct': {
        'metric_id': 'revenue_growth_pct',
        'version': DICT_VERSION,
        'zh_name': '营业收入同比增速',
        'aliases': ['营收增速', '收入增速', '营业收入增速', '营收同比', '营业收入同比增速'],
        'kind': 'derived',
        'formula': '100 * (revenue[t] - revenue[t-1]) / revenue[t-1]',
        'depends_on': ['revenue'],
        'unit': '%',
        'window_offsets': [-1, 0],
        'window_years': 2,
        'role': 'both',
        'scope_rule': '仅使用基准年及前一年数据',
        'anomaly_rule': '基期 revenue[t-1] <= 0 或缺失时排除',
        'available_in_v1': True,
        'alternatives': [],
        'test_cases': ['demo:001:2023=10%'],
    },
    'ar_minus_revenue_growth_pp': {
        'metric_id': 'ar_minus_revenue_growth_pp',
        'version': DICT_VERSION,
        'zh_name': '应收增速减营收增速（百分点）',
        'aliases': [
            '应收比营收涨得快',
            '应收比收入增速快',
            '应收账款比营收涨得快',
            '应收账款增速高于营收增速',
            '应收增速差',
            '增速差',
        ],
        'kind': 'derived',
        'formula': '100 * (ar[t] / ar[t-1] - revenue[t] / revenue[t-1])',
        'depends_on': ['ar', 'revenue'],
        'unit': 'percentage_point',
        'window_offsets': [-1, 0],
        'window_years': 2,
        'role': 'grouping',
        'scope_rule': '仅使用基准年及前一年数据；严格用百分点比较',
        'anomaly_rule': '基期 ar[t-1] <= 0 或 revenue[t-1] <= 0 或任一值缺失时排除',
        'available_in_v1': True,
        'alternatives': [],
        'test_cases': ['demo:001:2023=20pp', 'demo:004:2023=0pp'],
    },
    'roa': {
        'metric_id': 'roa',
        'version': DICT_VERSION,
        'zh_name': '总资产收益率（ROA）',
        'aliases': [
            'ROA',
            '总资产收益率',
            '盈利能力',
            '平均每百元资产赚取的净利润',
            '每百元资产赚多少',
            '资产收益率',
        ],
        'kind': 'derived',
        'formula': '200 * profit[t] / (assets[t-1] + assets[t])',
        'depends_on': ['profit', 'assets'],
        'unit': '%',
        'window_offsets': [-1, 0],
        'window_years': 2,
        'role': 'both',
        'scope_rule': '当年合并净利润除以年初与年末总资产均值',
        'anomaly_rule': 'assets[t-1] <= 0 或 assets[t] <= 0 或任一值缺失时排除',
        'available_in_v1': True,
        'alternatives': ['net_margin'],
        'test_cases': ['demo:001:2023=8%', 'demo:001:2024=6%'],
    },
    'net_margin': {
        'metric_id': 'net_margin',
        'version': DICT_VERSION,
        'zh_name': '销售净利率',
        'aliases': [
            '销售净利率',
            '净利率',
            '每百元销售额赚多少',
            '每百元销售收入能赚多少',
            '每百元收入赚多少',
        ],
        'kind': 'derived',
        'formula': '100 * profit[t] / revenue[t]',
        'depends_on': ['profit', 'revenue'],
        'unit': '%',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'both',
        'scope_rule': '当年合并净利润除以当年营业收入',
        'anomaly_rule': 'revenue[t] <= 0 或缺失时排除',
        'available_in_v1': True,
        'alternatives': ['roa'],
        'test_cases': ['demo:001:2023=7.27%'],
    },
    'revenue_3y_consecutive_growth': {
        'metric_id': 'revenue_3y_consecutive_growth',
        'version': DICT_VERSION,
        'zh_name': '营收连续三年增长',
        'aliases': ['连续三年增长', '营收连续三年增长', '收入连续三年增长'],
        'kind': 'derived',
        'formula': 'revenue[t] > revenue[t-1] and revenue[t-1] > revenue[t-2] and revenue[t-2] > revenue[t-3]',
        'depends_on': ['revenue'],
        'unit': 'bool',
        'window_offsets': [-3, -2, -1, 0],
        'window_years': 4,
        'role': 'filter',
        'scope_rule': '连续三个同比均严格大于零，需四年连续营业收入原值',
        'anomaly_rule': '任一年缺失或基期非正时无法判定',
        'available_in_v1': True,
        'alternatives': ['revenue_growth_pct'],
        'test_cases': [],
    },
    'debt_to_assets': {
        'metric_id': 'debt_to_assets',
        'version': DICT_VERSION,
        'zh_name': '资产负债率',
        'aliases': ['资产负债率', '负债率', '杠杆率'],
        'kind': 'derived',
        'formula': '100 * total_liabilities[t] / assets[t]',
        'depends_on': ['total_liabilities', 'assets'],
        'unit': '%',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'both',
        'scope_rule': '需合并负债合计与总资产字段',
        'anomaly_rule': '当前标准面板缺少 total_liabilities 字段',
        'available_in_v1': False,
        'alternatives': [],
        'test_cases': [],
    },
    'ocf_to_profit': {
        'metric_id': 'ocf_to_profit',
        'version': DICT_VERSION,
        'zh_name': '净现比',
        'aliases': ['净现比', '现金流利润比', '经营现金流与净利润比'],
        'kind': 'derived',
        'formula': 'operating_cash_flow[t] / profit[t]',
        'depends_on': ['operating_cash_flow', 'profit'],
        'unit': 'ratio',
        'window_offsets': [0],
        'window_years': 1,
        'role': 'both',
        'scope_rule': '需经营活动现金流净额与合并净利润',
        'anomaly_rule': '当前标准面板缺少 operating_cash_flow 字段',
        'available_in_v1': False,
        'alternatives': ['roa', 'net_margin'],
        'test_cases': [],
    },
}


def get_metric(metric_id: str) -> dict:
    """Return a deep copy of a registered metric definition."""
    if metric_id not in INDICATOR_DICTIONARY:
        raise KeyError(f'未知指标: {metric_id}')
    return deepcopy(INDICATOR_DICTIONARY[metric_id])


def list_metrics(available_only: bool = False) -> list[dict]:
    """List metric definitions sorted by metric_id."""
    items = [
        deepcopy(item)
        for item in INDICATOR_DICTIONARY.values()
        if not available_only or item['available_in_v1']
    ]
    return sorted(items, key=lambda item: item['metric_id'])


def resolve_alias(text: str) -> str | None:
    """Resolve a user phrase or column alias to a canonical metric_id."""
    cleaned = text.strip().lower()
    if not cleaned:
        return None
    if cleaned in INDICATOR_DICTIONARY:
        return cleaned
    best_match: tuple[int, str] | None = None
    for metric_id, entry in INDICATOR_DICTIONARY.items():
        candidates = [entry['zh_name'], *entry['aliases']]
        for alias in candidates:
            alias_low = alias.lower()
            if alias_low == cleaned:
                return metric_id
            if alias_low in cleaned:
                score = len(alias_low)
                if best_match is None or score > best_match[0]:
                    best_match = (score, metric_id)
    return best_match[1] if best_match else None


def check_metric_availability(
    metric_id: str,
    available_fields: set[str],
    available_years: set[int],
    base_year: int,
    horizon: int = 0,
) -> dict:
    """Check whether required fields and years are present for a metric."""
    if metric_id not in INDICATOR_DICTIONARY:
        return {
            'ok': False,
            'metric_id': metric_id,
            'reason': f'未知指标 {metric_id}',
            'missing_fields': [],
            'required_years': [],
            'missing_years': [],
            'alternatives': [],
        }

    entry = INDICATOR_DICTIONARY[metric_id]
    missing_fields = [f for f in entry['depends_on'] if f not in available_fields]

    offsets = entry['window_offsets']
    # Horizon shifts/expands evaluation into year + horizon; e.g. ROA at horizon=1 needs {t-1, t, t+1}.
    required_years_set: set[int] = set()
    for offset in offsets:
        required_years_set.add(base_year + offset)
        if horizon:
            required_years_set.add(base_year + horizon + offset)
    required_years = sorted(required_years_set)
    missing_years = [yr for yr in required_years if yr not in available_years]

    alternatives = [
        alt
        for alt in entry.get('alternatives', [])
        if alt in INDICATOR_DICTIONARY
        and all(dep in available_fields for dep in INDICATOR_DICTIONARY[alt]['depends_on'])
    ]

    ok = (not missing_fields) and (not missing_years)
    reasons = []
    if missing_fields:
        reasons.append('缺少字段: ' + ', '.join(missing_fields))
    if missing_years:
        reasons.append('缺少年份: ' + ', '.join(str(y) for y in missing_years))

    return {
        'ok': ok,
        'metric_id': metric_id,
        'zh_name': entry['zh_name'],
        'reason': '；'.join(reasons),
        'missing_fields': missing_fields,
        'required_years': required_years,
        'missing_years': missing_years,
        'alternatives': alternatives,
    }


def export_for_db() -> list[dict]:
    """Export indicator dictionary rows formatted for DuckDB persistence."""
    rows = []
    for entry in list_metrics():
        rows.append(
            {
                'metric_id': entry['metric_id'],
                'version': entry['version'],
                'zh_name': entry['zh_name'],
                'aliases_json': json.dumps(entry['aliases'], ensure_ascii=False),
                'formula': entry['formula'],
                'depends_on_json': json.dumps(entry['depends_on'], ensure_ascii=False),
                'unit': entry['unit'],
                'window_years': entry['window_years'],
                'scope_rule': entry['scope_rule'],
                'anomaly_rule': entry['anomaly_rule'],
                'test_cases_json': json.dumps(entry['test_cases'], ensure_ascii=False),
            }
        )
    return rows
