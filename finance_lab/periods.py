"""B1: immutable period ledger. Annual compatibility, version selection and reconciliation."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from fractions import Fraction

from .sources.base import CompanyPeriod, Disclosure

VERSION = 'company-period-v1'


def encode(fact: Disclosure) -> str:
    return json.dumps(asdict(fact), ensure_ascii=False, default=str, sort_keys=True, separators=(',', ':'))


def decode(payload: str) -> Disclosure:
    raw = json.loads(payload)
    raw['period'] = CompanyPeriod(**raw['period'])
    raw['value'] = Decimal(raw['value'])
    return Disclosure(**raw)


def snapshot_id(payloads):
    digest = hashlib.sha256(VERSION.encode())
    for item in sorted(payloads):
        digest.update(b'\n')
        digest.update(item.encode())
    return digest.hexdigest()


def select_disclosures(facts, *, as_of: str, policy='latest'):
    """One source and scope per key. Unknown filing dates are never historical evidence."""
    cutoff = date.fromisoformat(as_of)
    if policy not in ('original', 'latest'):
        raise ValueError('未知披露版本选择方式')
    groups = {}
    for f in facts:
        if not f.filed_at or date.fromisoformat(f.filed_at) > cutoff:
            continue
        if policy == 'original' and f.basis in {'amendment', 'comparative'}:
            continue
        groups.setdefault(f.key, []).append(f)
    chosen = []
    for group in groups.values():
        when = (max if policy == 'latest' else min)(date.fromisoformat(f.filed_at) for f in group)
        same_day = [f for f in group if date.fromisoformat(f.filed_at) == when]
        if len({f.value for f in same_day}) != 1:
            raise ValueError('同日披露数值冲突，请核对申报版本')
        chosen.append(min(same_day, key=encode))
    return sorted(chosen, key=encode)


def annual_disclosures(panel, provenance):
    """Audit an EDGAR annual snapshot against field-level provenance, including later filings."""
    from .sources.edgar.concepts import CONCEPTS
    for code in panel.codes:
        cik = panel.edgar_ciks[code]
        for y in panel.year_map(code):
            period = panel.period(code, y)
            fields = provenance['values'][code + '.US'][str(y)]
            for field in panel.fields:
                data = fields[field]
                value = data.get('value')
                if panel.raw(code, field, y) != (None if value is None else Fraction(value)):
                    raise ValueError(f'{code} {y} {field} 报表和来源值不符')
                if value is None:
                    continue
                if data.get('period_end') != period['period_end']:
                    raise ValueError(f'{code} {y} {field} 来源期末不符')
                window = CompanyPeriod(f'SEC:{int(cik):010d}', y, None, 'FY',
                                       data.get('period_start'), period['period_end'])
                accn = data['accn']
                basis = 'comparative' if accn != period['accn'] else 'reported'
                yield Disclosure(window, field, CONCEPTS[field]['kind'], Decimal(value),
                                 'SEC', accn, data.get('filed'), accn, 'USD', 'USD',
                                 data['concept'], basis, data['form'])
