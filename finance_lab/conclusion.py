"""G1-E 结论层：事实声明逐条核对 + 克制的解读。

事实层
- 程序先从每个结果里整理出“可引用数值清单”（编号如 ``R3:target.value``，附中文标签与显示值）。
- 模型写事实声明时只能引用清单中的编号；程序逐条核对：
  1. 引用存在；
  2. 文本里出现的每个数字（年份除外）都能在所引用的数值中找到，按显示精度一致；
  3. 方向词（高于/低于、上升/下降等）与引用值的大小关系或变化符号一致；
  4. 文本提到的公司确实出现在所引用的结果里；
  5. 不含越界措辞（显著性、因果断言、预测、估值与投资建议）。
- 未通过的声明打回重写，最多重试 2 次；仍失败的删去并记录原因，不进入最终结论。

解读层
- 每条解读必须引用至少一条已核对通过的事实；解读里的数字只能来自所引事实；
  措辞限制更严（禁止“必然”“一定”等确定性表述）。界面上标注为“解读”。

没有模型时，程序按结果生成事实与模板化解读，经同一套核对。
"""
from __future__ import annotations

import json
import re
from fractions import Fraction
from typing import Any

from .dictionary import get_metric
from .llm_client import LLMClient, LLMServiceError

CONCLUSION_VERSION = 'g1e-conclusion-v1'
WRITER_PROMPT_VERSION = 'g1e-writer-v1'
MAX_REWRITES = 2

# ---------------------------------------------------------------- 措辞

DISALLOWED_FACT = (
    '显著', 'p<', 'p <', 'p值小于', '统计上', '导致', '引起', '因果', '证明', '因为', '所以', '由于',
    '预计', '预测', '将会', '未来将', '有望', '明年', '后市', '估值', '低估', '高估', '目标价', '买入', '卖出',
    '增持', '减持', '推荐', '值得投资', '投资建议', '必然', '一定会',
)
DISALLOWED_INTERP = DISALLOWED_FACT + ('一定', '肯定', '毫无疑问', '绝对', '必将', '注定')

UP_WORDS = ('上升', '增长', '提高', '提升', '改善', '增加', '扩大', '走高', '回升', '上涨')
DOWN_WORDS = ('下降', '减少', '降低', '下滑', '恶化', '收窄', '走低', '回落', '下跌', '缩小')
HIGHER_WORDS = ('高于', '超过', '大于', '领先', '优于', '多于', '强于')
LOWER_WORDS = ('低于', '少于', '小于', '落后', '弱于', '不及', '逊于')


def wording_hits(text: str, words: tuple[str, ...]) -> list[str]:
    low = (text or '').lower()
    return [w for w in words if w.lower() in low]


# ---------------------------------------------------------------- 可引用数值

def _frac(v: Any) -> Fraction | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, dict):
        if v.get('fraction'):
            return Fraction(v['fraction'])
        if isinstance(v.get('value'), (int, float)):
            return Fraction(str(v['value']))
        return None
    if isinstance(v, int):
        return Fraction(v)
    if isinstance(v, float):
        return Fraction(str(v))
    if isinstance(v, str) and re.fullmatch(r'-?\d+/\d+', v):
        return Fraction(v)
    return None


def _disp(v: Fraction, unit: str, currency: str) -> str:
    if unit in ('%',):
        return f'{float(v):.2f}%'
    if unit in ('percentage_point', 'pp'):
        return f'{float(v):.2f} 个百分点'
    if unit == '元':
        cur = '美元' if currency == 'USD' else '元'
        if abs(v) >= 10**8:
            return f'{float(v) / 1e8:,.2f} 亿{cur}'
        if abs(v) >= 10**4:
            return f'{float(v) / 1e4:,.2f} 万{cur}'
        return f'{float(v):,.0f} {cur}'
    if unit == 'int':
        return str(int(v))
    if unit == '天':
        return f'{float(v):.1f} 天'
    return f'{float(v):.4g}'


def _dunit(unit: str) -> str:
    return 'percentage_point' if unit in ('%', 'percentage_point') else unit


def build_catalog(results: list[dict], currency: str = 'CNY') -> dict[str, dict[str, Any]]:
    """把各结果中的关键数值整理成可引用清单：编号 → {value(Fraction), unit, label, display, names}。"""
    cat: dict[str, dict[str, Any]] = {}

    def put(rid: str, path: str, raw: Any, unit: str, label: str, names: list[str] | None = None, kind: str = 'level') -> None:
        v = _frac(raw)
        if v is None:
            return
        cat[f'{rid}:{path}'] = {'value': v, 'unit': unit, 'label': label, 'display': _disp(v, unit, currency),
                                'names': names or [], 'kind': kind}

    for r in results:
        rid, op, o = r['result_id'], r['op'], r['output']
        if op == 'peer_set':
            put(rid, 'n', o['n'], 'int', f'{o["year"]} 年比较对象家数')
        elif op == 'series':
            for i, m in enumerate(o['metrics']):
                for j, p in enumerate(m['points']):
                    lab = f'{o["name"]} {p["year"]} 年{m["zh_name"]}'
                    put(rid, f'metrics[{i}].points[{j}].value', p['value'], m['unit'], lab, [o['name']])
                    if p.get('delta_from_prev'):
                        put(rid, f'metrics[{i}].points[{j}].delta_from_prev', p['delta_from_prev'], _dunit(m['unit']),
                            f'{o["name"]} {m["zh_name"]} {p.get("prev_year")}→{p["year"]} 年变化', [o['name']], 'change')
        elif op == 'cross_section':
            base = f'{o["year"]} 年{o["zh_name"]}同业'
            for k, zh in (('median', '中位数'), ('q1', '下四分位'), ('q3', '上四分位'), ('min', '最小值'), ('max', '最大值')):
                put(rid, f'stats.{k}', (o.get('stats') or {}).get(k), o['unit'], f'{base}{zh}')
            put(rid, 'n', o['n'], 'int', f'{base}有效样本家数')
            t = o.get('target') or {}
            if t.get('available'):
                nm = [t['name']]
                put(rid, 'target.value', t['value'], o['unit'], f'{t["name"]} {o["year"]} 年{o["zh_name"]}', nm)
                put(rid, 'target.rank', t['rank'], 'int', f'{t["name"]}{o["zh_name"]}排名（{"从低到高" if o["order"] == "asc" else "从高到低"}）', nm)
                put(rid, 'target.percentile', t['percentile'], 'pp_plain', f'{t["name"]}{o["zh_name"]}分位（0–100）', nm)
                put(rid, 'target.diff_vs_median', t['diff_vs_median'], _dunit(o['unit']), f'{t["name"]}与中位数之差', nm, 'diff')
            for idx in list(range(min(3, len(o['members'])))) + list(range(max(3, len(o['members']) - 2), len(o['members']))):
                m = o['members'][idx]
                put(rid, f'members[{idx}].value', m['value'], o['unit'], f'{m["name"]} {o["year"]} 年{o["zh_name"]}（第 {m["rank"]} 名）', [m['name']])
        elif op == 'trend':
            nm = [o['name']]
            lab = f'{o["name"]} {o["zh_name"]} {o["start_year"]}→{o["end_year"]}'
            put(rid, 'start', o.get('start'), o['unit'], f'{o["name"]} {o["start_year"]} 年{o["zh_name"]}', nm)
            put(rid, 'end', o.get('end'), o['unit'], f'{o["name"]} {o["end_year"]} 年{o["zh_name"]}', nm)
            put(rid, 'change', o.get('change'), _dunit(o['unit']), f'{lab}变化', nm, 'change')
            put(rid, 'change_rate_pct', o.get('change_rate_pct'), '%', f'{lab}变化率', nm, 'change')
            if o.get('cagr_pct_approx') is not None:
                put(rid, 'cagr_pct_approx', o['cagr_pct_approx'], '%', f'{lab}年复合增速（近似）', nm, 'change')
        elif op == 'decompose' and o.get('available'):
            nm = [o['name']]
            if o['kind'] == 'dupont':
                put(rid, 'roe_base', o['roe_base'], '%', f'{o["name"]} {o["base_year"]} 年 ROE', nm)
                put(rid, 'roe_curr', o['roe_curr'], '%', f'{o["name"]} {o["year"]} 年 ROE', nm)
                put(rid, 'delta_roe', o['delta_roe'], 'percentage_point', f'{o["name"]} ROE {o["base_year"]}→{o["year"]} 变化', nm, 'change')
                labels = {'net_profit_margin_parent': '归母净利率', 'asset_turnover': '总资产周转率', 'equity_multiplier': '权益乘数'}
                for k, v in o['contributions_fraction'].items():
                    put(rid, f'contributions.{k}', v, 'percentage_point', f'{labels.get(k, k)}对 ROE 变化的贡献', nm, 'change')
            elif o['kind'] == 'profit':
                for k, zh, unit, kind in (('profit_base', f'{o["base_year"]} 年净利润', '元', 'level'),
                                          ('profit_curr', f'{o["year"]} 年净利润', '元', 'level'),
                                          ('profit_change', '净利润变化', '元', 'change'),
                                          ('revenue_effect', '营收变化的贡献', '元', 'change'),
                                          ('margin_effect', '净利率变化的贡献', '元', 'change'),
                                          ('net_margin_base_pct', f'{o["base_year"]} 年净利率', '%', 'level'),
                                          ('net_margin_curr_pct', f'{o["year"]} 年净利率', '%', 'level')):
                    put(rid, k, o.get(k), unit, f'{o["name"]} {zh}', nm, kind)
            else:
                for i, it in enumerate(o['items']):
                    put(rid, f'items[{i}].share_of_revenue_pct', it.get('share_of_revenue_pct'), '%',
                        f'{o["name"]} {o["year"]} 年{it["zh_name"]}占营收比', nm)
        elif op == 'screen':
            put(rid, 'eligible_n', o['eligible_n'], 'int', f'{o["year"]} 年参与筛选家数')
            put(rid, 'matched_n', o['matched_n'], 'int', f'{o["year"]} 年入选家数')
            for i, m in enumerate(o['matched'][:10]):
                for mid, v in m['values'].items():
                    put(rid, f'matched[{i}].values.{mid}', v, get_metric(mid)['unit'], f'{m["name"]} {get_metric(mid)["zh_name"]}', [m['name']])
        elif op == 'group_compare':
            for i, g in enumerate(o['groups']):
                gl = '符合条件组' if g['in_group'] else '其余公司'
                put(rid, f'groups[{i}].n', g['n'], 'int', f'{gl}家数')
                put(rid, f'groups[{i}].event_count', g['event_count'], 'int', f'{gl}发生事件家数')
                put(rid, f'groups[{i}].rate', _frac(g.get('rate')) * 100 if g.get('rate') else None, '%', f'{gl}事件比例')
                put(rid, f'groups[{i}].mean_change', g.get('mean_change'), _dunit(get_metric(o['outcome']['metric'])['unit']),
                    f'{gl}平均变化', kind='change')
            put(rid, 'diff_pp', o.get('diff_pp'), 'percentage_point', '两组事件比例之差', kind='diff')
            put(rid, 'diff', o.get('diff'), _dunit(get_metric(o['outcome']['metric'])['unit']), '两组平均变化之差', kind='diff')
            put(rid, 'test.p_value', o['test'].get('p_value'), 'plain', '检验 p 值')
        elif op == 'diff_results':
            for i, it in enumerate(o['items']):
                put(rid, f'items[{i}].delta', it.get('delta'), 'plain', f'{o["target"]} 相对 {o["base"]}：{it["label"]}', kind='diff')
    return cat


def catalog_for_model(cat: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    return [{'ref': k, 'label': v['label'], 'display': v['display']} for k, v in cat.items()]


# ---------------------------------------------------------------- 数字核对

_NUM_RE = re.compile(
    r'(?<![A-Za-z\d.])(-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)\s*(万亿|亿|万)?\s*(?:美元|元)?\s*(%|个百分点|倍|天|位|家|名|年)?'
)


def extract_numbers(text: str) -> list[dict[str, Any]]:
    out = []
    for m in _NUM_RE.finditer(text or ''):
        raw, scale_word, unit = m.group(1), m.group(2), m.group(3)
        digits = raw.replace(',', '')
        if unit == '年' or (re.fullmatch(r'(19|20)\d{2}', digits) and not scale_word and unit not in ('%', '个百分点', '倍', '天', '家')):
            continue  # 年份
        dec = len(digits.split('.')[1]) if '.' in digits else 0
        scale = {'万亿': 10**12, '亿': 10**8, '万': 10**4}.get(scale_word or '', 1)
        out.append({'raw': m.group(0).strip(), 'value': Fraction(digits) * scale,
                    'tol': Fraction(1, 2) * Fraction(1, 10**dec) * scale, 'unit': unit or ''})
    return out


def _matches(num: dict[str, Any], values: list[Fraction]) -> bool:
    for v in values:
        for cand in (v, -v, v * 100):
            if abs(num['value'] - cand) <= num['tol'] + Fraction(1, 10**9):
                return True
    return False


# ---------------------------------------------------------------- 声明核对

def verify_fact(fact: Any, cat: dict[str, dict[str, Any]], results: list[dict], company_names: list[str]) -> dict[str, Any]:
    """核对一条事实声明；返回 {ok, errors[], numbers_checked}。"""
    errs: list[str] = []
    if not isinstance(fact, dict) or not isinstance(fact.get('text'), str) or not fact['text'].strip():
        return {'ok': False, 'errors': ['声明缺少文本']}
    text = fact['text']
    refs = fact.get('refs')
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
        return {'ok': False, 'errors': ['声明必须引用至少一个结果数值（refs）']}
    bad = [r for r in refs if r not in cat]
    if bad:
        errs.append(f'引用不存在：{"、".join(bad)}')
    hits = wording_hits(text, DISALLOWED_FACT)
    if hits:
        errs.append(f'含禁止措辞：{"、".join(hits)}')
    vals = [cat[r]['value'] for r in refs if r in cat]
    nums = extract_numbers(text)
    unmatched = [n['raw'] for n in nums if not _matches(n, vals)]
    if unmatched:
        errs.append(f'数字与引用结果不一致或无出处：{"、".join(unmatched)}')
    # 方向词
    cmp_ = fact.get('compare')
    up, down = wording_hits(text, UP_WORDS), wording_hits(text, DOWN_WORDS)
    hi, lo = wording_hits(text, HIGHER_WORDS), wording_hits(text, LOWER_WORDS)
    rel = None
    if cmp_ is not None:
        if not (isinstance(cmp_, dict) and cmp_.get('left') in cat and cmp_.get('right') in cat):
            errs.append('compare 必须给出 left、right 两个已引用的数值编号')
        else:
            a, b = cat[cmp_['left']]['value'], cat[cmp_['right']]['value']
            rel = 'gt' if a > b else 'lt' if a < b else 'eq'
            if cmp_['left'] not in refs or cmp_['right'] not in refs:
                errs.append('compare 中的数值必须同时出现在 refs 中')
    signs = {('gt' if cat[r]['value'] > 0 else 'lt' if cat[r]['value'] < 0 else 'eq') for r in refs
             if r in cat and cat[r]['kind'] in ('change', 'diff')}
    if (hi and not lo) or (lo and not hi):
        want = 'gt' if hi else 'lt'
        ok_dir = rel == want or (rel is None and signs == {want})
        if not ok_dir:
            errs.append(f'比较措辞“{(hi or lo)[0]}”与引用数值的大小关系不一致' if rel or signs else
                        f'使用了比较措辞“{(hi or lo)[0]}”，但没有给出 compare 或差值引用')
    if (up and not down) or (down and not up):
        want = 'gt' if up else 'lt'
        ok_dir = rel == want or (rel is None and want in signs and len(signs) == 1)
        if not ok_dir:
            errs.append(f'变化措辞“{(up or down)[0]}”与引用数值的变化方向不一致' if rel or signs else
                        f'使用了变化措辞“{(up or down)[0]}”，但没有给出 compare 或变化值引用')
    # 提到的公司必须是所引用数值的主体（不能借用同业名单里的其他公司）
    ref_names = ' '.join(n for r in refs if r in cat for n in cat[r]['names'])
    seen_spans: list[tuple[int, int]] = []
    for nm in company_names:  # 长名优先，避免“特斯拉（Tesla）”与“特斯拉”重复报错
        pos = text.find(nm)
        if not nm or pos < 0 or any(a <= pos < b for a, b in seen_spans):
            continue
        seen_spans.append((pos, pos + len(nm)))
        if nm not in ref_names:
            errs.append(f'提到的公司“{nm}”不在所引用的结果中（需引用该公司的数值）')
    return {'ok': not errs, 'errors': errs, 'numbers_checked': len(nums)}


def verify_interpretation(item: Any, facts_ok: dict[str, dict], cat: dict[str, dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(item, dict) or not isinstance(item.get('text'), str) or not item['text'].strip():
        return {'ok': False, 'errors': ['解读缺少文本']}
    based = item.get('based_on')
    errs: list[str] = []
    if not isinstance(based, list) or not based:
        return {'ok': False, 'errors': ['解读必须引用至少一条已核对的事实（based_on）']}
    missing = [b for b in based if b not in facts_ok]
    if missing:
        errs.append(f'引用的事实不存在或未通过核对：{"、".join(map(str, missing))}')
    hits = wording_hits(item['text'], DISALLOWED_INTERP)
    if hits:
        errs.append(f'含禁止措辞：{"、".join(hits)}')
    vals = [cat[r]['value'] for b in based if b in facts_ok for r in facts_ok[b]['refs'] if r in cat]
    unmatched = [n['raw'] for n in extract_numbers(item['text']) if not _matches(n, vals)]
    if unmatched:
        errs.append(f'解读中的数字不在所引事实中：{"、".join(unmatched)}')
    return {'ok': not errs, 'errors': errs}


def verify_plain(item: Any, facts_ok: dict[str, dict], interps_ok: dict[str, dict], cat: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """大白话总结：可以口语化，但只能依据已核对的事实或解读，数字只能来自所依据的事实。"""
    if not isinstance(item, dict) or not isinstance(item.get('text'), str) or not item['text'].strip():
        return {'ok': False, 'errors': ['大白话缺少文本']}
    text = item['text']
    errs: list[str] = []
    if len(text) > 240:
        errs.append('大白话过长（不超过 240 字）')
    based = item.get('based_on')
    if not isinstance(based, list) or not based:
        return {'ok': False, 'errors': ['大白话必须注明依据（based_on，事实或解读编号）']}
    bad = [b for b in based if b not in facts_ok and b not in interps_ok]
    if bad:
        errs.append(f'依据不存在或未通过核对：{"、".join(map(str, bad))}')
    hits = wording_hits(text, DISALLOWED_INTERP)
    if hits:
        errs.append(f'含禁止措辞：{"、".join(hits)}')
    fact_ids = {b for b in based if b in facts_ok}
    for b in based:
        if b in interps_ok:
            fact_ids |= {x for x in interps_ok[b].get('based_on') or [] if x in facts_ok}
    vals = [cat[r]['value'] for f in fact_ids for r in facts_ok[f]['refs'] if r in cat]
    unmatched = [n['raw'] for n in extract_numbers(text) if not _matches(n, vals)]
    if unmatched:
        errs.append(f'大白话中的数字不在所依据的事实中：{"、".join(unmatched)}')
    return {'ok': not errs, 'errors': errs}


# ---------------------------------------------------------------- 程序生成（无模型时）

def rule_draft(record: dict, cat: dict[str, dict[str, Any]]) -> dict[str, Any]:
    facts: list[dict[str, Any]] = []
    interps: list[dict[str, Any]] = []
    for r in record.get('results') or []:
        rid, op, o = r['result_id'], r['op'], r['output']
        if op == 'cross_section' and (o.get('target') or {}).get('available'):
            t = o['target']
            med = f'{rid}:stats.median'
            fid = f'F{len(facts) + 1}'
            rel = '高于' if Fraction(t['diff_vs_median']['fraction']) > 0 else '低于' if Fraction(t['diff_vs_median']['fraction']) < 0 else '等于'
            facts.append({'id': fid, 'text': f'{t["name"]} {o["year"]} 年{o["zh_name"]}为 {cat[f"{rid}:target.value"]["display"]}，'
                                             f'{rel}同业中位数 {cat[med]["display"]}，在 {o["n"]} 家中排第 {t["rank"]} 位'
                                             f'（{"从低到高" if o["order"] == "asc" else "从高到低"}）。',
                          'refs': [f'{rid}:target.value', med, f'{rid}:n', f'{rid}:target.rank'],
                          **({'compare': {'left': f'{rid}:target.value', 'right': med}} if rel != '等于' else {})})
            pct = Fraction(t['percentile']['fraction'])
            from . import semantics as _sem
            better_high = _sem.direction_of(o['metric_id']) == _sem.HIGHER
            better_low = _sem.direction_of(o['metric_id']) == _sem.LOWER
            pos = '数值最高的四分之一' if pct >= 75 else '数值最低的四分之一' if pct <= 25 else '中间一半'
            word = ''
            if better_high:
                word = '，属于同业较好水平' if pct >= 75 else '，在同业中偏弱' if pct <= 25 else ''
            elif better_low:
                word = '，属于同业较好水平' if pct <= 25 else '，在同业中偏弱' if pct >= 75 else ''
            interps.append({'id': f'I{len(interps) + 1}', 'based_on': [fid],
                            'text': f'{t["name"]}的{o["zh_name"]}处于同业{pos}{word}。'})
        elif op == 'trend' and o.get('change'):
            fid = f'F{len(facts) + 1}'
            ch = Fraction(o['change']['fraction'])
            verb = '上升' if ch > 0 else '下降' if ch < 0 else '持平'
            facts.append({'id': fid, 'text': f'{o["name"]}{o["zh_name"]}从 {o["start_year"]} 年的 {cat[f"{rid}:start"]["display"]}'
                                             f'{verb}到 {o["end_year"]} 年的 {cat[f"{rid}:end"]["display"]}。',
                          'refs': [f'{rid}:start', f'{rid}:end', f'{rid}:change']})
            if o.get('pattern') in ('持续上升', '持续下降'):
                interps.append({'id': f'I{len(interps) + 1}', 'based_on': [fid], 'text': f'区间内逐年{o["pattern"][2:]}，走势方向一致。'})
        elif op == 'series':
            for i, m in enumerate(o['metrics']):
                pts = [(j, p) for j, p in enumerate(m['points']) if p['value'] is not None]
                if len(pts) >= 2:
                    (j0, p0), (j1, p1) = pts[0], pts[-1]
                    a, b = f'{rid}:metrics[{i}].points[{j1}].value', f'{rid}:metrics[{i}].points[{j0}].value'
                    v1, v0 = cat[a]['value'], cat[b]['value']
                    verb = '上升' if v1 > v0 else '下降' if v1 < v0 else '持平'
                    facts.append({'id': f'F{len(facts) + 1}', 'refs': [b, a], **({'compare': {'left': a, 'right': b}} if verb != '持平' else {}),
                                  'text': f'{o["name"]}{m["zh_name"]}从 {p0["year"]} 年的 {cat[b]["display"]}{verb}到 {p1["year"]} 年的 {cat[a]["display"]}。'})
                elif len(pts) == 1:
                    j, p = pts[0]
                    ref = f'{rid}:metrics[{i}].points[{j}].value'
                    facts.append({'id': f'F{len(facts) + 1}', 'refs': [ref], 'text': f'{o["name"]} {p["year"]} 年{m["zh_name"]}为 {cat[ref]["display"]}。'})
        elif op == 'decompose' and o.get('available') and o['kind'] == 'dupont':
            fid = f'F{len(facts) + 1}'
            labels = {'net_profit_margin_parent': '归母净利率', 'asset_turnover': '总资产周转率', 'equity_multiplier': '权益乘数'}
            contrib = {k: Fraction(v) for k, v in o['contributions_fraction'].items()}
            top = max(contrib, key=lambda k: abs(contrib[k]))
            facts.append({'id': fid, 'refs': [f'{rid}:roe_base', f'{rid}:roe_curr', f'{rid}:contributions.{top}'],
                          'text': f'{o["name"]} ROE 从 {o["base_year"]} 年的 {cat[f"{rid}:roe_base"]["display"]}变为 {o["year"]} 年的 '
                                  f'{cat[f"{rid}:roe_curr"]["display"]}，其中{labels[top]}的贡献为 {cat[f"{rid}:contributions.{top}"]["display"]}。'})
            if not o.get('order_sensitive'):
                interps.append({'id': f'I{len(interps) + 1}', 'based_on': [fid], 'text': f'按连环替代拆解，ROE 的变化主要来自{labels[top]}。'})
        elif op == 'decompose' and o.get('available') and o['kind'] == 'profit':
            fid = f'F{len(facts) + 1}'
            facts.append({'id': fid, 'refs': [f'{rid}:profit_change', f'{rid}:revenue_effect', f'{rid}:margin_effect'],
                          'text': f'{o["name"]}净利润 {o["base_year"]}→{o["year"]} 年变化 {cat[f"{rid}:profit_change"]["display"]}，'
                                  f'其中营收变化贡献 {cat[f"{rid}:revenue_effect"]["display"]}，净利率变化贡献 {cat[f"{rid}:margin_effect"]["display"]}。'})
            big = 'revenue_effect' if abs(cat[f'{rid}:revenue_effect']['value']) >= abs(cat[f'{rid}:margin_effect']['value']) else 'margin_effect'
            interps.append({'id': f'I{len(interps) + 1}', 'based_on': [fid],
                            'text': f'净利润的变化更多来自{"营收规模变化" if big == "revenue_effect" else "净利率变化"}。'})
        elif op == 'screen':
            names = '、'.join(m['name'] for m in o['matched'][:8])
            name_refs = [f'{rid}:matched[{i}].values.{next(iter(m["values"]))}' for i, m in enumerate(o['matched'][:8]) if m['values']]
            facts.append({'id': f'F{len(facts) + 1}', 'refs': [f'{rid}:eligible_n', f'{rid}:matched_n', *name_refs],
                          'text': f'{o["year"]} 年 {o["eligible_n"]} 家参与筛选，{o["matched_n"]} 家满足全部条件' + (f'：{names}。' if names else '。')})
        elif op == 'group_compare':
            g0, g1 = o['groups']
            facts.append({'id': f'F{len(facts) + 1}', 'refs': [f'{rid}:groups[0].n', f'{rid}:groups[0].event_count', f'{rid}:groups[1].n', f'{rid}:groups[1].event_count'],
                          'text': f'符合条件的 {g0["n"]} 家中 {g0["event_count"]} 家发生该事件，其余 {g1["n"]} 家中 {g1["event_count"]} 家发生。'})
    takeaway = None
    if interps:
        takeaway = {'text': '简单说：' + '；'.join(i['text'].rstrip('。') for i in interps[:3]) + '。',
                    'based_on': [i['id'] for i in interps[:3]]}
    return {'facts': facts, 'interpretations': interps, 'answers': [], 'plain': {}, 'takeaway': takeaway}


# ---------------------------------------------------------------- 模型撰写

_WRITER_SYSTEM = """你是财报研究助手的结论撰写模块。你只能根据程序给出的“可引用数值清单”写结论，不能计算新的数字。
只输出一个 JSON 对象：
{"answers": [{"sub_question": "Q1", "facts": ["F1", "F2"], "interpretations": ["I1"], "plain": {"text": "大白话", "based_on": ["F1", "I1"]}}],
 "takeaway": {"text": "一句话总结", "based_on": ["I1"]},
 "facts": [{"id": "F1", "text": "事实陈述", "refs": ["R3:target.value", "R3:stats.median"],
            "compare": {"left": "R3:target.value", "right": "R3:stats.median"}}],
 "interpretations": [{"id": "I1", "text": "基于事实的克制归纳", "based_on": ["F1"]}]}
规则：
1. 事实里出现的每个数字都必须来自 refs 所列编号的 display 值（可按显示精度原样写），年份除外；不要四舍五入成别的位数，不要自己相加相减。
2. 写“高于/低于/超过/落后”等比较时必须给出 compare（left 是被描述的对象，right 是参照）；写“上升/下降/增长/减少”时，要么给 compare（left 为后一期，right 为前一期），要么引用变化值（如 change、delta、contributions）。
3. 提到的公司必须出现在所引用的结果中。
4. 禁止：显著性措辞、因果断言（导致、引起、因为……所以）、预测（预计、将会、有望）、估值与投资建议（低估、买入、值得投资）。
5. 解读必须基于至少一条事实（based_on），可以做“处于行业上游”“主要来自净利率变化”这类归纳，不能出现事实之外的数字，不能用“一定”“必然”。
5b. 每个子问题再写一段“大白话”（answers[].plain = {"text": ..., "based_on": [事实或解读编号]}），给没有财务背景的人看：用日常语言讲清楚“这说明什么、该怎么理解”，可以打比方、可以说“这意味着”“换句话说”，不超过 120 字；只能复述所依据事实里的数字，不能预测、不能给投资建议。
5c. 最后写一句整体的“一句话总结”（takeaway = {"text": ..., "based_on": [...]}），同样的约束。
6. 事实总数不超过 20 条，挑最能回答问题的写；同一公司多年的数值可以合并成一条。每个子问题至少给一条事实；结果不足以回答的子问题，在 answers 中给出空 facts，程序会写入局限说明。
7. 如果收到 rejected（上轮未通过核对的声明及原因），请改写这些声明，或删去无法支持的声明。"""


def _clean_items(items: Any, prefix: str) -> list[dict[str, Any]]:
    out = []
    if not isinstance(items, list):
        return out
    for i, it in enumerate(items):
        if isinstance(it, dict):
            it = dict(it)
            it['id'] = str(it.get('id') or f'{prefix}{i + 1}')
            out.append(it)
    return out


def write_conclusion(record: dict, client: LLMClient | None, company_names: list[str]) -> dict[str, Any]:
    """生成并核对结论。模型不可用或调用失败时退回程序生成的事实与解读。"""
    results = record.get('results') or []
    currency = record.get('currency') or 'CNY'
    cat = build_catalog(results, currency)
    out: dict[str, Any] = {'version': CONCLUSION_VERSION, 'source': 'rule', 'attempts': [], 'dropped': [],
                           'facts': [], 'interpretations': [], 'answers': [], 'model_calls': []}
    draft: dict[str, Any] | None = None
    rejected: list[dict[str, Any]] = []
    if client is not None and results:
        payload = {
            'question': record['question'],
            'sub_questions': record.get('sub_questions') or [],
            'results': [{'result_id': r['result_id'], 'summary': (r.get('summary') or [])[:3]} for r in results],
            'citable_values': catalog_for_model(cat),
            'limitations': [l['text'] for l in record.get('limitations') or [] if not l.get('addressed')],
        }
        kept_f: dict[str, dict] = {}
        kept_i: dict[str, dict] = {}
        kept_p: dict[str, dict] = {}
        kept_t: dict[str, Any] | None = None
        for attempt in range(MAX_REWRITES + 1):
            if attempt:
                payload['rejected'] = rejected
                payload['accepted_fact_ids'] = sorted(kept_f)
            resp = None
            for tries in range(2):  # 结论较长，放宽超时；临时网络错误重试一次
                try:
                    resp = client.complete_json(_WRITER_SYSTEM, payload, prompt_version=WRITER_PROMPT_VERSION, timeout_s=120)
                    break
                except LLMServiceError as exc:
                    out['model_error'] = str(exc)
                    if exc.code not in ('http_error', 'timeout') or tries:
                        break
            if resp is None:
                break
            out.pop('model_error', None)
            out['model_calls'].append({'prompt_version': WRITER_PROMPT_VERSION, 'model': resp['meta'].get('model'),
                                       'latency_ms': resp['meta'].get('latency_ms'), 'raw_text': resp['meta'].get('raw_text')})
            parsed = resp['parsed']
            facts = _clean_items(parsed.get('facts'), 'F')
            interps = _clean_items(parsed.get('interpretations'), 'I')
            rejected = []
            for f in facts:
                chk = verify_fact(f, cat, results, company_names)
                if chk['ok']:
                    kept_f[f['id']] = {k: f[k] for k in ('id', 'text', 'refs', 'compare') if k in f}
                else:
                    rejected.append({'id': f['id'], 'text': f.get('text'), 'errors': chk['errors'], 'layer': 'fact'})
            for it in interps:
                chk = verify_interpretation(it, kept_f, cat)
                if chk['ok']:
                    kept_i[it['id']] = {k: it[k] for k in ('id', 'text', 'based_on')}
                else:
                    rejected.append({'id': it['id'], 'text': it.get('text'), 'errors': chk['errors'], 'layer': 'interpretation'})
            plains: dict[str, dict] = {}
            for a in parsed.get('answers') or []:
                if isinstance(a, dict) and isinstance(a.get('plain'), dict):
                    chk = verify_plain(a['plain'], kept_f, kept_i, cat)
                    sq = str(a.get('sub_question') or '')
                    if chk['ok']:
                        plains[sq] = {'text': a['plain']['text'], 'based_on': a['plain']['based_on']}
                    else:
                        rejected.append({'id': f'P:{sq}', 'text': a['plain'].get('text'), 'errors': chk['errors'], 'layer': 'plain'})
            if plains:
                kept_p.update(plains)
            tk = parsed.get('takeaway')
            if isinstance(tk, dict):
                chk = verify_plain(tk, kept_f, kept_i, cat)
                if chk['ok']:
                    kept_t = {'text': tk['text'], 'based_on': tk['based_on']}
                else:
                    rejected.append({'id': 'TAKEAWAY', 'text': tk.get('text'), 'errors': chk['errors'], 'layer': 'plain'})
            out['attempts'].append({'attempt': attempt + 1, 'facts': len(facts), 'interpretations': len(interps),
                                    'rejected': [{'id': r['id'], 'errors': r['errors']} for r in rejected]})
            if isinstance(parsed.get('answers'), list):
                out['answers'] = [a for a in parsed['answers'] if isinstance(a, dict)]
            if not rejected:
                break
        if kept_f:
            draft = {'facts': list(kept_f.values()), 'interpretations': list(kept_i.values()), 'plain': kept_p, 'takeaway': kept_t}
            out['source'] = 'model'
            out['dropped'] = rejected
    if draft is None:
        draft = rule_draft(record, cat)
        draft['facts'] = [f for f in draft['facts'] if verify_fact(f, cat, results, company_names)['ok']]
        ok_ids = {f['id']: f for f in draft['facts']}
        draft['interpretations'] = [i for i in draft['interpretations'] if verify_interpretation(i, ok_ids, cat)['ok']]
        ok_i = {i['id']: i for i in draft['interpretations']}
        if draft.get('takeaway') and not verify_plain(draft['takeaway'], ok_ids, ok_i, cat)['ok']:
            draft['takeaway'] = None
        out['answers'] = []
    out['facts'] = draft['facts']
    out['interpretations'] = draft['interpretations']
    out['plain'] = draft.get('plain') or {}
    out['takeaway'] = draft.get('takeaway')
    # 答案只保留已核对通过的事实与解读编号
    fids, iids = {f['id'] for f in out['facts']}, {i['id'] for i in out['interpretations']}
    out['answers'] = [{'sub_question': str(a.get('sub_question') or ''),
                       'facts': [x for x in a.get('facts') or [] if x in fids],
                       'interpretations': [x for x in a.get('interpretations') or [] if x in iids],
                       **({'plain': out['plain'][str(a.get('sub_question') or '')]} if str(a.get('sub_question') or '') in out['plain'] else {})}
                      for a in out['answers']]
    for f in out['facts']:
        f['values'] = {r: cat[r]['display'] for r in f['refs'] if r in cat}
    return out


def reverify_conclusion(conclusion: dict, record: dict, company_names: list[str]) -> list[dict[str, Any]]:
    """复算时重新核对最终结论中的每条事实与解读。"""
    cat = build_catalog(record.get('results') or [], record.get('currency') or 'CNY')
    errs = []
    ok_facts = {}
    for f in conclusion.get('facts') or []:
        chk = verify_fact(f, cat, record.get('results') or [], company_names)
        if not chk['ok']:
            errs.append({'id': f.get('id'), 'errors': chk['errors']})
        else:
            ok_facts[f['id']] = f
            disp = {r: cat[r]['display'] for r in f['refs'] if r in cat}
            if f.get('values') and f['values'] != disp:
                errs.append({'id': f.get('id'), 'errors': ['引用数值的显示值与重算不一致']})
    ok_interps = {}
    for it in conclusion.get('interpretations') or []:
        chk = verify_interpretation(it, ok_facts, cat)
        if not chk['ok']:
            errs.append({'id': it.get('id'), 'errors': chk['errors']})
        else:
            ok_interps[it['id']] = it
    for sq, pl in (conclusion.get('plain') or {}).items():
        chk = verify_plain(pl, ok_facts, ok_interps, cat)
        if not chk['ok']:
            errs.append({'id': f'P:{sq}', 'errors': chk['errors']})
    if conclusion.get('takeaway'):
        chk = verify_plain(conclusion['takeaway'], ok_facts, ok_interps, cat)
        if not chk['ok']:
            errs.append({'id': 'TAKEAWAY', 'errors': chk['errors']})
    return errs
