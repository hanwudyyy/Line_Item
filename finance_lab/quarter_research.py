"""Quarterly operations use only the parent study's frozen disclosure inputs."""
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from .dictionary import get_metric
from .periods import decode
from .quarters import single_quarter, ttm, trailing_margin, quarter_change
from .sources.edgar.quarters import FIELDS

MODES = {'level': '单季', 'ttm': '滚动四季', 'yoy': '比上年同季增减', 'qoq': '比上一季增减'}
STOCKS = {'assets', 'total_liabilities'}
QUARTERS = '一二三四'
REQUEST = re.compile(r'季度|单季|财季|季报|[一二三四1234]季|[Qq][1-4]|TTM|滚动四季|滚动十二个月', re.I)


@lru_cache(maxsize=4)
def _load_pilot(path: str, mtime: float) -> dict:
    return json.loads(Path(path).read_text())


def attach_pilot(sample, blob, meta):
    """季度试点只挂到与之对应的年度快照上（按 SHA-256 核对）。文件按修改时间缓存，不在每次请求时重读。"""
    if sample != 'us_sic3711' or not meta:
        return meta
    path = Path(__file__).resolve().parents[1]/'samples/quarterly/us_sic3711.json'
    if path.exists():
        pilot = _load_pilot(str(path), path.stat().st_mtime)
        if pilot['sha256'] == hashlib.sha256(blob).hexdigest():
            return {**meta, 'quarter_v1': pilot['companies']}
    return meta


def plan(eng, rec, parent=None):
    from .continuation import state_of
    from .company_resolver import extract_mentioned_metrics
    from .topics import resolve_companies

    from .continuation import excluded_years, is_summary

    q = rec['question']
    prior = next((s['args'] for s in (parent or {}).get('steps', []) if s['op']=='quarter_series'), {})
    annual = re.search('全年|年度|年报', q)
    if parent and (parent.get('understanding') or {}).get('source')=='quarter' and parent['status']=='needs_clarification' and not REQUEST.search(q) and not annual:
        q = parent['question'] + ' ' + q
    if not REQUEST.search(q) and (not prior or annual):
        return None
    def ask(reason):
        rec.update(status='needs_clarification', understanding=dict(source='quarter', reason=reason, clarification={'question':reason}))
        return rec

    if annual and REQUEST.search(q):
        return ask('请分别查询年度和季度，避免混合口径。')
    if is_summary(q):
        return ask('总结暂不支持季度结果。可在侧栏回看各轮季度研究，或新建研究查询年度数据后再总结。')
    if excluded_years(q):
        return ask('季度研究一次只看一个财年，不能去掉年份。请直接指定要看的财年，例如“看 2024 年”。')
    # “滚动四季”“上一季”“最近一季”“上年同季”是口径或相对说法，不是第几季
    plain = re.sub(r'滚动四季|上一?个?季度?|上季|最近一个?季度?|最新一个?季度?|上年同季|去年同季', '', q)
    old = (state_of(parent) if parent else None) or {}
    matches = resolve_companies(q, eng.panel)
    codes = matches['codes'] or old.get('companies', [])
    if matches['outside'] or matches['ambiguous'] or len(codes) != 1:
        return ask('季度研究一次查看一家公司，请指定汽车整车样本中的公司。')
    code = codes[0]
    available = eng.panel.quarter_data.get(code, {})
    if not available:
        return ask('这份快照没有该公司的季度数据。请在美股汽车整车样本中新建研究。')
    if re.search('季报|累计|半年|上半年|下半年|年初至今|排名|同业|增长率|增速|百分比|截至|截止|总结|汇总', q):
        return ask('目前可查单季值、滚动四季或同比和环比增减额。请指定一种，例如“2025 年第二季度营收”。')
    metrics = extract_mentioned_metrics(q) or old.get('metrics', [])
    if len(metrics)!=1 or metrics[0] not in (*FIELDS, 'net_margin'):
        return ask('请选择一项：营收、营业成本、净利润、经营现金流、总资产、总负债或滚动四季净利率。')
    mid = metrics[0]
    modes = [m for m, rx in [('ttm','TTM|滚动'), ('qoq','环比|上一?个?季度?|上季'), ('yoy','同比|上年同季|去年同季|上年同期|去年同期'),
                             ('level','单季')]
             if re.search(rx,q,re.I)]
    if len(modes)>1:
        return ask('请分别查询单季、滚动四季、同比或环比。')
    explicit_period = bool(re.search(r'各季|每季|[Qq][1-4]|第?[一二三四1234]季', plain))
    mode = modes[0] if modes else 'level' if explicit_period else prior.get('mode','level')
    if mid == 'net_margin' and mode!='ttm' or mode=='ttm' and mid in STOCKS:
        return ask('净利率目前支持滚动四季。资产与负债请查询季末余额。')
    years = sorted(set(map(int,re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)',q))))
    latest = bool(re.search('最近一个?季度?|最新一个?季度?',q))
    if len(years)>1 or re.search('近[两三四五2-9]年',q):
        return ask('请一次指定一个财年。')
    year = max(years or ([] if latest else old.get('years', [])) or list(map(int,available)))
    if str(year) not in available:
        return ask(f'快照没有 {year} 财季数据。可选财年为 '+ '、'.join(sorted(available))+'。')
    periods = re.findall(r'[Qq]([1-4])|第([一二三四1234])季|(?<![0-9])([一二三四1234])季', plain)
    nums = [str(QUARTERS.index(x)+1) if x in QUARTERS else x for pair in periods for x in pair if x]
    if re.search(r'[Qq](?![1-4](?![0-9]))[0-9]|第[五六七八九0-9]{2,}季|第[五六七八九05-9]季|近[两二三四2-4]季', plain):
        return ask('请指定第一至第四季度，或查询各季度。')
    if len(nums)>1:
        return ask('请查询一个季度，或用“各季度”查看全年。')
    which = prior.get('quarter','all')
    if latest:
        which = '4'  # The pilot includes only closed fiscal years.
    elif nums:
        which = nums[0]
    elif re.search('各季|每季|按季|逐季',q):
        which = 'all'
    title = f'{eng.panel.name(code)} · {year} 财年' + ('各季度' if which=='all' else '第'+which+'季')
    if latest:
        title = '样本内最近一季 · ' + title
    title += ' · ' + ('季末' if mid in STOCKS and mode=='level' else MODES[mode]) + get_metric(mid)['zh_name']
    args = dict(company=code, metric=mid, year=year, quarter=which, mode=mode)
    rec['understanding'] = {}
    return eng._accept_plan(rec, dict(intent=title, sub_questions=[dict(id='Q1',text=title)],
        steps=[dict(op='quarter_series',args=args,reason=title,sub_question='Q1')]), source='quarter')


def _evidence(x, num):
    e = dict(field=x.inputs[0].field, year=x.year, quarter=x.quarter, method=x.method, value=num(x.value),
             filings=[f.accession for f in x.inputs])
    if x.rounding:  # 直接披露与累计差分只差取整：取直接披露值，差分结果一并保留
        r = x.rounding
        e['rounding'] = dict(calculated=num(r['calculated']), difference=num(r['difference']), unit=r['unit'],
                             filings=[f.accession for f in r['inputs']])
    return e


def execute(panel, args):
    from .ops.engine import num, _signal

    code, year, metric, mode = (args[k] for k in ('company','year','metric','mode'))
    data = panel.quarter_data[code]
    cache = {}
    conflicts = []
    def point(field, index):
        y, i = divmod(index,4)
        q = i+1
        key = field,y
        if key not in cache:
            obs = {}
            for raw in data.get(str(y),[]):
                if raw['field'] != field:
                    continue
                f = decode(json.dumps(raw))
                p = f.period
                if (p.company_id != f'SEC:{int(panel.edgar_ciks[code]):010d}' or p.fiscal_year!=y
                        or not f.filed_at or f.currency!='USD' or f.unit!='USD' or f.basis!='reported'):
                    raise ValueError('披露与公司、财年或币种不符')
                slot = (p.fiscal_quarter or 4,p.period_type)
                if slot in obs:
                    raise ValueError('同一期间多条披露')
                obs[slot] = f
            cache[key] = obs
        obs = cache[key]
        cur = obs.get((q,'FY' if q==4 else 'Q' if field in STOCKS else 'YTD'))
        if not cur:
            raise ValueError(f'{y} 财年 Q{q} 缺少可匹配的{get_metric(field)["zh_name"]}')
        if field in STOCKS:
            return single_quarter(cur)
        previous, direct = obs.get((q-1,'YTD')), obs.get((q,'Q'))
        try:
            return single_quarter(cur, previous, direct=direct)
        except ValueError as exc:
            if direct and previous and '冲突' in str(exc):
                conflicts.append(dict(year=y, quarter=q, field=field,
                                      reported=str(direct.value), calculated=str(single_quarter(cur, previous).value),
                                      filings=[cur.accession, previous.accession]))
            raise

    rows, signals = [], []
    for q in range(1,5) if args['quarter']=='all' else [int(args['quarter'])]:
        conflicts.clear()
        idx = year*4+q-1
        row = dict(year=year,quarter=q,value=None)
        try:
            if mode=='ttm':
                def four(field):
                    return [point(field,j) for j in range(idx-3,idx+1)]
                if metric=='net_margin':
                    a,b = four('profit'), four('revenue')
                    value, inputs = trailing_margin(a,b), a+b
                else:
                    win = ttm(four(metric))
                    value, inputs = win.value, win.points
            else:
                current = point(metric, idx)
                if mode=='level':
                    value, inputs = current.value, [current]
                else:
                    win = quarter_change(current, point(metric,idx-(4 if mode=='yoy' else 1)),mode=mode)
                    value, inputs = win.value, win.points
            row.update(value=num(value), start=inputs[0].start if mode=='ttm' else inputs[-1].start,
                       end=inputs[-1].end, filed=max(x.available_on for x in inputs),
                       evidence=[_evidence(x, num) for x in inputs])
        except ValueError as exc:
            row['reason'] = str(exc)
            if conflicts:
                clash = conflicts[0]
                row['conflict'] = clash
                row['reason'] = (f'{clash["year"]} Q{clash["quarter"]} {get_metric(clash["field"])["zh_name"]}冲突'
                                 f'，直接披露 {clash["reported"]} 美元，累计差分 {clash["calculated"]} 美元')
            signals.append(_signal('target_missing',f'{year} Q{q} · {exc}'))
        rows.append(row)
    label = '季末' if metric in STOCKS and mode=='level' else MODES[mode]
    m = dict(metric_id=metric,zh_name=label+get_metric(metric)['zh_name'],unit=get_metric(metric)['unit'],
             points=rows,available_n=sum(r['value'] is not None for r in rows))
    return dict(code=code,name=panel.name(code),year=year,mode=mode,metrics=[m]), signals
