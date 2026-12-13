"""Guard against accidental use of parent-only profit and total operating income, plus field normalization."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

STANDARD_FIELDS = ('ar', 'revenue', 'assets', 'profit')
UNIT_MULTIPLIERS = {'元': Decimal('1'), '万元': Decimal('10000')}
ALLOWED_SCOPES = ('合并',)
_MARKETS = ('SH', 'SZ', 'BJ')


def validate_mapping(mapping):
    expected={'ar':'ACCOUNTS_RECE','assets':'TOTAL_ASSETS','profit':'NETPROFIT','revenue':'OPERATE_INCOME'}
    errors=[f'{k}: 需要 {v}，得到 {mapping.get(k)}' for k,v in expected.items() if mapping.get(k)!=v]
    if errors:
        raise ValueError('口径不匹配。'+' / '.join(errors))
    return True


def normalize_stock_code(code: str, market: str | None = None) -> tuple[str, str, str]:
    """Normalize stock code while preserving leading zeros, returning (market, code, company_id)."""
    raw = str(code).strip()
    if not raw:
        raise ValueError('证券代码不能为空')

    detected_market = market.strip().upper() if market else None
    upper = raw.upper()
    if len(upper) > 2 and upper[:2] in _MARKETS and upper[2:].isdigit():
        detected_market = detected_market or upper[:2]
        raw = raw[2:]
    elif '.' in upper:
        head, tail = upper.split('.', 1)
        if tail in _MARKETS and head.isdigit():
            detected_market = detected_market or tail
            raw = raw.split('.', 1)[0]

    if not detected_market:
        if len(raw) == 6 and raw.isdigit():
            if raw.startswith('6'):
                detected_market = 'SH'
            elif raw.startswith(('0', '3')):
                detected_market = 'SZ'
            elif raw.startswith(('4', '8', '92')):
                detected_market = 'BJ'
            else:
                detected_market = 'CN'
        else:
            detected_market = 'SIM'

    return detected_market, raw, f'{detected_market}:{raw}'


def parse_decimal_amount(raw: str, field: str, row_num: int) -> Decimal | None:
    """Parse a plain numeric string without commas, percent signs, or NA tokens."""
    text = str(raw).strip()
    if not text:
        return None
    if '%' in text or ',' in text or text.upper() in {'NA', 'N/A', 'NULL', 'NONE', 'NAN', 'INF', '-INF'}:
        raise ValueError(
            f'第 {row_num} 行 {field} 列的值“{text}”格式非法（不是数字）；请去掉千分位逗号、百分号或 NA，缺失请留空'
        )
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(
            f'第 {row_num} 行 {field} 列的值“{text}”格式非法（不是数字）；请去掉千分位逗号、百分号或 NA，缺失请留空'
        ) from None
    if not value.is_finite():
        raise ValueError(f'第 {row_num} 行 {field} 列存在非有限值')
    return value


def to_yuan(value: Decimal | None, unit: str) -> Decimal | None:
    """Convert a monetary amount from the declared unit to RMB yuan (2 decimal places)."""
    if value is None:
        return None
    if unit not in UNIT_MULTIPLIERS:
        raise ValueError(f'无法识别的金额单位: {unit}')
    scaled = value * UNIT_MULTIPLIERS[unit]
    return scaled.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
