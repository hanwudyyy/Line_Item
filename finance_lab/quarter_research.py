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
REQUEST = re.compile(r'季度|单季|财季|季报|季末|[一二三四五六七八九十两\d]个?季|[Qq][1-4]|TTM|滚动四季|滚动十二个月', re.I)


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


_CN = {'一': 1, '两': 2, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10,
       '十一': 11, '十二': 12}
_ADD = re.compile(r'再加上?|加上|加入|增加|也看|也加|补上|并入')
_TO_ANNUAL = re.compile(r'切回年度|换成年度|改成年度|改回年度|回到年度|看年度|按年度|年度口径|改看全年|换成全年')
_COUNT = re.compile(r'(?:最近|近|过去|前)\s*(\d{1,2}|十[一二]?|[一两二三四五六七八九])\s*个?\s*(?:季度|季|财季)')
_ONE_Q = re.compile(r'(?<!\d)((?:19|20)\d{2})\s*(?:财?年)?\s*(?:第?\s*([一二三四1-4])\s*(?:季度|季)|[Qq]([1-4]))')
_YEAR_ALL = re.compile(r'(?<!\d)((?:19|20)\d{2})\s*财?年?\s*(?:各|每|全部|四个)\s*季')


_Q_ONLY = re.compile(r'第\s*([一二三四1-4])\s*(?:季度|季)|[Qq]([1-4])')


def _anchor_year(old_p: dict | None, old: dict) -> int:
    """追问只说“第一季度”时取上一轮期间的最后一个财年。"""
    if old_p and old_p['frequency'] == 'quarter':
        r = old_p['range']
        if r['type'] == 'span':
            return int(r['end'][:4])
        if r['type'] == 'list':
            return int(r['periods'][-1][:4])
    return max(old.get('years') or [0])


def _count(tok: str) -> int:
    return int(tok) if tok.isdigit() else _CN[tok]


def _range_text(period: dict) -> str:
    r = period['range']
    unit = '季' if period['frequency'] == 'quarter' else '年'
    if r['type'] == 'latest':
        return f'最近 {r["count"]} 个{"季度" if unit == "季" else "财年"}'
    if r['type'] == 'span':
        return f'{r["start"]}–{r["end"]}'
    return '、'.join(r['periods'])


def plan(eng, rec, parent=None):
    """未配置模型时的季度规则兜底：生成带 period/transform 的 series 或 company_compare（B4-R4）。

    配置了模型时不走这里（首问与追问都由模型规划）。追问沿用上一轮的公司、指标、期间和变换，只改用户提到的条件。
    """
    from .company_resolver import extract_mentioned_metrics
    from .continuation import excluded_years, is_summary, state_of
    from .dictionary import get_metric
    from .ops.engine import OpsValidationError
    from .periods import measure_zh
    from .period_values import STOCK_FIELDS, growth_base, quarter_metrics
    from .topics import resolve_companies

    q = rec['question']
    old = (state_of(parent) if parent else None) or {}
    old_p, old_t = old.get('period'), old.get('transform')
    old_q = bool(old_p and old_p['frequency'] == 'quarter') or any(
        s['op'] == 'quarter_series' for s in (parent or {}).get('steps') or [])
    if parent and (parent.get('understanding') or {}).get('source') == 'quarter' \
            and parent['status'] == 'needs_clarification' and not REQUEST.search(q):
        q = parent['question'] + ' ' + q
    to_annual = bool(_TO_ANNUAL.search(q))
    if not REQUEST.search(q) and not old_q and not old_p:
        return None
    if old_p and not old_q and not REQUEST.search(q):
        return None  # 年度期间的追问交给原有规则

    def ask(reason):
        rec.update(status='needs_clarification',
                   understanding=dict(source='quarter', reason=reason, clarification={'question': reason}))
        return rec

    if re.search('全年|年报', q) and REQUEST.search(q) and not to_annual:
        return ask('请分别查询年度和季度，避免混合口径。')
    if is_summary(q):
        return ask('总结暂不支持季度结果。可在侧栏回看各轮季度研究，或新建研究查询年度数据后再总结。')
    if excluded_years(q):
        return ask('季度研究不能去掉年份。请直接说要看的期间，例如“最近八个季度”或“2024 年各季度”。')

    # 公司：提到新公司且带“再加上”→ 并入；只提新公司 → 换成；没提 → 沿用
    matches = resolve_companies(q, eng.panel)
    if matches['outside'] or matches['ambiguous']:
        return ask('请指定汽车整车样本中的公司（一次 1–5 家）。')
    olds = list(old.get('companies') or [])
    if matches['codes'] and _ADD.search(q) and olds:
        codes = olds + [c for c in matches['codes'] if c not in olds]
    else:
        codes = matches['codes'] or olds
    if not 1 <= len(codes) <= 5:
        return ask('季度查询一次看 1–5 家公司，请指定汽车整车样本中的公司。')
    if not any(eng.panel.quarter_data.get(c) for c in codes):
        return ask('这份快照没有这些公司的季度数据。请在美股汽车整车样本中新建研究，或改问年度数据。')

    # 指标
    metrics = extract_mentioned_metrics(q) or list(old.get('metrics') or [])
    growth_asked = False
    if not to_annual:  # “营收同比增速”在季度里是营收加同比增速变换
        base = [growth_base(m) for m in metrics]
        growth_asked = any(base)
        metrics = list(dict.fromkeys(b or m for b, m in zip(base, metrics)))
    ok = set(quarter_metrics())
    if not metrics or len(metrics) > 3 or (not to_annual and any(m not in ok for m in metrics)):
        return ask('季度可查：营收、营业成本、净利润、经营现金流、总资产、总负债，以及毛利率、净利率、资产负债率、净现比、经营现金流营收比。请选 1–3 项。')
    stock = any(m in STOCK_FIELDS or m == 'debt_to_assets' for m in metrics)
    if stock and not all(m in STOCK_FIELDS or m == 'debt_to_assets' for m in metrics):
        return ask('流量指标（营收、利润、现金流）和季末余额（资产、负债）请分开查询。')
    ratio = all(get_metric(m)['unit'] in ('%', 'ratio') for m in metrics)
    if any(get_metric(m)['unit'] in ('%', 'ratio') for m in metrics) and not ratio:
        return ask('金额和比率请分开查询（比率只看差额，金额可看增速）。')

    # 取值口径
    if to_annual:
        basis = 'reported'
    elif stock:
        if re.search('滚动|TTM|年初至今|累计', q, re.I):
            return ask('资产、负债等余额只能看季末值，不能做滚动四季或累计。')
        basis = 'reported'
    elif re.search('TTM|滚动', q, re.I):
        basis = 'ttm'
    elif re.search('年初至今|累计', q):
        basis = 'ytd'
    elif re.search('单季', q):
        basis = 'single'
    else:
        basis = (old_p or {}).get('basis') if old_q and (old_p or {}).get('basis') in ('single', 'ytd', 'ttm') else 'single'

    # 变换
    comp = 'yoy' if re.search('同比|上年同季|去年同季|上年同期|去年同期', q) else \
        'previous' if re.search(r'环比|上一?个?季度?|上季', re.sub('最近一个?季度?', '', q)) else None
    kind = 'growth_rate' if re.search('增速|增长率|增幅|涨幅|%|百分比', q) else \
        'difference' if re.search('增减|差额|变化额|增加了多少|减少了多少|百分点', q) else None
    if re.search('水平|本身|原值|金额是多少|单季值|季末值', q):
        transform = {'type': 'level'}
    elif comp or kind or growth_asked:
        transform = {'type': kind or ('difference' if ratio else 'growth_rate'), 'comparison': comp or 'yoy'}
    else:
        transform = dict(old_t) if old_t else {'type': 'level'}
    if transform['type'] == 'growth_rate' and ratio:
        transform['type'] = 'difference'

    # 范围
    if to_annual:
        ys = sorted(set(map(int, re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)', q))))
        rng = {'type': 'list', 'periods': [str(y) for y in ys]} if ys else {'type': 'latest', 'count': 3}
        period = {'frequency': 'annual', 'range': rng}
    else:
        one = _ONE_Q.findall(q)
        whole = _YEAR_ALL.findall(q)
        cnt = _COUNT.search(q)
        if re.search(r'[Qq](?![1-4](?![0-9]))[0-9]|第[五六七八九0]季', q):
            return ask('请指定第一至第四季度。')
        if one:
            keys = [f'{y}Q{(int(q2) if q2 else "一二三四".index(qc) + 1 if not qc.isdigit() else int(qc))}' for y, qc, q2 in one]
            rng = {'type': 'list', 'periods': keys}
        elif whole:
            y = int(whole[0])
            rng = {'type': 'span', 'start': f'{y}Q1', 'end': f'{y}Q4'}
        elif cnt:
            rng = {'type': 'latest', 'count': _count(cnt.group(1))}
        elif _Q_ONLY.search(re.sub(r'滚动四季|上一?个?季度?|上季|上年同季|去年同季', '', q)) and (old_p or old.get('years')):
            m = _Q_ONLY.search(re.sub(r'滚动四季|上一?个?季度?|上季|上年同季|去年同季', '', q))
            qn = int(m.group(2)) if m.group(2) else '一二三四'.index(m.group(1)) + 1 if not m.group(1).isdigit() else int(m.group(1))
            rng = {'type': 'list', 'periods': [f'{_anchor_year(old_p, old)}Q{qn}']}
        elif re.search('最近一个?季度?|最新一个?季度?', q):
            rng = {'type': 'latest', 'count': 1}
        elif re.search(r'(?<!\d)(?:19|20)\d{2}(?!\d)', q):
            y = max(map(int, re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)', q)))
            rng = {'type': 'span', 'start': f'{y}Q1', 'end': f'{y}Q4'}
        elif old_q and old_p:
            rng = old_p['range']
        elif old.get('years'):  # 年度研究上追问“按季度看”：看上一轮最近一个财年的四个季度
            y = max(old['years'])
            rng = {'type': 'span', 'start': f'{y}Q1', 'end': f'{y}Q4'}
        else:
            rng = {'type': 'latest', 'count': 4}
        if rng['type'] != 'latest':
            have = {int(y) for c in codes for y in eng.panel.quarter_data.get(c, {})}
            ks = rng.get('periods') or [rng['start'], rng['end']]
            if not all(int(k[:4]) in have for k in ks):
                return ask('快照没有这些财季的数据。可选财年为 ' + '、'.join(map(str, sorted(have))) + '。')
        period = {'frequency': 'quarter', 'basis': basis, 'range': rng}
        if re.search('自然季度|日历季度|按日历', q):
            period['alignment'] = 'calendar'
        elif old_q and old_p and old_p.get('alignment') == 'calendar':
            period['alignment'] = 'calendar'
    if not to_annual and basis == 'reported':
        period.pop('basis', None)
    args = {'metrics': metrics, 'period': period}
    if transform['type'] != 'level':
        args['transform'] = transform
    step = ({'op': 'series', 'args': {'company': codes[0], **args}} if len(codes) == 1
            else {'op': 'company_compare', 'args': {'companies': codes, **args}})
    names = '、'.join(eng.panel.name(c).split('（')[0] for c in codes)
    zh = '、'.join(measure_zh(get_metric(m)['zh_name'], period if period['frequency'] == 'quarter' else None, transform,
                              stock=stock) for m in metrics)
    title = f'{names} · {_range_text(period)} · {zh}'
    rec['understanding'] = {}
    try:
        return eng._accept_plan(rec, dict(intent=title, sub_questions=[dict(id='Q1', text=title)],
                                          steps=[dict(**step, reason=title, sub_question='Q1')]), source='quarter')
    except OpsValidationError as exc:
        return ask(f'这个组合暂时算不了：{exc}')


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
