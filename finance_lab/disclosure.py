"""G5-3：报告期、披露日、版本与截止日状态的统一只读视图。"""
from __future__ import annotations

from collections import Counter
from typing import Any

STATUS_ZH = {
    'available': '截止日可用',
    'not_yet_disclosed': '截止日尚未披露',
    'unknown_date': '披露日期未知',
    'no_disclosure': '没有披露记录',
}


def disclosure_entry(panel, code: str, year: int, as_of: str | None = None) -> dict[str, Any]:
    period = panel.period(code, year) or {}
    raw = (panel.quarter_data or {}).get(code, {}).get(str(year), [])
    dates = []
    versions = set()
    slot_versions: dict[tuple, set] = {}
    sources = set()
    amendments = set()
    for value in (period.get('field_filed') or {}).values():
        if value:
            dates.append(str(value))
    if period.get('filed'):
        dates.append(str(period['filed']))
    if period.get('accn'):
        version = (str(period['accn']), str(period.get('revision_id') or period['accn']))
        versions.add(version)
        slot_versions.setdefault((year, None, 'FY', period.get('period_end')), set()).add(version)
    for item in raw:
        filed = item.get('filed_at')
        if filed:
            dates.append(str(filed))
        version = (str(item.get('accession') or ''), str(item.get('revision_id') or ''))
        versions.add(version)
        p = item.get('period') or {}
        slot = (p.get('fiscal_year'), p.get('fiscal_quarter'), p.get('period_type'), p.get('period_end'))
        slot_versions.setdefault(slot, set()).add(version)
        if item.get('source'):
            sources.add(str(item['source']))
        if item.get('basis') == 'amendment':
            amendments.add(version)
    events = [e for e in (getattr(panel, 'disclosure_events', None) or {}).get(code, []) if e.get('fiscal_year') == year]
    for event in events:
        if event.get('fiscal_year') != year:
            continue
        filed = event.get('filed_at')
        if filed:
            dates.append(str(filed))
        version = (str(event.get('accession') or event.get('event_id') or ''), str(event.get('revision_id') or event.get('accession') or event.get('event_id') or ''))
        versions.add(version)
        slot_versions.setdefault((year, None, 'FY', event.get('period_end')), set()).add(version)
        if event.get('basis') == 'amendment':
            amendments.add(version)
        sources.add('edgar')
    dates = sorted(set(dates))
    versions.discard(('', ''))
    if not period and not raw and not events:
        status = 'no_disclosure'
    elif as_of and not dates:
        status = 'unknown_date'
    elif as_of and not any(d <= as_of for d in dates):
        status = 'not_yet_disclosed'
    else:
        status = 'available'
    return {
        'company': code, 'year': year, 'status': status, 'status_zh': STATUS_ZH[status],
        'period_end': period.get('period_end') or next((r.get('period', {}).get('period_end') for r in raw if r.get('period')), None),
        'first_filed': dates[0] if dates else None, 'last_filed': dates[-1] if dates else None,
        'as_of': as_of, 'available_n': sum(d <= as_of for d in dates) if as_of else len(dates),
        'unknown_date': not dates, 'version_n': len(versions), 'period_n': len(slot_versions),
        'version_ids': sorted(f'{a}/{r}' for a, r in versions), 'amendment_n': len(amendments),
        'restated_period_n': sum(len(v) > 1 for v in slot_versions.values()),
        'multiple_versions': any(len(v) > 1 for v in slot_versions.values()),
        'restated': len(amendments) > 0,
        'sources': sorted(sources), 'accounting_standard': period.get('accounting_standard') or panel.accounting_standard,
    }


def summarize(entries: list[dict[str, Any]]) -> dict[str, Any]:
    counts = Counter(e['status'] for e in entries)
    return {'n': len(entries), 'by_status': dict(sorted(counts.items())),
            'restated_n': sum(e['restated'] for e in entries),
            'multi_version_n': sum(e['multiple_versions'] for e in entries),
            'unknown_date_n': sum(e['unknown_date'] for e in entries)}
