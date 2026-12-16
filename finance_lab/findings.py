"""G2-13 A2：从已验证的计算结果中找出值得写的发现（首批：拐点、区间高低点、背离）。

纯函数，不调用模型、不改动计算结果。输入是研究记录里的 ``results``（各操作的输出），输出发现列表；
每条发现写明类型、公司、指标、期间、比较基准、方向、限制，并把文中要用到的每个数值登记为
可复算的引用值（编号 ``Xk:名称``）。引用值只有两种来历：

- ``pick``：直接读取某个结果输出中的某个位置（例如 ``R2`` 的 ``points[2].value``）；
- ``sub`` / ``rate``：由已登记的引用值相减或求变化率（百分比）。

复算时用重放得到的结果再跑一遍 :func:`extract_findings`，逐项比较，确保发现本身也可复算。

判定原则（见 G2-13 计划 A2）：
- 拐点只看连续有效年份的相邻变化；中间缺年时分段处理，不写成连续；持平的年份保留为并列的平台期。
- 区间最高点 / 最低点与趋势反转分开登记：最高点在端点时不是拐点。
- 背离只比较同一公司、同一组相邻年份、两个口径不同的指标（利润金额与利润率分开处理）。
- 所有发现描述的都是财报数字的变化，不代表经营原因。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

FINDINGS_VERSION = 'g2-13-findings-v1'
MAX_FINDINGS_FOR_MODEL = 12

LIMIT_ACCOUNTING = '这是财报数字的变化，不说明经营上的原因'

# 背离：两个口径不同的指标在同一组相邻年份反向变化。(指标 A, 指标 B, 说明)
DIVERGENCE_PAIRS: tuple[tuple[str, str, str], ...] = (
    ('revenue', 'parent_profit', '营收与归母净利润反向变化'),
    ('revenue', 'profit', '营收与净利润反向变化'),
    ('parent_profit', 'net_margin', '利润金额与利润率反向变化'),
    ('profit', 'net_margin', '利润金额与利润率反向变化'),
    ('gross_margin_pct', 'net_margin', '毛利率与净利率反向变化'),
    ('parent_profit', 'operating_cash_flow', '利润与经营现金流反向变化'),
    ('profit', 'operating_cash_flow', '利润与经营现金流反向变化'),
    ('revenue', 'operating_cash_flow', '营收与经营现金流反向变化'),
)


def _frac(v: Any) -> Fraction | None:
    if v is None:
        return None
    if isinstance(v, dict):
        v = v.get('fraction', v.get('value'))
    if v is None:
        return None
    try:
        return Fraction(str(v))
    except (ValueError, ZeroDivisionError):
        return None


def _dunit(unit: str) -> str:
    return 'percentage_point' if unit in ('%', 'pp_plain') else unit


def resolve_path(results: list[dict], src: str, path: list[Any]) -> Any:
    """按 ``path`` 读取结果 ``src`` 的输出；找不到时返回 None。"""
    node: Any = next((r['output'] for r in results if r.get('result_id') == src), None)
    for key in path:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            return None
    return node


# ---------------------------------------------------------------- 时间序列（轨迹）

@dataclass
class _Point:
    year: int
    value: Fraction | None
    src: str
    path: list[Any]


@dataclass
class _Track:
    src: str
    op: str
    code: str
    name: str
    metric: str
    zh: str
    unit: str
    points: list[_Point] = field(default_factory=list)


def _tracks(results: list[dict]) -> list[_Track]:
    """把 series、trend、多年份 company_compare 的输出整理成“公司 × 指标 × 年份”的轨迹。

    同一公司同一指标出现在多个结果里时，只保留年份最多的那一条（同样多时保留先出现的）。
    """
    out: list[_Track] = []
    for r in results:
        rid, op, o = r.get('result_id'), r.get('op'), r.get('output') or {}
        if op == 'series':
            for i, m in enumerate(o.get('metrics') or []):
                t = _Track(rid, op, o.get('company'), o.get('name'), m['metric_id'], m['zh_name'], m['unit'])
                for j, p in enumerate(m.get('points') or []):
                    t.points.append(_Point(p['year'], _frac(p.get('value')), rid, ['metrics', i, 'points', j, 'value']))
                out.append(t)
        elif op == 'trend':
            t = _Track(rid, op, o.get('company'), o.get('name'), o.get('metric_id'), o.get('zh_name'), o.get('unit'))
            for j, p in enumerate(o.get('points') or []):
                t.points.append(_Point(p['year'], _frac(p.get('value')), rid, ['points', j, 'value']))
            if t.metric:
                out.append(t)
        elif op == 'company_compare':
            for i, m in enumerate(o.get('metrics') or []):
                by_year = m.get('by_year') or []
                if len(by_year) < 3:
                    continue
                per: dict[str, _Track] = {}
                for j, e in enumerate(by_year):
                    for k, row in enumerate(e.get('rows') or []):
                        code = row.get('code')
                        t = per.setdefault(code, _Track(rid, op, code, row.get('name'), m['metric_id'], m['zh_name'], m['unit']))
                        t.points.append(_Point(e['year'], _frac(row.get('value')), rid,
                                               ['metrics', i, 'by_year', j, 'rows', k, 'value']))
                    for miss in e.get('missing') or []:
                        code = miss.get('code')
                        t = per.setdefault(code, _Track(rid, op, code, miss.get('name'), m['metric_id'], m['zh_name'], m['unit']))
                        t.points.append(_Point(e['year'], None, rid, []))
                out.extend(per.values())
    best: dict[tuple[str, str], _Track] = {}
    order: list[tuple[str, str]] = []
    for t in out:
        if not t.code or not t.metric:
            continue
        t.points.sort(key=lambda p: p.year)
        key = (t.code, t.metric)
        n = sum(p.value is not None for p in t.points)
        if key not in best:
            best[key] = t
            order.append(key)
        elif n > sum(p.value is not None for p in best[key].points):
            best[key] = t
    return [best[k] for k in order]


def _runs(track: _Track) -> list[list[_Point]]:
    """连续有效年份的分段：缺值或年份不相邻都会断开。"""
    runs: list[list[_Point]] = []
    cur: list[_Point] = []
    for p in track.points:
        if p.value is None:
            if cur:
                runs.append(cur)
            cur = []
            continue
        if cur and p.year != cur[-1].year + 1:
            runs.append(cur)
            cur = []
        cur.append(p)
    if cur:
        runs.append(cur)
    return runs


def _sign(a: Fraction, b: Fraction) -> int:
    return (b > a) - (b < a)


# ---------------------------------------------------------------- 登记引用值

class _Registry:
    def __init__(self, results: list[dict], currency: str):
        self.results = results
        self.currency = currency

    def pick(self, p: _Point, unit: str, label: str, names: list[str], metric: str) -> dict[str, Any]:
        return {'formula': {'op': 'pick', 'src': p.src, 'path': p.path}, 'value': p.value, 'unit': unit, 'label': label,
                'names': names, 'kind': 'level', 'years': [p.year], 'metrics': [metric]}

    @staticmethod
    def sub(a_name: str, a: dict, b_name: str, b: dict, unit: str, label: str, names: list[str], metric: str,
            kind: str = 'change') -> dict[str, Any]:
        """a − b（a 为后一期或被比较方）。"""
        return {'formula': {'op': 'sub', 'args': [a_name, b_name]}, 'value': a['value'] - b['value'], 'unit': _dunit(unit),
                'label': label, 'names': names, 'kind': kind, 'years': sorted(set(a['years']) | set(b['years'])),
                'metrics': [metric]}

    @staticmethod
    def rate(a_name: str, a: dict, b_name: str, b: dict, label: str, names: list[str], metric: str) -> dict[str, Any] | None:
        """(a − b) / b × 100；基数不为正时不计算变化率。"""
        if b['value'] <= 0:
            return None
        return {'formula': {'op': 'rate', 'args': [a_name, b_name]}, 'value': (a['value'] - b['value']) / b['value'] * 100,
                'unit': '%', 'label': label, 'names': names, 'kind': 'change',
                'years': sorted(set(a['years']) | set(b['years'])), 'metrics': [metric]}


def _years_zh(ys: list[int]) -> str:
    return '、'.join(str(y) for y in ys)


def _gap_years(track: _Track) -> list[int]:
    have = [p.year for p in track.points]
    if not have:
        return []
    valid = {p.year for p in track.points if p.value is not None}
    return [y for y in range(min(have), max(have) + 1) if y not in valid]


# ---------------------------------------------------------------- 拐点与区间高低点

def _turning_points(track: _Track, reg: _Registry) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    names = [track.name]
    gaps = _gap_years(track)
    for run in _runs(track):
        if len(run) < 3:
            continue
        steps = [_sign(run[k].value, run[k + 1].value) for k in range(len(run) - 1)]
        k = 0
        prev_dir, prev_end = 0, -1  # 上一段非持平变化的方向，及其结束点下标
        while k < len(steps):
            s = steps[k]
            if s == 0:
                k += 1
                continue
            if prev_dir and s != prev_dir:
                # 拐点：上一段方向结束于 prev_end，到本段开始 k 之间持平的年份并列
                turn = run[prev_end:k + 1]
                # 上一段持续了几期
                b = prev_end
                while b > 0 and steps[b - 1] == prev_dir:
                    b -= 1
                before = prev_end - b
                # 本段之后连续几期同方向
                e = k
                while e + 1 < len(steps) and steps[e + 1] == s:
                    e += 1
                after = e - k + 1
                kind = 'peak' if prev_dir > 0 else 'trough'
                tp, last, start = turn[0], run[e + 1], run[b]
                v = {
                    'start': reg.pick(start, track.unit, f'{track.name} {start.year} 年{track.zh}', names, track.metric),
                    'turn': reg.pick(tp, track.unit, f'{track.name} {tp.year} 年{track.zh}', names, track.metric),
                    'latest': reg.pick(last, track.unit, f'{track.name} {last.year} 年{track.zh}', names, track.metric),
                }
                v['change_before'] = _Registry.sub('turn', v['turn'], 'start', v['start'], track.unit,
                                                   f'{track.name} {track.zh} {start.year}→{tp.year} 年变化', names, track.metric)
                v['change_after'] = _Registry.sub('latest', v['latest'], 'turn', v['turn'], track.unit,
                                                  f'{track.name} {track.zh} {tp.year}→{last.year} 年变化', names, track.metric)
                # 比率类指标只给百分点变化；数值跨过零（如由盈转亏）时变化率没有意义
                crosses = (tp.value > 0) != (last.value > 0) or tp.value == 0 or last.value == 0
                rate = None
                if track.unit not in ('%', 'pp_plain', 'percentage_point') and not crosses:
                    rate = _Registry.rate('latest', v['latest'], 'turn', v['turn'],
                                          f'{track.name} {track.zh} {tp.year}→{last.year} 年变化率', names, track.metric)
                if rate is not None:
                    v['change_after_pct'] = rate
                limits = [LIMIT_ACCOUNTING]
                if len(turn) > 1:
                    limits.append(f'{_years_zh([p.year for p in turn])} 年数值相同，拐点为并列的平台期')
                if gaps:
                    limits.append(f'缺 {_years_zh(gaps)} 年数据，缺口前后不写成连续变化')
                if after == 1 and e + 1 == len(run) - 1:
                    limits.append('反转后只有一期数据，还不能说明新方向会延续')
                if crosses:
                    limits.append('前后数值正负不同（如由盈转亏），不计算变化率')
                out.append({
                    'type': 'turning_point', 'subtype': kind, 'track': track,
                    'period': {'start': start.year, 'turn': [p.year for p in turn], 'end': last.year},
                    'direction': 'down' if s < 0 else 'up', 'before_periods': before, 'after_periods': after,
                    'continues_to_end': run[e + 1] is track_last(track),
                    'baseline': f'{start.year}→{tp.year} 年的{"上升" if prev_dir > 0 else "下降"}',
                    'values': v, 'limits': limits,
                })
            prev_dir, prev_end = s, k + 1
            k += 1
    if out:
        out[-1]['latest'] = True
    return out


def track_last(track: _Track) -> _Point | None:
    valid = [p for p in track.points if p.value is not None]
    return valid[-1] if valid else None


def _extremes(track: _Track, reg: _Registry) -> list[dict[str, Any]]:
    valid = [p for p in track.points if p.value is not None]
    if len(valid) < 3:
        return []
    names = [track.name]
    out = []
    gaps = _gap_years(track)
    for sub, best in (('high', max(p.value for p in valid)), ('low', min(p.value for p in valid))):
        at = [p for p in valid if p.value == best]
        if all(p.value == valid[0].value for p in valid):
            break  # 全部相同：没有高低点可言
        p0 = at[0]
        edge = p0.year in (valid[0].year, valid[-1].year) and len(at) == 1
        v = {'value': reg.pick(p0, track.unit, f'{track.name} {p0.year} 年{track.zh}', names, track.metric)}
        limits = [LIMIT_ACCOUNTING]
        if len(at) > 1:
            limits.append(f'{_years_zh([p.year for p in at])} 年并列')
        if edge:
            limits.append('最值出现在区间端点，不是趋势反转')
        if gaps:
            limits.append(f'缺 {_years_zh(gaps)} 年数据')
        out.append({'type': 'range_extreme', 'subtype': sub, 'track': track,
                    'period': {'start': valid[0].year, 'end': valid[-1].year, 'at': [p.year for p in at]},
                    'at_edge': edge, 'values': v, 'limits': limits})
    return out


# ---------------------------------------------------------------- 背离

def _divergences(tracks: list[_Track], reg: _Registry) -> list[dict[str, Any]]:
    by_key = {(t.code, t.metric): t for t in tracks}
    out: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for a_m, b_m, label in DIVERGENCE_PAIRS:
        for (code, m), ta in list(by_key.items()):
            if m != a_m or (code, b_m) not in by_key:
                continue
            tb = by_key[(code, b_m)]
            pa = {p.year: p for p in ta.points if p.value is not None}
            pb = {p.year: p for p in tb.points if p.value is not None}
            for y in sorted(set(pa) & set(pb)):
                y0 = y - 1
                if y0 not in pa or y0 not in pb:
                    continue
                sa, sb = _sign(pa[y0].value, pa[y].value), _sign(pb[y0].value, pb[y].value)
                if not sa or not sb or sa == sb:
                    continue
                key = (code, frozenset((a_m, b_m)), y)
                if key in seen:
                    continue
                seen.add(key)
                names = [ta.name]
                v = {
                    'a_prev': reg.pick(pa[y0], ta.unit, f'{ta.name} {y0} 年{ta.zh}', names, ta.metric),
                    'a_curr': reg.pick(pa[y], ta.unit, f'{ta.name} {y} 年{ta.zh}', names, ta.metric),
                    'b_prev': reg.pick(pb[y0], tb.unit, f'{tb.name} {y0} 年{tb.zh}', names, tb.metric),
                    'b_curr': reg.pick(pb[y], tb.unit, f'{tb.name} {y} 年{tb.zh}', names, tb.metric),
                }
                v['a_change'] = _Registry.sub('a_curr', v['a_curr'], 'a_prev', v['a_prev'], ta.unit,
                                              f'{ta.name} {ta.zh} {y0}→{y} 年变化', names, ta.metric)
                v['b_change'] = _Registry.sub('b_curr', v['b_curr'], 'b_prev', v['b_prev'], tb.unit,
                                              f'{tb.name} {tb.zh} {y0}→{y} 年变化', names, tb.metric)
                out.append({'type': 'divergence', 'subtype': f'{a_m}~{b_m}', 'track': ta, 'track_b': tb, 'label': label,
                            'period': {'start': y0, 'end': y},
                            'direction': {'a': 'up' if sa > 0 else 'down', 'b': 'up' if sb > 0 else 'down'},
                            'values': v, 'limits': [LIMIT_ACCOUNTING, '两个指标的口径不同，反向变化本身不说明哪一个更可靠']})
    return out


# ---------------------------------------------------------------- 文本与输出

def _disp(entry: dict, currency: str) -> str:
    from .conclusion import _disp as disp

    return disp(entry['value'], entry['unit'], currency)


def _text(f: dict[str, Any], currency: str) -> str:
    t, v = f['track'], f['values']
    d = lambda k: _disp(v[k], currency)  # noqa: E731
    if f['type'] == 'turning_point':
        p = f['period']
        turn = _years_zh(p['turn'])
        up = f['direction'] == 'up'
        head = (f'{t.name}{t.zh}在 {p["start"]}–{turn} 年{"上升" if f["subtype"] == "peak" else "下降"}，'
                f'{turn} 年为{"高点" if f["subtype"] == "peak" else "低点"} {d("turn")}，'
                f'此后{"连续 " + str(f["after_periods"]) + " 年" if f["after_periods"] > 1 else ""}{"回升" if up else "下降"}，'
                f'{p["end"]} 年为 {d("latest")}，比 {p["turn"][0]} 年{"增加" if up else "减少"} {d("change_after").lstrip("-")}')
        if 'change_after_pct' in v:
            head += f'（{"+" if up else "-"}{d("change_after_pct").lstrip("-")}）'
        return head + '。'
    if f['type'] == 'range_extreme':
        p = f['period']
        word = '最高' if f['subtype'] == 'high' else '最低'
        return f'{p["start"]}–{p["end"]} 年间，{t.name}{t.zh}在 {_years_zh(p["at"])} 年{word}，为 {d("value")}。'
    tb = f['track_b']
    p, dr = f['period'], f['direction']
    zh = {'up': '增加', 'down': '减少'}
    return (f'{p["start"]}→{p["end"]} 年，{t.name}{t.zh}{zh[dr["a"]]} {d("a_change").lstrip("-")}，'
            f'{tb.zh}却{zh[dr["b"]]} {d("b_change").lstrip("-")}（{f["label"]}）。')


def _refs(f: dict[str, Any]) -> list[str]:
    keys = {'turning_point': ['start', 'turn', 'latest', 'change_before', 'change_after', 'change_after_pct'],
            'range_extreme': ['value'],
            'divergence': ['a_change', 'b_change', 'a_curr', 'b_curr']}[f['type']]
    return [f'{f["id"]}:{k}' for k in keys if k in f['values']]


def _priority(f: dict[str, Any]) -> tuple:
    rank = {'turning_point': 0, 'divergence': 1, 'range_extreme': 2}[f['type']]
    return (rank, 0 if f.get('latest') else 1, -(f['period'].get('end') or 0))


def extract_findings(results: list[dict], currency: str = 'CNY') -> list[dict[str, Any]]:
    """从计算结果中提取发现。返回可 JSON 序列化的列表（数值以分数字符串保存）。"""
    reg = _Registry(results, currency)
    tracks = _tracks(results)
    raw: list[dict[str, Any]] = []
    for t in tracks:
        raw += _turning_points(t, reg)
        raw += _extremes(t, reg)
    raw += _divergences(tracks, reg)
    raw.sort(key=_priority)
    out: list[dict[str, Any]] = []
    for i, f in enumerate(raw, 1):
        f['id'] = f'X{i}'
        t = f['track']
        item = {
            'id': f['id'], 'type': f['type'], 'subtype': f['subtype'], 'source': t.src,
            'company': t.code, 'name': t.name, 'metric': t.metric, 'zh_name': t.zh,
            'period': f['period'], 'limits': f['limits'], 'text': _text(f, currency), 'refs': _refs(f),
            'values': {k: _serial(e) for k, e in f['values'].items()},
        }
        for k in ('direction', 'baseline', 'before_periods', 'after_periods', 'continues_to_end', 'latest', 'label', 'at_edge'):
            if k in f:
                item[k] = f[k]
        if f['type'] == 'divergence':
            item['metric_b'] = f['track_b'].metric
            item['zh_name_b'] = f['track_b'].zh
            item['source_b'] = f['track_b'].src
        out.append(item)
    return out


def _serial(e: dict) -> dict:
    return {**{k: v for k, v in e.items() if k != 'value'}, 'fraction': str(e['value'])}


def findings_catalog(findings: list[dict], currency: str = 'CNY') -> dict[str, dict[str, Any]]:
    """把发现中的数值登记成与 ``build_catalog`` 同形的可引用项（编号 ``Xk:名称``）。"""
    from .conclusion import _disp as disp

    cat: dict[str, dict[str, Any]] = {}
    for f in findings:
        for k, e in f['values'].items():
            v = Fraction(e['fraction'])
            cat[f'{f["id"]}:{k}'] = {'value': v, 'unit': e['unit'], 'label': e['label'], 'display': disp(v, e['unit'], currency),
                                     'names': e['names'], 'kind': e['kind'], 'currency': currency,
                                     'years': e['years'], 'metrics': e['metrics'], 'formula': e['formula']}
    return cat


def recompute_values(findings: list[dict], results: list[dict]) -> list[str]:
    """按登记的公式从结果重新计算每个发现数值；返回不一致的编号说明。

    存储层可能重排字段顺序，所以先算直接读取的值，再按依赖关系算差额与变化率。
    """
    errs: list[str] = []
    for f in findings:
        todo = dict(f['values'])
        vals: dict[str, Fraction | None] = {}
        while todo:
            ready = [k for k, e in todo.items()
                     if e['formula']['op'] == 'pick' or all(x in vals for x in e['formula']['args'])]
            if not ready:  # 引用了不存在的值
                for k in todo:
                    errs.append(f'{f["id"]}:{k} 的公式引用了不存在的值')
                break
            for k in ready:
                fm = todo.pop(k)['formula']
                if fm['op'] == 'pick':
                    got = _frac(resolve_path(results, fm['src'], fm['path']))
                else:
                    a, b = (vals.get(x) for x in fm['args'])
                    if a is None or b is None:
                        got = None
                    elif fm['op'] == 'sub':
                        got = a - b
                    else:
                        got = (a - b) / b * 100 if b > 0 else None
                vals[k] = got
                if got is None or got != Fraction(f['values'][k]['fraction']):
                    errs.append(f'{f["id"]}:{k} 重算结果与登记值不一致')
    return errs


def findings_digest(findings: list[dict]) -> str:
    return hashlib.sha256(json.dumps(findings, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def findings_for_model(findings: list[dict]) -> list[dict[str, Any]]:
    return [{'id': f['id'], 'type': f['type'], 'text': f['text'], 'refs': f['refs'], 'limits': f['limits']}
            for f in findings[:MAX_FINDINGS_FOR_MODEL]]


def verify_findings(stored: dict, results: list[dict], currency: str) -> list[str]:
    """复算核对：重新提取发现应与保存的一致，登记的公式应能从结果重算出相同数值。"""
    items = stored.get('items') or []
    errs = recompute_values(items, results)
    again = extract_findings(results, currency)
    if findings_digest(again) != findings_digest(items):
        errs.append('重新提取的发现与保存的不一致')
    return errs
