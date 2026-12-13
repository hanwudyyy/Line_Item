"""Offline group comparison. Monetary columns share a unit, thresholds use percentage points."""
import csv
import hashlib
import io
import json
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / 'tests/fixtures/demo.csv'
FIELDS = 'code name industry year ar revenue assets profit'.split()


def panel(blob, year, industry):
    rows = csv.DictReader(io.StringIO(blob.decode('utf-8-sig')))
    if rows.fieldnames != FIELDS:
        raise ValueError('列名或顺序不符合模板')
    values = []
    for n, row in enumerate(rows, 2):
        if None in row or None in row.values() or not all(row[k].strip() for k in FIELDS[:4]):
            raise ValueError(f'第 {n} 行标识或列数有误')
        nums = []
        for field in FIELDS[4:]:
            s = row[field].strip()
            if s and not Decimal(s).is_finite():
                raise ValueError(f'第 {n} 行存在非有限值')
            nums.append(s or None)
        values.append((*[row[k].strip() for k in FIELDS[:3]], int(row['year']), *nums))
    if not values:
        raise ValueError('空样本')
    with duckdb.connect(':memory:', config={'enable_external_access': 'false'}) as db:
        db.execute('CREATE TABLE f(code VARCHAR, label VARCHAR, sector VARCHAR, yr INT, ar VARCHAR, rev VARCHAR, assets VARCHAR, profit VARCHAR)')
        db.executemany('INSERT INTO f VALUES (?,?,?,?,?,?,?,?)', values)
        if db.execute('SELECT code, yr FROM f GROUP BY code, yr HAVING count(*)>1').fetchone():
            raise ValueError('重复公司年度，请先核对版本')
        # Exact year joins prevent gaps from being treated as adjacent periods.
        selected = db.execute('''SELECT t.code,t.label,b.ar,b.rev,b.assets,t.ar,t.rev,t.assets,t.profit,
            u.assets,u.profit FROM f t LEFT JOIN f b ON b.code=t.code AND b.yr=t.yr-1
            LEFT JOIN f u ON u.code=t.code AND u.yr=t.yr+1
            WHERE t.yr=? AND t.sector=? ORDER BY t.code''', [year, industry]).fetchall()
    if not selected:
        raise ValueError('基准年或行业无数据')
    valid, excluded = [], {}
    for code, name, *amounts in selected:
        if None in amounts:
            excluded[code] = '缺相邻年份或必要字段'
            continue
        ar0, rev0, a0, ar, rev, a, profit, a1, profit1 = map(Fraction, amounts)
        if min(ar0, rev0, a0, a, a1) <= 0:
            excluded[code] = '基期应收、营收或资产非正'
            continue
        gap = 100 * (ar/ar0 - rev/rev0)
        now, later = 200*profit/(a0+a), 200*profit1/(a+a1)
        valid.append((code, name, gap, now, later))
    return valid, excluded


def run(blob, year=2023, industry='制造业', op='gt', threshold_pp=0):
    if op not in ('gt', 'ge') or type(threshold_pp) not in (int, float):
        raise ValueError('只支持 gt、ge 和数值门槛')
    threshold = Fraction(str(threshold_pp))
    valid, excluded = panel(blob, year, industry)
    records = []
    for code, name, gap, now, later in valid:
        observed = gap > threshold if op == 'gt' else gap >= threshold
        records.append(dict(code=code, name=name, gap_pp=float(gap), roa_pct=float(now),
                            next_roa_pct=float(later), down=later<now, observed=observed))
    groups = []
    for flag in (True, False):
        subset = [r for r in records if r['observed']==flag]
        k = sum(r['down'] for r in subset)
        groups.append(dict(n=len(subset), down=k, rate=k/len(subset) if subset else None))
    params = dict(year=year, industry=industry, op=op, threshold_pp=threshold_pp)
    result = dict(version='0.1', dataset=hashlib.sha256(blob).hexdigest(), params=params,
                  records=records, excluded=excluded, groups=groups)
    result['id'] = hashlib.sha256(json.dumps(result,sort_keys=True).encode()).hexdigest()[:16]
    return result


def verify(blob, saved):
    if saved != run(blob, **saved['params']):
        raise ValueError('数据、参数或结果不一致')
    return True


def demo():
    blob = DEMO.read_bytes()
    runs = [run(blob), run(blob, op='ge', threshold_pp=10)]
    folder = ROOT/'reports'
    folder.mkdir(exist_ok=True)
    for result in runs:
        path = folder / (result['id']+'.json')
        path.write_text(json.dumps(result,ensure_ascii=False,indent=2), encoding='utf-8')
        verify(blob,json.loads(path.read_text(encoding='utf-8')))
        print(path.name, result['groups'])


if __name__ == '__main__':
    demo()
