"""Freeze original EDGAR quarterly inputs against the installed automotive panel."""
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

from finance_lab.periods import encode
from finance_lab.samples import load_sample
from finance_lab.sources.edgar.client import EdgarClient
from finance_lab.sources.edgar.quarters import quarterly_disclosures


def build():
    blob, _, meta = load_sample('us_sic3711')
    client = EdgarClient(offline=True)
    companies, errors = {}, {}
    for m in meta['members']:
        code, cik = m['ticker'], m['cik']
        source, _ = client.company_facts(cik)
        periods = meta['periods'][code]
        years = {}
        for y, fy in sorted(periods.items()):
            prev = periods.get(str(int(y)-1))
            if not prev:
                continue  # No confirmed opening boundary.
            start = (date.fromisoformat(prev['period_end']) + timedelta(days=1)).isoformat()
            try:
                data = list(quarterly_disclosures(source, cik=cik, year=int(y), start=start, end=fy['period_end']))
                if any(f.form == '10-K' and f.accession != fy['accn'] for f in data):
                    raise ValueError('年报版本不一致')
                if data:
                    years[y] = [json.loads(encode(f)) for f in data]
            except ValueError as exc:
                errors[f'{code}/{y}'] = str(exc)
        if years:
            companies[code] = years
    print({k:list(v) for k,v in companies.items()}, errors)
    payload = dict(sha256=hashlib.sha256(blob).hexdigest(), companies=companies, errors=errors)
    dest = Path('samples/quarterly/us_sic3711.json')
    dest.parent.mkdir(exist_ok=True)
    dest.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':'))+'\n')


if __name__ == '__main__':
    build()
