"""G1-D 研究循环 + G1-F 问题理解。

流程：
1. 问题理解：越界请求先拦截；规则解析给出置信度，只有完全明确的已验证问法走快速通道，
   其余交给模型拆成子问题与初步操作计划；模型不可用时规则通道仍能处理已验证问法。
2. 计划展示给用户确认（默认）；也可以授权一个预算后自动研究。
3. 执行与审视：每轮执行后模型读到结果摘要与充分性信号，决定补参照、往下拆、请求澄清或结束。
4. 硬约束由程序负责：调用预算（模型调用与操作步数分开计）、相同操作去重、审视轮数上限、
   前视检查（操作层校验）、每个动作必须写理由。
5. 兜底：出现“只有一个时间点”等信号时，程序自动补往年和同业参照；补不了的写进局限说明。
   局限说明由程序根据信号生成，不交给模型。

所有数字都由操作层计算并带结果编号；模型只决定算什么。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from fractions import Fraction
from typing import Any

from . import semantics as _sem
from .dictionary import INDICATOR_DICTIONARY, canonical_metric_id, get_metric
from .intent import _detect_out_of_bounds, _normalize_text, interpret_question
from .llm_client import LLMClient, LLMServiceError
from .ops import OP_SPECS, OPS_VERSION, OpsValidationError, Panel, op_catalog, run_program, validate_program
from .ops.compile import compile_task_plan

RESEARCH_VERSION = 'g1d-research-v1'
PLANNER_PROMPT_VERSION = 'g1d-planner-v1'
REVIEWER_PROMPT_VERSION = 'g1d-reviewer-v1'
DEFAULT_BUDGET = {'model_calls': 4, 'op_steps': 20, 'review_rounds': 3}
BUDGET_LIMITS = {'model_calls': (1, 10), 'op_steps': (4, 24), 'review_rounds': (0, 5)}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def normalize_budget(budget: dict | None) -> dict[str, int]:
    out = dict(DEFAULT_BUDGET)
    for k, (lo, hi) in BUDGET_LIMITS.items():
        if budget and k in budget:
            v = budget[k]
            if type(v) is not int or not lo <= v <= hi:
                raise ValueError(f'预算 {k} 必须为 {lo}–{hi} 的整数')
            out[k] = v
    return out


# ================================================================ 结果摘要（程序生成）

def _fmt(x: dict | None, unit: str, currency: str) -> str:
    if x is None:
        return '无法计算'
    v = Fraction(x['fraction']) if x.get('fraction') else Fraction(str(x['value']))
    if unit in ('%',):
        return f'{float(v):.2f}%'
    if unit == 'percentage_point':
        return f'{float(v):.2f} 个百分点'
    if unit == '天':
        return f'{float(v):.1f} 天'
    if unit == '元':
        cur = '美元' if currency == 'USD' else '元'
        if abs(v) >= 10**8:
            return f'{float(v) / 1e8:,.2f} 亿{cur}'
        if abs(v) >= 10**4:
            return f'{float(v) / 1e4:,.2f} 万{cur}'
        return f'{float(v):,.0f} {cur}'
    if unit == 'boolean_0_1':
        return '是' if v else '否'
    return f'{float(v):.4g}'


def _delta_unit(unit: str) -> str:
    return 'percentage_point' if unit in ('%', 'percentage_point') else unit


def summarize_result(res: dict, currency: str = 'CNY') -> list[str]:
    """把一个操作结果写成几行事实摘要（只引用结果里已有的数），供界面与模型审视使用。"""
    op, o = res['op'], res['output']
    rid = res['result_id']
    lines: list[str] = []
    if op == 'peer_set':
        lines.append(f'{rid} 比较对象：{o["basis"]}，{o["year"]} 年共 {o["n"]} 家')
    elif op == 'series':
        for m in o['metrics']:
            pts = '，'.join(f'{p["year"]} 年 {_fmt(p["value"], m["unit"], currency)}' for p in m['points'])
            lines.append(f'{rid} {o["name"]} {m["zh_name"]}：{pts}')
    elif op == 'cross_section':
        st = o.get('stats') or {}
        head = f'{rid} {o["year"]} 年{o["zh_name"]}（{o["basis"]}，有效 {o["n"]} 家）'
        if st:
            head += f'：中位数 {_fmt(st.get("median"), o["unit"], currency)}，四分位 {_fmt(st.get("q1"), o["unit"], currency)}–{_fmt(st.get("q3"), o["unit"], currency)}'
        lines.append(head)
        t = o.get('target')
        if t:
            if t.get('available'):
                direction = '从低到高' if o['order'] == 'asc' else '从高到低'
                lines.append(f'{rid} {t["name"]}为 {_fmt(t["value"], o["unit"], currency)}，{direction}排第 {t["rank"]}/{o["n"]}，'
                             f'比中位数{"高" if Fraction(t["diff_vs_median"]["fraction"]) >= 0 else "低"} '
                             f'{_fmt({"fraction": str(abs(Fraction(t["diff_vs_median"]["fraction"])))}, _delta_unit(o["unit"]), currency)}')
            else:
                lines.append(f'{rid} {t["name"]}的{o["zh_name"]}无法计算：{t.get("reason")}')
    elif op == 'trend':
        if o.get('change'):
            s = (f'{rid} {o["name"]} {o["zh_name"]} {o["start_year"]}→{o["end_year"]}：'
                 f'{_fmt(o["start"], o["unit"], currency)} → {_fmt(o["end"], o["unit"], currency)}，'
                 f'变化 {_fmt(o["change"], _delta_unit(o["unit"]), currency)}，{o.get("pattern")}')
            if o.get('cagr_pct_approx') is not None:
                s += f'，年复合增速约 {o["cagr_pct_approx"]:.2f}%'
            lines.append(s)
        else:
            lines.append(f'{rid} {o["name"]} {o["zh_name"]}区间变化不可得')
    elif op == 'decompose':
        if not o.get('available'):
            lines.append(f'{rid} {o["name"]} {o["kind"]} 拆解无法计算：{o.get("reason")}')
        elif o['kind'] == 'dupont':
            labels = {'net_profit_margin_parent': '归母净利率', 'asset_turnover': '总资产周转率', 'equity_multiplier': '权益乘数'}
            contrib = '，'.join(f'{labels[k]} {float(Fraction(v)):+.2f} 个百分点' for k, v in o['contributions_fraction'].items())
            lines.append(f'{rid} {o["name"]} ROE {o["base_year"]}→{o["year"]}：{_fmt(o["roe_base"], "%", currency)} → '
                         f'{_fmt(o["roe_curr"], "%", currency)}；贡献：{contrib}')
        elif o['kind'] == 'profit':
            lines.append(f'{rid} {o["name"]} 净利润 {o["base_year"]}→{o["year"]} 变化 {_fmt(o["profit_change"], "元", currency)}：'
                         f'营收变化贡献 {_fmt(o["revenue_effect"], "元", currency)}，净利率变化贡献 {_fmt(o["margin_effect"], "元", currency)}')
        else:
            items = '，'.join(f'{i["zh_name"]} {_fmt(i["share_of_revenue_pct"], "%", currency)}'
                              for i in o['items'] if i['share_of_revenue_pct'] is not None)
            lines.append(f'{rid} {o["name"]} {o["year"]} 年成本费用占营收：{items or "均未披露"}')
    elif op == 'screen':
        names = '、'.join(m['name'] for m in o['matched'][:10])
        lines.append(f'{rid} {o["year"]} 年筛选：{o["eligible_n"]} 家参与，{o["matched_n"]} 家入选' + (f'：{names}' if names else ''))
    elif op == 'group_compare':
        g0, g1 = o['groups']
        om = get_metric(o['outcome']['metric'])['zh_name']
        if o['summary'] == 'mean_diff':
            lines.append(f'{rid} 分组比较（{om}平均变化）：符合条件组 {g0["n"]} 家、其余 {g1["n"]} 家，'
                         f'差值 {_fmt(o.get("diff"), get_metric(o["outcome"]["metric"])["unit"], currency)}，p={o["test"].get("p_value")}')
        else:
            lines.append(f'{rid} 分组比较（{om}事件比例）：符合条件组 {g0["event_count"]}/{g0["n"]}，其余 {g1["event_count"]}/{g1["n"]}，'
                         f'差 {_fmt(o.get("diff_pp"), "percentage_point", currency)}，p={o["test"].get("p_value")}')
    elif op == 'derive':
        lines.append(f'{rid} 衍生指标 {o["name"]}：{o["n"]} 家可计算')
    elif op == 'diff_results':
        parts = [f'{i["label"]} {float(Fraction(i["delta"]["fraction"])):+.4g}' for i in o['items'] if i.get('delta')]
        lines.append(f'{rid} {o["target"]} 相对 {o["base"]}：' + ('，'.join(parts[:8]) or '无可比项'))
    return lines


# ================================================================ 局限说明（程序生成）

_LIMIT_TEMPLATES = {
    'single_point': '只有一个时间点：{message}',
    'small_sample': '样本量小：{message}，统计结论应谨慎',
    'high_missing': '数据缺失较多：{message}',
    'target_missing': '目标数据缺失：{message}',
    'inconclusive': '分组差异不显著：{message}，不能据此认为两组不同',
    'empty_result': '筛选结果为空：{message}',
    'sign_change': '变化率不可用：{message}',
    'order_sensitive': '归因对顺序敏感：{message}',
}


def build_limitations(record: dict) -> list[dict[str, Any]]:
    """根据最终结果的充分性信号生成局限说明；被兜底步骤补上的信号注明“已补参照”。"""
    out: list[dict[str, Any]] = []
    results = record.get('results') or []
    # 同一公司同一指标：有 ≥2 个可用年份的 series → 单点已被补上往年参照
    multi: dict[tuple[str, str], str] = {}
    for r in results:
        if r['op'] == 'series':
            for m in r['output']['metrics']:
                if m['available_n'] >= 2:
                    multi.setdefault((r['output']['company'], m['metric_id']), r['result_id'])
    seen: set[str] = set()
    by_text: dict[str, dict[str, Any]] = {}
    for res in results:
        for s in res['signals']:
            key = f'{res["result_id"]}:{s["code"]}:{s.get("metric", "")}'
            if key in seen:
                continue
            seen.add(key)
            text = _LIMIT_TEMPLATES.get(s['code'], '{message}').format(message=s['message'])
            dup = by_text.get(f'{s["code"]}|{text}')
            if dup is not None and s['code'] != 'single_point':
                # 同一局限出现在多个结果中：合并为一条，列出全部结果编号
                dup.setdefault('also', []).append(res['result_id'])
                continue
            item = {'result_id': res['result_id'], 'code': s['code'], 'text': text}
            by = multi.get((res['output'].get('company'), s.get('metric'))) if s['code'] == 'single_point' else None
            if by:
                item['addressed'] = True
                item['addressed_by'] = by
                item['text'] += f'（已由 {by} 补充往年参照）'
            out.append(item)
            by_text[f'{s["code"]}|{text}'] = item
    return out


# ================================================================ 兜底：自动补参照

def guard_steps(record: dict, panel: Panel) -> list[dict[str, Any]]:
    """单点结果自动补往年与同业参照（不消耗模型预算）。"""
    steps = record['steps']
    existing = {_canon({'op': s['op'], 'args': s['args']}) for s in steps}
    have_series: dict[tuple[str, str], set[int]] = {}
    have_cross: set[tuple[str, int]] = set()
    for s in steps:
        if s['op'] == 'series':
            for m in s['args']['metrics']:
                have_series.setdefault((s['args']['company'], canonical_metric_id(m)), set()).update(s['args']['years'])
        if s['op'] == 'cross_section':
            have_cross.add((canonical_metric_id(s['args']['metric']), s['args']['year']))
    template = record['template']
    adds: list[dict[str, Any]] = []
    for res in record.get('results') or []:
        if res['op'] != 'series':
            continue
        code = res['args']['company']
        for sig in res['signals']:
            if sig['code'] != 'single_point':
                continue
            mid = sig.get('metric')
            if not mid:
                continue
            years_req = res['args']['years']
            pts = next((m['points'] for m in res['output']['metrics'] if m['metric_id'] == mid), [])
            have = [p['year'] for p in pts if p['value'] is not None]
            last = have[-1] if have else max(years_req)  # 唯一可用的年份
            hist = [y for y in panel.years if y <= last and panel.has_year(code, y)]
            covers = f'{res["result_id"]}:single_point:{mid}'
            if len(have_series.get((code, mid), set())) < 2 and len(hist) >= 2:
                args = {'company': code, 'metrics': [mid], 'years': hist}
                adds.append({'op': 'series', 'args': args, 'covers': covers,
                             'reason': f'{res["result_id"]} 只有一个时间点，补充 {hist[0]}–{hist[-1]} 年往年数据作参照'})
                have_series[(code, mid)] = set(hist)
            ind = panel.industry(code, last)
            if (mid, last) not in have_cross and ind and _sem.applicability(mid, template)['ok']:
                args = {'metric': mid, 'year': last, 'peers': ind, 'target': code}
                adds.append({'op': 'cross_section', 'args': args, 'covers': covers,
                             'reason': f'{res["result_id"]} 只有一个时间点，补充 {last} 年同业分布作参照'})
                have_cross.add((mid, last))
    return [a for a in adds if _canon({'op': a['op'], 'args': a['args']}) not in existing]


# ================================================================ 问题理解

def rule_confidence(candidate: dict) -> str:
    """规则解析置信度：只有全部要素明确（无默认补全）才算 high，才可走快速通道。"""
    st = candidate.get('status')
    if st == 'executable' and not (candidate.get('explanation') or {}).get('defaults_used'):
        return 'high'
    if st in ('executable', 'executable_with_defaults'):
        return 'medium'
    return 'low'


def _rule_reference_steps(plan: dict, panel: Panel, template: str) -> list[dict[str, Any]]:
    """规则通道的研究计划：在原任务之外，按任务类型补自身历史或同业参照。"""
    task = plan['task']
    year = int(plan['year'])
    extra: list[dict[str, Any]] = []
    code = plan.get('company_code')
    years_all = [y for y in panel.years if code is None or panel.has_year(code, y)]
    if task == 'company_lookup':
        metrics = [canonical_metric_id(m) for m in plan['metrics']]
        req_years = list(plan.get('years') or [year])
        if len(req_years) == 1:
            hist = [y for y in years_all if y <= req_years[0]]
            if len(hist) >= 2:
                extra.append({'op': 'series', 'args': {'company': code, 'metrics': metrics, 'years': hist},
                              'reason': '单年问题：补充往年数据，看自身变化', 'sub_question': 'Q2'})
        ind = panel.industry(code, max(req_years))
        for m in metrics[:2]:
            if INDICATOR_DICTIONARY[m].get('kind') != 'raw' and ind:
                extra.append({'op': 'cross_section', 'args': {'metric': m, 'year': max(req_years), 'peers': ind, 'target': code},
                              'reason': f'补充同业参照：{get_metric(m)["zh_name"]}在同业中的位置', 'sub_question': 'Q3'})
    elif task == 'peer_compare':
        hist = [y for y in years_all if y <= year]
        if len(hist) >= 2:
            extra.append({'op': 'series', 'args': {'company': code, 'metrics': [canonical_metric_id(plan['metric'])], 'years': hist},
                          'reason': '补充目标公司往年数值，看排名背后的自身变化', 'sub_question': 'Q2'})
    elif task == 'dupont':
        ms = [m for m in ('roe', 'net_margin', 'asset_turnover', 'debt_to_assets') if _sem.applicability(m, template)['ok']]
        hist = [y for y in years_all if y <= year]
        extra.append({'op': 'series', 'args': {'company': code, 'metrics': ms, 'years': hist},
                      'reason': '补充 ROE 及其驱动因素的多年走势', 'sub_question': 'Q2'})
        extra.append({'op': 'decompose', 'args': {'company': code, 'kind': 'profit', 'year': year,
                                                  'base_year': int(plan.get('base_year') or year - 1)},
                      'reason': '净利润变化来自营收还是净利率', 'sub_question': 'Q2'})
    return extra


_RULE_SUBQ = {
    'company_lookup': [('Q1', '所问指标的数值'), ('Q2', '与自身往年相比如何'), ('Q3', '在同业中处于什么位置')],
    'peer_compare': [('Q1', '在同业中的排名与分位'), ('Q2', '自身数值的多年变化')],
    'dupont': [('Q1', 'ROE 变化由哪个因素驱动'), ('Q2', '驱动因素的多年走势与利润来源')],
    'screen': [('Q1', '哪些公司满足条件')],
    'compare': [('Q1', '两组公司的后续表现是否不同')],
}


def rule_plan(candidate: dict, panel: Panel, template: str) -> dict[str, Any]:
    plan = candidate['plan']
    base = compile_task_plan(plan)
    steps = [{'op': s['op'], 'args': s['args'], 'reason': '对应问题本身', 'sub_question': 'Q1'} for s in base['steps']]
    steps += _rule_reference_steps(plan, panel, template)
    return {
        'intent': candidate.get('summary_zh') or '',
        'sub_questions': [{'id': q, 'text': t} for q, t in _RULE_SUBQ.get(plan['task'], [('Q1', '回答问题')])],
        'steps': steps,
        'defaults_used': list((candidate.get('explanation') or {}).get('defaults_used') or []),
    }


# ================================================================ 模型角色

_PLANNER_SYSTEM = """你是财报研究助手的研究规划模块。你的任务是把用户问题拆成子问题，并用受控操作集写出初步计划。你不计算任何数字，也不写结论。
只输出一个 JSON 对象：
{"status": "plan" | "clarify" | "reject",
 "intent": "一句话说明研究意图",
 "sub_questions": [{"id": "Q1", "text": "子问题", "why": "为什么要回答它"}],
 "steps": [{"op": "操作名", "args": {...}, "reason": "这一步回答什么、为什么需要", "sub_question": "Q1"}],
 "clarification": {"question": "...", "options": ["...", "..."]},
 "reject_reason": "..."}
规则：
1. 只能使用 op_catalog 中的操作；参数必须符合其 required/optional 定义。第 k 个步骤的结果编号为 Rk，后面的步骤可用 {"ref": "Rk"} 引用前面 peer_set 的名单或用 diff_results 比较两个结果。
2. 公司只能用 context.companies 中的 code；年份必须在 context.years 内；指标只能用 metrics 中 applicable=true 的 metric_id。
3. 好的研究要有参照：问单一年份时，同时看往年（series 或 trend）和同业位置（cross_section）；问“为什么/驱动因素”时用 decompose；问“哪些公司”时用 screen。
4. 每个步骤必须写 reason；不要重复相同的步骤；总步数不超过 budget.op_steps。
5. 需要上一年数据的指标（如 ROE、ROA、增速、周转天数、杜邦拆解）在 first_computable_year 之前无法计算；trend 的 start_year、decompose 的 base_year 也要不早于该年。
6. peers 只能写行业名称或 {"ref": "Rk"}（引用 peer_set 结果）；diff_results 的 base/target 必须是 {"ref": "Rk"}。
7. 问题有实质歧义（如口径不明、公司不唯一）时 status="clarify"；请求预测、估值、投资建议或超出财报数据范围时 status="reject"。
8. 你看不到任何数据数值，禁止在 intent、reason 中写出具体数字结论。"""

_REVIEWER_SYSTEM = """你是财报研究助手的研究审视模块。你会看到用户问题、子问题、已执行步骤的结果摘要（由程序计算）和充分性信号。
请判断现有结果是否足以回答各个子问题，并决定下一步。只输出一个 JSON 对象：
{"action": "add_steps" | "finish" | "clarify",
 "reason": "为什么这样决定（引用结果编号，如 R2）",
 "steps": [{"op": "...", "args": {...}, "reason": "...", "sub_question": "Q1"}],
 "clarification": {"question": "...", "options": ["..."]}}
规则：
1. 只有确有必要才追加步骤：补参照（往年、同业、规模相近公司）、往下拆（decompose）、比较两个结果（diff_results）。新步骤编号从 next_result_id 开始顺延，可引用已有结果编号。
2. 出现 single_point（只有一个时间点）、target_missing、small_sample 等信号时，优先补参照；无法补时选择 finish，程序会把局限写入说明。
3. 不得重复已执行的步骤；追加步数不得超过 remaining_budget.op_steps。
4. 不要写结论，不要写出新的数字；数字只能来自结果摘要。"""


def _context_for_model(question: str, panel: Panel, template: str, currency: str, budget: dict) -> dict[str, Any]:
    metrics = []
    for mid, sem in _sem.SEMANTICS.items():
        entry = INDICATOR_DICTIONARY[mid]
        avail = all(panel.field_has_data(d) for d in entry.get('depends_on') or [mid])
        first = panel.years[0] - min(sem['window_offsets'] or [0])
        metrics.append({'metric_id': mid, 'zh_name': sem['zh_name'], 'unit': sem['unit'], 'dimension': sem['dimension'],
                        'direction': sem['direction'], 'applicable': tmpl_ok(mid, template) and avail,
                        'first_computable_year': first,
                        **({'colloquial': sem['colloquial']} if sem['colloquial'] else {})})
    latest = panel.years[-1]
    return {
        'question': question,
        'context': {
            'years': panel.years,
            'industries': panel.industries(latest),
            'statement_template': template,
            'currency': currency,
            'companies': [{'code': c, 'name': panel.name(c), 'industry': panel.industry(c, latest)} for c in panel.codes],
        },
        'metrics': metrics,
        'op_catalog': op_catalog()['ops'],
        'budget': budget,
    }


def tmpl_ok(mid: str, template: str) -> bool:
    return _sem.applicability(mid, template)['ok']


_REF_RE = re.compile(r'R\d{1,2}')


def _clean_model_steps(raw_steps: Any) -> tuple[list[dict[str, Any]], list[str]]:
    notes: list[str] = []
    out: list[dict[str, Any]] = []
    if not isinstance(raw_steps, list):
        return [], ['模型未给出步骤列表']
    for i, s in enumerate(raw_steps):
        if not isinstance(s, dict) or s.get('op') not in OP_SPECS or not isinstance(s.get('args'), dict):
            notes.append(f'第 {i + 1} 个步骤格式不合法，已拒绝')
            continue
        reason = s.get('reason')
        if not isinstance(reason, str) or not reason.strip():
            notes.append(f'第 {i + 1} 个步骤（{s.get("op")}）没有写理由，已拒绝')
            continue
        args = deepcopy(s['args'])
        for key in ('peers', 'base', 'target'):
            v = args.get(key)
            if isinstance(v, str) and _REF_RE.fullmatch(v.strip()) and not (key == 'target' and s['op'] != 'diff_results'):
                args[key] = {'ref': v.strip()}
                notes.append(f'第 {i + 1} 个步骤的 {key}="{v}" 已规范为引用 {{"ref": "{v.strip()}"}}')
        out.append({'op': s['op'], 'args': args, 'reason': reason.strip()[:200],
                    'sub_question': s.get('sub_question') if isinstance(s.get('sub_question'), str) else None})
    return out, notes


# ================================================================ 研究记录与执行

class ResearchError(ValueError):
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


def _program_of(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return {'steps': [{'id': f'R{i + 1}', 'op': s['op'], 'args': s['args'], 'reason': s.get('reason')} for i, s in enumerate(steps)]}


def _try_append(record: dict, new_steps: list[dict[str, Any]], panel: Panel, actor: str, round_no: int) -> tuple[list[dict], list[str]]:
    """去重、预算截断、整体校验后追加步骤；返回 (已接受的步骤, 说明)。"""
    notes: list[str] = []
    existing = {_canon({'op': s['op'], 'args': s['args']}) for s in record['steps']}
    accepted: list[dict[str, Any]] = []
    for s in new_steps:
        key = _canon({'op': s['op'], 'args': s['args']})
        if key in existing:
            notes.append(f'与已执行步骤相同，不重复执行：{s["op"]}')
            continue
        if len(record['steps']) + len(accepted) >= record['budget']['op_steps']:
            notes.append(f'操作步数已达预算上限 {record["budget"]["op_steps"]}，其余步骤未执行')
            record['unfinished'].append(f'{actor} 提出的步骤因预算不足未执行：{s.get("reason") or s["op"]}')
            break
        candidate = {**s, 'actor': actor, 'round': round_no}
        errors = validate_program(_program_of(record['steps'] + accepted + [candidate]), panel, template=record['template'])
        mine = [e for e in errors if e.get('step') == f'R{len(record["steps"]) + len(accepted) + 1}']
        if errors and not mine:
            raise OpsValidationError(errors)
        if mine:
            notes.append(f'{s["op"]} 未通过校验，已拒绝：' + '；'.join(e['message'] for e in mine))
            continue
        existing.add(key)
        accepted.append(candidate)
    record['steps'].extend(accepted)
    return accepted, notes


def _execute(record: dict, panel: Panel) -> None:
    res = run_program(_program_of(record['steps']), panel, template=record['template'])
    record['program_run'] = {k: res[k] for k in ('ops_version', 'dataset', 'template', 'program', 'program_digest')}
    record['results'] = res['results']
    for r in record['results']:
        r['summary'] = summarize_result(r, record['currency'])


def _apply_guards(record: dict, panel: Panel) -> None:
    adds = guard_steps(record, panel)
    if not adds:
        return
    room = record['budget']['op_steps'] - len(record['steps'])
    use, skipped = adds[:max(0, room)], adds[max(0, room):]
    for a in use:
        covers = a.pop('covers')
        record['steps'].append({**a, 'actor': 'guard', 'round': record['round'], 'sub_question': None})
        record['guards'].append({'step': f'R{len(record["steps"])}', 'covers': covers, 'reason': a['reason']})
    for a in skipped:
        record['unfinished'].append(f'兜底参照因预算不足未补：{a["reason"]}')
    if use:
        record['actions'].append({'actor': 'guard', 'action': 'add_reference', 'round': record['round'], 'at': _now(),
                                  'reason': '出现“只有一个时间点”信号，程序自动补往年与同业参照',
                                  'steps': [g['step'] for g in record['guards'][-len(use):]]})
        _execute(record, panel)


def _finish(record: dict, panel: Panel, status: str = 'done') -> None:
    _apply_guards(record, panel)
    record['limitations'] = build_limitations(record)
    record['status'] = status
    record['pending'] = None
    record['actions'].append({'actor': 'program', 'action': 'finish', 'round': record['round'], 'at': _now(),
                              'reason': {'done': '研究结束', 'budget_exhausted': '预算用尽，给出部分结果与未完成说明'}.get(status, status)})


class ResearchEngine:
    """一次研究的状态机：plan → (confirm) → execute → review → … → done。"""

    def __init__(self, panel: Panel, *, template: str, currency: str, client: LLMClient | None):
        self.panel = panel
        self.template = _sem.normalize_template(template)
        self.currency = currency
        self.client = client

    # -- 模型调用（计入预算并记入研究记录）
    def _call_model(self, record: dict, system: str, payload: dict, prompt_version: str) -> dict:
        if record['usage']['model_calls'] >= record['budget']['model_calls']:
            raise ResearchError('budget_exhausted', '模型调用次数已达预算上限')
        record['usage']['model_calls'] += 1
        assert self.client is not None
        resp = self.client.complete_json(system, payload, prompt_version=prompt_version)
        record['model_calls'].append({'prompt_version': prompt_version, 'model': resp['meta'].get('model'),
                                      'latency_ms': resp['meta'].get('latency_ms'), 'raw_text': resp['meta'].get('raw_text'),
                                      'at': _now()})
        return resp['parsed']

    def new_record(self, question: str, sample: str, mode: str, budget: dict | None) -> dict[str, Any]:
        if mode not in ('confirm', 'auto'):
            raise ResearchError('bad_mode', 'mode 只能是 confirm 或 auto')
        return {
            'run_id': 'RR_' + uuid.uuid4().hex[:12], 'version': RESEARCH_VERSION, 'ops_version': OPS_VERSION,
            'question': question, 'sample': sample, 'dataset': self.panel.dataset_sha256,
            'template': self.template, 'currency': self.currency, 'mode': mode,
            'budget': normalize_budget(budget), 'usage': {'model_calls': 0},
            'status': 'new', 'revision': 0, 'round': 0, 'understanding': None,
            'sub_questions': [], 'steps': [], 'results': [], 'guards': [], 'actions': [],
            'pending': None, 'limitations': [], 'unfinished': [], 'model_calls': [],
            'created_at': _now(), 'updated_at': _now(),
        }

    # -- 1. 问题理解与规划
    def plan(self, record: dict, context: dict) -> dict:
        q = record['question']
        oob = _detect_out_of_bounds(_normalize_text(q))
        if oob is not None:
            record.update(status='rejected', understanding={'source': 'guard', 'reason': oob['reason']})
            return record
        rule = interpret_question(q, {**context, 'statement_template': self.template})
        conf = rule_confidence(rule)
        record['understanding'] = {'rule_status': rule.get('status'), 'rule_confidence': conf,
                                   'rule_summary': rule.get('summary_zh')}
        use_model = self.client is not None and conf != 'high'
        if not use_model:
            if rule.get('status') in ('executable', 'executable_with_defaults'):
                return self._accept_plan(record, rule_plan(rule, self.panel, self.template),
                                         source='rule_fast_path' if conf == 'high' else 'rule_only')
            record['status'] = {'clarify': 'needs_clarification', 'missing_data': 'missing_data', 'rejected': 'rejected'}.get(
                rule.get('status'), 'needs_model')
            if (rule.get('clarification') or {}).get('kind') == 'unrecognized_question':
                record['status'] = 'needs_model'
            record['understanding'].update(source='rule', clarification=rule.get('clarification'), missing=rule.get('missing'),
                                           reason=rule.get('summary_zh'))
            if record['status'] == 'needs_model':
                record['understanding']['reason'] = '内置规则没能理解这个问题。请在“模型设置”里配置模型后重试，或换成示例中的问法。'
            return record
        payload = _context_for_model(q, self.panel, self.template, self.currency, record['budget'])
        if conf == 'medium':
            payload['rule_hint'] = {'summary': rule.get('summary_zh'), 'defaults_used': (rule.get('explanation') or {}).get('defaults_used')}
        try:
            parsed = self._call_model(record, _PLANNER_SYSTEM, payload, PLANNER_PROMPT_VERSION)
            plan, status, notes = self._model_plan(parsed)
            if status == 'failed' and record['usage']['model_calls'] < record['budget']['model_calls']:
                # 校验失败时带着逐条原因重试一次
                payload['validation_feedback'] = notes
                parsed = self._call_model(record, _PLANNER_SYSTEM, payload, PLANNER_PROMPT_VERSION)
                plan, status, notes = self._model_plan(parsed)
        except LLMServiceError as exc:
            if rule.get('status') in ('executable', 'executable_with_defaults'):
                record['understanding']['model_error'] = str(exc)
                return self._accept_plan(record, rule_plan(rule, self.panel, self.template), source='rule_after_model_error')
            record.update(status='failed')
            record['understanding'].update(source='model', reason=f'模型服务不可用：{exc}')
            return record
        if plan is None:
            record['status'] = status
            pd = parsed if isinstance(parsed, dict) else {}
            reason = pd.get('reject_reason') if status == 'rejected' else None
            if status == 'failed':
                reason = '模型给出的研究计划未通过校验：' + '；'.join(notes[:5])
            record['understanding'].update(source='model', reason=reason, clarification=pd.get('clarification'), errors=notes)
            return record
        if notes:
            record['understanding']['model_notes'] = notes
        return self._accept_plan(record, plan, source='model')

    def _model_plan(self, parsed: Any) -> tuple[dict | None, str, list[str]]:
        if not isinstance(parsed, dict):
            return None, 'failed', ['模型输出不是 JSON 对象']
        st = parsed.get('status')
        if st == 'clarify':
            return None, 'needs_clarification', []
        if st == 'reject':
            return None, 'rejected', []
        steps, notes = _clean_model_steps(parsed.get('steps'))
        if not steps:
            return None, 'failed', [*notes, '模型没有给出可执行的步骤']
        errors = validate_program(_program_of(steps), self.panel, template=self.template)
        if errors:
            return None, 'failed', [f'{e.get("step") or ""} {e["message"]}'.strip() for e in errors]
        subs = [s for s in parsed.get('sub_questions') or [] if isinstance(s, dict) and isinstance(s.get('text'), str)]
        return {'intent': str(parsed.get('intent') or '')[:200],
                'sub_questions': [{'id': str(s.get('id') or f'Q{i + 1}'), 'text': s['text'][:120],
                                   **({'why': str(s['why'])[:160]} if s.get('why') else {})} for i, s in enumerate(subs)],
                'steps': steps, 'defaults_used': []}, 'ok', notes

    def _accept_plan(self, record: dict, plan: dict, *, source: str) -> dict:
        record['understanding'].update(source=source, intent=plan['intent'], defaults_used=plan.get('defaults_used') or [])
        record['sub_questions'] = plan['sub_questions']
        actor = 'model' if source == 'model' else 'rule'
        steps = [{**s, 'actor': actor, 'round': 0} for s in plan['steps']][: record['budget']['op_steps']]
        errors = validate_program(_program_of(steps), self.panel, template=self.template)
        if errors:
            raise OpsValidationError(errors)
        record['pending'] = {'kind': 'plan', 'steps': steps}
        record['status'] = 'awaiting_confirmation'
        record['actions'].append({'actor': actor, 'action': 'plan', 'round': 0, 'at': _now(),
                                  'reason': plan['intent'] or '按问题拆解子问题并给出初步操作计划',
                                  'steps': [f'R{i + 1}' for i in range(len(steps))]})
        return record

    # -- 2. 确认后执行 + 审视循环
    def company_names(self) -> list[str]:
        return company_names(self.panel)

    def conclude(self, record: dict) -> dict:
        """研究结束后生成结论（事实层逐条核对 + 解读层），只生成一次。"""
        from .conclusion import write_conclusion

        if record['status'] in ('done', 'budget_exhausted') and not record.get('conclusion'):
            record['conclusion'] = write_conclusion(record, self.client, self.company_names())
            record['actions'].append({'actor': 'program', 'action': 'conclude', 'round': record['round'], 'at': _now(),
                                      'reason': f'生成结论：{len(record["conclusion"]["facts"])} 条事实、'
                                                f'{len(record["conclusion"]["interpretations"])} 条解读通过核对，'
                                                f'{len(record["conclusion"]["dropped"])} 条未通过已删去'})
        return record

    def confirm(self, record: dict) -> dict:
        return self.conclude(self._confirm(record))

    def _confirm(self, record: dict) -> dict:
        if record['status'] != 'awaiting_confirmation' or not record.get('pending'):
            raise ResearchError('not_pending', '当前没有待确认的计划')
        pend = record['pending']
        record['pending'] = None
        if pend['kind'] == 'review':
            record['round'] += 1
        actor = pend['steps'][0].get('actor') or 'model'
        raw = [{k: v for k, v in s.items() if k not in ('actor', 'round')} for s in pend['steps']]
        accepted, notes = _try_append(record, raw, self.panel, actor, record['round'])
        record['actions'].append({'actor': 'user', 'action': 'confirm', 'round': record['round'], 'at': _now(),
                                  'reason': '用户确认执行', 'steps': [f'R{record["steps"].index(s) + 1}' for s in accepted],
                                  **({'notes': notes} if notes else {})})
        _execute(record, self.panel)
        return self._review_loop(record)

    def _review_loop(self, record: dict) -> dict:
        while True:
            if self.client is None:
                _finish(record, self.panel)
                return record
            if record['round'] >= record['budget']['review_rounds']:
                _finish(record, self.panel)
                return record
            if record['usage']['model_calls'] >= record['budget']['model_calls']:
                record['unfinished'].append('模型调用预算已用完，未再审视是否需要补充分析')
                _finish(record, self.panel, 'budget_exhausted')
                return record
            payload = {
                'question': record['question'], 'sub_questions': record['sub_questions'],
                'results': [{'result_id': r['result_id'], 'op': r['op'], 'reason': r.get('reason'),
                             'summary': r['summary'], 'signals': [s['code'] for s in r['signals']]} for r in record['results']],
                'executed_steps': _program_of(record['steps'])['steps'],
                'next_result_id': f'R{len(record["steps"]) + 1}',
                'remaining_budget': {'op_steps': record['budget']['op_steps'] - len(record['steps']),
                                     'model_calls': record['budget']['model_calls'] - record['usage']['model_calls'] - 1},
                'op_catalog': op_catalog()['ops'],
            }
            try:
                parsed = self._call_model(record, _REVIEWER_SYSTEM, payload, REVIEWER_PROMPT_VERSION)
            except LLMServiceError as exc:
                record['unfinished'].append(f'审视时模型服务不可用：{exc}')
                _finish(record, self.panel)
                return record
            action = parsed.get('action') if isinstance(parsed, dict) else None
            reason = str((parsed or {}).get('reason') or '').strip()[:300]
            if action not in ('add_steps', 'finish', 'clarify') or not reason:
                record['actions'].append({'actor': 'model', 'action': 'invalid', 'round': record['round'], 'at': _now(),
                                          'reason': '审视输出不合法（缺少动作或理由），按结束处理'})
                _finish(record, self.panel)
                return record
            if action == 'finish':
                record['actions'].append({'actor': 'model', 'action': 'finish', 'round': record['round'], 'at': _now(), 'reason': reason})
                _finish(record, self.panel)
                return record
            if action == 'clarify':
                record['actions'].append({'actor': 'model', 'action': 'clarify', 'round': record['round'], 'at': _now(),
                                          'reason': reason, 'clarification': parsed.get('clarification')})
                record['limitations'] = build_limitations(record)
                record['status'] = 'needs_clarification'
                return record
            steps, notes = _clean_model_steps(parsed.get('steps'))
            if not steps:
                record['actions'].append({'actor': 'model', 'action': 'add_steps', 'round': record['round'], 'at': _now(),
                                          'reason': reason, 'notes': notes + ['没有可执行的新步骤，按结束处理']})
                _finish(record, self.panel)
                return record
            proposal = [{**s, 'actor': 'model', 'round': record['round'] + 1} for s in steps]
            if record['mode'] == 'confirm':
                # 默认模式：模型追加的分析也要用户确认
                try:
                    probe = deepcopy(record)
                    probe['unfinished'] = []
                    ok_steps, more = _try_append(probe, steps, self.panel, 'model', record['round'] + 1)
                except OpsValidationError as exc:
                    ok_steps, more = [], [f'追加步骤未通过校验：{exc}']
                if not ok_steps:
                    record['actions'].append({'actor': 'model', 'action': 'add_steps', 'round': record['round'], 'at': _now(),
                                              'reason': reason, 'notes': notes + more + ['没有可执行的新步骤，按结束处理']})
                    _finish(record, self.panel)
                    return record
                notes = notes + more
                proposal = [{k: v for k, v in st.items()} for st in ok_steps]
                record['pending'] = {'kind': 'review', 'steps': proposal, 'reason': reason, 'actor': 'model'}
                record['status'] = 'awaiting_confirmation'
                record['actions'].append({'actor': 'model', 'action': 'propose_steps', 'round': record['round'], 'at': _now(),
                                          'reason': reason, **({'notes': notes} if notes else {})})
                record['limitations'] = build_limitations(record)
                return record
            record['round'] += 1
            try:
                accepted, more = _try_append(record, steps, self.panel, 'model', record['round'])
            except OpsValidationError as exc:
                record['actions'].append({'actor': 'model', 'action': 'add_steps', 'round': record['round'], 'at': _now(),
                                          'reason': reason, 'notes': notes + [f'追加步骤未通过校验，已拒绝：{exc}']})
                _finish(record, self.panel)
                return record
            record['actions'].append({'actor': 'model', 'action': 'add_steps', 'round': record['round'], 'at': _now(),
                                      'reason': reason, 'steps': [f'R{record["steps"].index(s) + 1}' for s in accepted],
                                      **({'notes': notes + more} if notes or more else {})})
            if not accepted:
                _finish(record, self.panel)
                return record
            _execute(record, self.panel)

    def decline(self, record: dict) -> dict:
        return self.conclude(self._decline(record))

    def _decline(self, record: dict) -> dict:
        """用户不接受模型追加的步骤：以现有结果结束。"""
        if record['status'] != 'awaiting_confirmation' or (record.get('pending') or {}).get('kind') != 'review':
            raise ResearchError('not_pending', '当前没有待确认的追加步骤')
        record['actions'].append({'actor': 'user', 'action': 'decline', 'round': record['round'], 'at': _now(),
                                  'reason': '用户选择不执行追加步骤'})
        _finish(record, self.panel)
        return record


def company_names(panel: Panel) -> list[str]:
    """用于核对结论中提到的公司：全称、中文名、英文名。"""
    out: set[str] = set()
    for c in panel.codes:
        full = panel.name(c)
        out.add(full)
        m = re.match(r'^(.+?)（(.+)）$', full)
        if m:
            out.update({m.group(1), m.group(2)})
    return sorted((n for n in out if len(n) >= 2), key=len, reverse=True)


def record_digest(record: dict) -> str:
    keep = {k: record[k] for k in ('question', 'dataset', 'template', 'steps', 'guards') if k in record}
    keep['results'] = [r['digest'] for r in record.get('results') or []]
    concl = record.get('conclusion') or {}
    keep['conclusion'] = {'facts': concl.get('facts') or [], 'interpretations': concl.get('interpretations') or [],
                          'plain': concl.get('plain') or {}, 'takeaway': concl.get('takeaway')}
    return hashlib.sha256(_canon(keep).encode('utf-8')).hexdigest()
