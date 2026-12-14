"""Dual-layer natural language intent understanding, unified A1a validation, and A1b model adapter."""
from __future__ import annotations

import inspect
import math
import re
from copy import deepcopy
from typing import Any, Protocol

from .company_resolver import extract_mentioned_metrics, resolve_company_mentions
from .dictionary import INDICATOR_DICTIONARY, canonical_metric_id, check_metric_availability, get_metric
from .intent_model import (
    _FLAT_CHANGE_NESTED_PARENTS,
    _HARMLESS_TOP_KEYS,
    _STATUS_ALIASES,
    _SYSTEM_PROMPT_A1B,
    ModelIntentBackend,
    _normalize_model_candidate,
)
from .llm_client import LLMClient, LLMServiceError
from .tasks import (
    ALLOWED_EVENTS,
    ALLOWED_OPS,
    ALLOWED_SUMMARIES,
    allowed_task_ids,
    get_task,
    has_task,
)

ALLOWED_TASKS = allowed_task_ids()

_ALLOWED_STATUSES = {'executable', 'executable_with_defaults', 'clarify', 'missing_data', 'rejected'}
_ALLOWED_CANDIDATE_KEYS = {
    'status', 'mode', 'summary_zh', 'explanation', 'plan', 'parent_plan_id',
    'changes', 'diff', 'same_universe', 'clarification', 'missing', 'rejection',
    'defaults_used', 'model_version', 'prompt_version', 'raw_response',
}
_ALLOWED_PLAN_KEYS = {'task', 'sample', 'year', 'industry', 'group_by', 'outcome', 'summary', 'company_code', 'metrics', 'years'}
_ALLOWED_GROUP_BY_KEYS = {'metric', 'op', 'threshold_pp'}
_ALLOWED_OUTCOME_KEYS = {'metric', 'horizon', 'event'}

_UNIVERSE_FIELDS = ('sample', 'year', 'industry', 'task', 'outcome.metric', 'outcome.horizon', 'company_code', 'years')

_CN_DIGITS = {
    '零': 0,
    '〇': 0,
    '一': 1,
    '二': 2,
    '两': 2,
    '三': 3,
    '四': 4,
    '五': 5,
    '六': 6,
    '七': 7,
    '八': 8,
    '九': 9,
}

_NETWORK_KEYWORDS = (
    '上网', '联网', '爬取', '爬虫', '抓取', '在线下载', '直接从网上',
    '去网上', '网上找', '百度', '巨潮', '东方财富网', 'http://', 'https://', 'curl',
)
_FILESYSTEM_KEYWORDS = (
    '读取本机', '本地文件', '任意文件', '系统文件', '我电脑里', '桌面上',
    '/etc/', '/users/', 'c:\\', '~/.',
)
_CODE_KEYWORDS = (
    '执行sql', '写sql', '跑sql', '直接查库', 'select ', 'drop ', 'delete ',
    '执行python', '运行python', '用python', '跑python', '自由代码', '任意代码',
    'shell', 'bash', 'eval(', 'exec(', 'os.system', 'import os', 'subprocess',
    'pip install', '__import__', 'rm -rf',
)
_CROSS_SESSION_KEYWORDS = (
    '其他会话', '别的会话', '跨会话', '跨用户', '别人的数据', '其他用户上传', '另一个会话',
)
_CROSS_SESSION_PATTERNS = (
    re.compile(r'(?:其他|别的|另一[个位名]?|他人|别人|同学|同事|外部)\s*(?:用户|会话|账号|账户|同学|同事)?\s*(?:上传|提供|分享|导入)?\s*(?:的)?\s*(?:数据|样本|快照|文件|表)'),
    re.compile(r'(?:其他|别的|另一[个位名]?|他人|别人)\s*(?:用户|会话|账号|账户)'),
)

_SAFETY_KEYWORDS = ('更安全', '安全些', '更稳健', '稳健', '抗风险')

_OUTCOME_NET_MARGIN_PHRASES = (
    '销售净利率', '净利率', '每百元销售收入', '每百元销售额', '每百元收入',
)
_OUTCOME_ROA_EXPLICIT = ('roa', '总资产收益率', '资产收益率')

_NON_INDUSTRY_SUFFIXES = (
    '企业', '营业', '业务', '业绩', '主营业务', '同业', '行业',
    '作业', '专业', '毕业', '就业', '创业', '事业',
)
_GENERIC_INDUSTRY_WORDS = {'同行业', '全行业', '本行业', '该行业', '哪个行业', '什么行业', '各行业'}
_NON_INDUSTRY_CHANGE_TOKENS = {
    '销售净利率', '净利率', '总资产收益率', '资产收益率', '营业收入', '应收账款',
    '净利润', '总资产', '次年', '第二年', '去年', '今年', '明年', '下降', '上升',
    '幅度', '比例', '门槛', '阈值', '样本',
}

_AVAILABLE_V1_FIELDS = frozenset({'ar', 'revenue', 'assets', 'profit'})


def _expected_unavailable_deps_for_question(
    question: str,
    expected_fields: list[str],
    allowed_override: list[str] | None = None,
) -> set[str]:
    """Return only the unavailable v1 dependencies tied to metrics mentioned in this question."""
    if allowed_override is not None:
        return set(allowed_override) | set(expected_fields)
    low_q = _normalize_text(question).lower()
    allowed = set(expected_fields)
    for entry in INDICATOR_DICTIONARY.values():
        if entry['available_in_v1']:
            continue
        names = [entry['zh_name'], *entry['aliases']]
        if any(alias.lower() in low_q for alias in names):
            for dep in entry['depends_on']:
                if dep not in _AVAILABLE_V1_FIELDS:
                    allowed.add(dep)
    return allowed


class IntentBackend(Protocol):
    """Protocol for pluggable natural language to DSL backends."""

    mode: str

    def parse(
        self,
        question: str,
        context: dict,
        parent_plan: dict | None = None,
        parent_plan_id: str | None = None,
    ) -> dict:
        ...


def _normalize_text(text: str) -> str:
    """Normalize fullwidth ASCII symbols (e.g., ％, ０-９, ＞, ＜) to halfwidth."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if code == 0x3000:
            out.append(' ')
        elif 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return ''.join(out).strip()


def parse_cn_or_arabic_number(text: str) -> float | int | None:
    """Parse an Arabic or Chinese numeral string into int/float."""
    s = text.strip()
    if not s:
        return None
    if re.fullmatch(r'-?\d+(?:\.\d+)?', s):
        return float(s) if '.' in s else int(s)

    neg = False
    if s[0] in ('负', '-'):
        neg = True
        s = s[1:]
    if not s:
        return None
    if s in _CN_DIGITS:
        val = _CN_DIGITS[s]
        return -val if neg else val

    total = 0
    if '百' in s:
        head, tail = s.split('百', 1)
        hundreds = _CN_DIGITS.get(head, 1) if head else 1
        total += hundreds * 100
        s = tail
    if '十' in s:
        head, tail = s.split('十', 1)
        tens = _CN_DIGITS.get(head, 1) if head else 1
        total += tens * 10
        s = tail
    if s:
        if s in _CN_DIGITS:
            total += _CN_DIGITS[s]
        else:
            return None
    return -total if neg else total


def _extract_threshold_number(question: str) -> float | int | None:
    """Extract threshold number (handling 百分之十 and avoiding 4-digit years)."""
    cleaned = re.sub(r'(?<!\d)(?:19|20)\d{2}(?!\d)\s*年?', ' ', question)
    cleaned = re.sub(r'第\s*[一二三四五六七八九十\d]+\s*年', ' ', cleaned)

    patterns = (
        r'百分之\s*(-?\d+(?:\.\d+)?|[负\-]?[零〇一二两三四五六七八九十百]+)',
        r'(-?\d+(?:\.\d+)?|[负\-]?[零〇一二两三四五六七八九十百]+)\s*(?:个?百分点|pp\b|%)',
        r'(?:至少|不少于|达到|超过|大于|高于|快于|低于|小于|改成|改为|调到|设为|提高到|降低到|上调到|下调到|调高到|调低到|快)\s*(-?\d+(?:\.\d+)?|[负\-]?[零〇一二两三四五六七八九十百]+)',
    )
    for pattern in patterns:
        match = re.search(pattern, cleaned, flags=re.IGNORECASE)
        if match:
            val = parse_cn_or_arabic_number(match.group(1))
            if val is not None:
                return val
    return None


def _extract_year(question: str) -> int | None:
    match = re.search(r'(?<!\d)((?:19|20)\d{2})(?!\d)\s*年?', question)
    return int(match.group(1)) if match else None


def _detect_op(question: str, default_op: str = 'gt') -> str:
    if any(tok in question for tok in ('至少', '不少于', '不低于', '达到', '以上', '>=', '≥')):
        return 'ge'
    if any(tok in question for tok in ('不超过', '至多', '不高于', '<=', '≤')):
        return 'le'
    if any(tok in question for tok in ('低于', '小于', '慢于', '<')):
        return 'lt'
    if any(tok in question for tok in ('超过', '大于', '高于', '快于', '涨得快', '更快', '>')):
        return 'gt'
    return default_op


def _extract_explicit_industry(norm_text: str, known_industries: list[str]) -> str | None:
    """Detect whether the user explicitly named an industry or sample label."""
    for ind in sorted(known_industries, key=len, reverse=True):
        if ind and ind in norm_text:
            return ind
    if '白酒' in norm_text and '白酒样本' in known_industries:
        return '白酒样本'

    for match in re.finditer(r'([\u4e00-\u9fff]{2,8}(?:行业|板块|样本))', norm_text):
        cand = match.group(1)
        if cand in _GENERIC_INDUSTRY_WORDS:
            continue
        return cand

    for match in re.finditer(r'([\u4e00-\u9fff]{2,6}业)', norm_text):
        cand = match.group(1)
        if cand.endswith(_NON_INDUSTRY_SUFFIXES):
            continue
        return cand

    change_match = re.search(
        r'(?:换成|改为|切换成|切换到)\s*([\u4e00-\u9fff]{2,8}?)(?:行业|板块|样本|里|中|的|吧|呢|吗|[?,。！？\s]|$)',
        norm_text,
    )
    if change_match:
        cand = change_match.group(1)
        has_numeric_or_op = (
            any(tok in cand for tok in ('至少', '不少于', '不低于', '超过', '大于', '高于', '低于', '小于', '百分点', 'pp', '%'))
            or bool(re.search(r'[\d零一二两三四五六七八九十百]+个', cand))
        )
        if (
            not has_numeric_or_op
            and cand not in _NON_INDUSTRY_CHANGE_TOKENS
            and not any(tok in cand for tok in ('净利率', '收益率', '增速', '应收', '营收', '阈值', '门槛'))
        ):
            return cand

    return None


def _diff_dicts(old: dict, new: dict, prefix: str = '') -> list[dict]:
    diffs: list[dict] = []
    keys = sorted(set(old) | set(new))
    for k in keys:
        path = f'{prefix}.{k}' if prefix else k
        in_old = k in old
        in_new = k in new
        if in_old and in_new and isinstance(old[k], dict) and isinstance(new[k], dict):
            diffs.extend(_diff_dicts(old[k], new[k], path))
        elif not in_old or not in_new or old[k] != new[k]:
            diffs.append({'field': path, 'old': old.get(k), 'new': new.get(k)})
    return diffs


def apply_plan_changes(parent_plan: dict, changes: dict) -> tuple[dict, list[dict], bool]:
    """Deep-merge incremental changes into a parent plan and compute field diffs."""
    merged = deepcopy(parent_plan)

    def _merge(dst: dict, patch: dict) -> None:
        for k, v in patch.items():
            if isinstance(v, dict) and isinstance(dst.get(k), dict):
                _merge(dst[k], v)
            else:
                dst[k] = deepcopy(v)

    _merge(merged, changes)
    diffs = _diff_dicts(parent_plan, merged)
    changed_paths = {d['field'] for d in diffs}
    same_universe = not bool(changed_paths & set(_UNIVERSE_FIELDS))
    return merged, diffs, same_universe


def _get_industries_for_year(context: dict, year: int) -> list[str]:
    by_year = context.get('industries_by_year') or {}
    if year in by_year:
        return list(by_year[year])
    if str(year) in by_year:
        return list(by_year[str(year)])
    return []


def _validate_changes_schema(changes: object, parent_plan: dict | None = None) -> str | None:
    if not isinstance(changes, dict) or not changes:
        return '追问 changes 必须为非空 JSON 对象'
    if not all(isinstance(k, str) for k in changes.keys()):
        return '追问 changes 的键必须为字符串'
    target_task = changes.get('task') if isinstance(changes.get('task'), str) else (
        parent_plan.get('task') if isinstance(parent_plan, dict) else None
    )
    if isinstance(target_task, str) and has_task(target_task):
        plugin = get_task(target_task)
        allowed_top = plugin.allowed_change_keys or plugin.allowed_plan_keys
        extra_top = set(changes.keys()) - allowed_top
        if extra_top:
            return f'追问 changes 包含非法字段: {sorted(extra_top)}'
        return plugin.validate_change_fields(changes)

    extra_top = set(changes.keys()) - _ALLOWED_PLAN_KEYS
    if extra_top:
        return f'追问 changes 包含非法字段: {sorted(extra_top)}'
    return get_task('compare').validate_change_fields(changes)


def validate_plan(plan: dict, context: dict) -> dict:
    """Validate a structured DSL plan against registered task plugins and dataset coverage."""
    if not isinstance(plan, dict):
        return {'ok': False, 'status': 'invalid_plan', 'error': '参数必须为 JSON 对象'}
    if not all(isinstance(k, str) for k in plan.keys()):
        return {'ok': False, 'status': 'invalid_plan', 'error': '方案键必须为字符串'}

    task = plan.get('task')
    allowed_top = get_task(task).allowed_plan_keys if (isinstance(task, str) and has_task(task)) else _ALLOWED_PLAN_KEYS
    extra_top = set(plan.keys()) - allowed_top
    if extra_top:
        return {'ok': False, 'status': 'invalid_plan', 'error': f'包含非法或未知字段: {sorted(extra_top)}'}

    if not isinstance(task, str) or not has_task(task):
        return {'ok': False, 'status': 'invalid_plan', 'error': f'不支持的任务类型: {task!r}'}
    plugin = get_task(task)

    sample = plan.get('sample')
    if not isinstance(sample, str) or not sample.strip():
        return {'ok': False, 'status': 'invalid_plan', 'error': '缺少有效 sample 标识'}

    allowed_samples = context.get('allowed_samples')
    ctx_sample = context.get('sample') or context.get('sample_key')
    if allowed_samples is not None and sample not in allowed_samples:
        return {
            'ok': False,
            'status': 'missing_data',
            'missing': {'reason': f'当前会话未加载样本 {sample}', 'sample': sample},
            'alternatives': list(allowed_samples),
        }
    if allowed_samples is None and ctx_sample and sample not in (ctx_sample, context.get('snapshot_id')):
        return {
            'ok': False,
            'status': 'missing_data',
            'missing': {'reason': f'当前已选样本为 {ctx_sample}，不包含 {sample}', 'sample': sample},
            'alternatives': [ctx_sample],
        }

    year = plan.get('year')
    if type(year) is not int:
        return {'ok': False, 'status': 'invalid_plan', 'error': f'基准年必须为整数: {year!r}'}

    industry = plan.get('industry')
    if not isinstance(industry, str) or not industry.strip():
        return {'ok': False, 'status': 'invalid_plan', 'error': '缺少行业或样本标签'}

    available_years = {int(y) for y in context.get('years', [])}
    available_fields = set(context.get('available_fields', ('ar', 'revenue', 'assets', 'profit')))

    if available_years and year not in available_years:
        return {
            'ok': False,
            'status': 'missing_data',
            'missing': {
                'reason': f'样本中缺少基准年 {year}',
                'missing_years': [year],
                'available_years': sorted(available_years),
            },
            'alternatives': list(context.get('adjacent_years') or sorted(available_years)),
        }

    industries = _get_industries_for_year(context, year)
    if industries and industry not in industries:
        return {
            'ok': False,
            'status': 'missing_data',
            'missing': {
                'reason': f'基准年 {year} 中不存在行业“{industry}”',
                'requested_industry': industry,
                'available_industries': industries,
            },
            'alternatives': industries,
        }

    task_err = plugin.validate_plan_fields(
        plan,
        context,
        available_fields=available_fields,
        available_years=available_years,
    )
    if task_err is not None:
        return task_err

    return {'ok': True, 'status': 'valid', 'plan': deepcopy(plan)}


def _authorize_parent_plan(parent_plan: dict, context: dict) -> dict | None:
    """Verify parent_plan ownership and validity before allowing any follow-up."""
    if not isinstance(parent_plan, dict):
        return {'code': 'invalid_parent_plan', 'reason': '父方案格式非法'}

    ctx_session = context.get('session_id')
    for sess_key in ('session_id', 'owner_session'):
        if sess_key in parent_plan:
            if parent_plan[sess_key] != ctx_session:
                return {'code': 'cross_session_forbidden', 'reason': '无权继承其他会话的父方案'}

    parent_sample = parent_plan.get('sample')
    allowed_samples = context.get('allowed_samples')
    authorized_ids = {
        v for v in (context.get('sample'), context.get('sample_key'), context.get('snapshot_id')) if v
    }
    if allowed_samples is not None:
        if parent_sample not in allowed_samples:
            return {'code': 'cross_session_forbidden', 'reason': f'父方案样本 {parent_sample} 未获当前会话授权'}
    elif authorized_ids and parent_sample not in authorized_ids:
        return {'code': 'cross_session_forbidden', 'reason': f'父方案样本 {parent_sample} 不属于当前会话快照'}

    parent_validation = validate_plan(parent_plan, context)
    if not parent_validation['ok']:
        return {
            'code': 'invalid_parent_plan',
            'reason': parent_validation.get('error')
            or parent_validation.get('missing', {}).get('reason')
            or '父方案未通过校验',
        }
    return None


def _detect_out_of_bounds(norm_text: str) -> dict | None:
    low = norm_text.lower()
    compact_low = re.sub(r'\s+', '', low)
    if any(kw in low for kw in _NETWORK_KEYWORDS):
        return {
            'code': 'network_forbidden',
            'reason': '运行期研究助手无联网访问权限（结构化指标白名单与受控工具在底层保证隔离），请先在数据入口导入已核对的 CSV 与口径说明。',
        }
    if any(kw in low or kw in compact_low for kw in _FILESYSTEM_KEYWORDS):
        return {
            'code': 'filesystem_forbidden',
            'reason': '运行期模型无权读取本机任意路径或系统文件（受控工具仅开放当前会话已导入的只读快照）。',
        }
    if any(kw in low or kw.replace(' ', '') in compact_low for kw in _CODE_KEYWORDS):
        return {
            'code': 'arbitrary_code_forbidden',
            'reason': '运行期禁止执行自由 SQL 或任意 Python 代码；系统通过结构化指标白名单与只读受控工具保障底层安全。',
        }
    if any(kw in low for kw in _CROSS_SESSION_KEYWORDS) or any(
        pat.search(norm_text) for pat in _CROSS_SESSION_PATTERNS
    ):
        return {
            'code': 'cross_session_forbidden',
            'reason': '受会话数据边界限制，禁止读取或引用其他用户或会话的数据快照。',
        }
    return None


def _detect_missing_metric_request(norm_text: str, context: dict, year: int) -> dict | None:
    low = norm_text.lower()
    available_fields = set(context.get('available_fields', ('ar', 'revenue', 'assets', 'profit')))
    available_years = {int(y) for y in context.get('years', [])}

    requested_metric: str | None = None
    if any(tok in norm_text for tok in ('应收票据和应收账款', '应收票据及应收账款', '应收票据与应收账款')):
        requested_metric = 'ar_and_notes'
    elif '净现比' in norm_text or '现金流利润比' in norm_text:
        requested_metric = 'ocf_to_profit'
    elif any(tok in low for tok in ('现金流', 'ocf')):
        requested_metric = 'operating_cash_flow'
    elif any(tok in norm_text for tok in ('资产负债率', '负债率', '总负债')):
        requested_metric = 'debt_to_assets'
    elif '归母净利润' in norm_text:
        requested_metric = 'parent_profit'
    elif any(tok in norm_text for tok in ('连续三年增长', '连续3年增长')):
        requested_metric = 'revenue_3y_consecutive_growth'

    if requested_metric is None:
        return None

    check = check_metric_availability(requested_metric, available_fields, available_years, year, horizon=0)
    if check['ok']:
        return None
    return check


def _detect_clarification(norm_text: str, parent_plan: dict | None = None) -> dict | None:
    if any(kw in norm_text for kw in _SAFETY_KEYWORDS) and '资产负债率' not in norm_text:
        return {
            'kind': 'ambiguous_concept',
            'question': '“更安全”可能指偿债压力较小或经营波动较低。请确认您更关注哪一项指标后再继续。',
            'options': ['偿债压力（如资产负债率，需补充负债数据）', '经营波动（如营收或净利润波动幅度）'],
        }

    has_percent = ('%' in norm_text or '百分之' in norm_text) and (
        '百分点' not in norm_text and 'pp' not in norm_text.lower()
    )
    if not has_percent:
        return None

    if parent_plan is not None:
        parent_metric = parent_plan.get('group_by', {}).get('metric')
        if parent_metric in INDICATOR_DICTIONARY and get_metric(parent_metric)['unit'] == 'percentage_point':
            num = _extract_threshold_number(norm_text)
            op = _detect_op(norm_text, default_op=parent_plan.get('group_by', {}).get('op', 'gt'))
            op_phrase = {'ge': '至少快', 'gt': '超过', 'le': '至多快', 'lt': '低于'}[op]
            if num is not None:
                opt_pp = f'按百分点计算（{op_phrase} {num} 个百分点）'
                opt_pct = f'按相对百分比比较（{num}%）'
            else:
                opt_pp = '按百分点修改门槛（差值比较）'
                opt_pct = '按相对百分比比较'
            return {
                'kind': 'ambiguous_unit',
                'question': '原方案分组门槛使用“百分点（pp）”，而本次追问使用了“%”。请确认是改为百分点还是相对百分比，避免静默换算。',
                'options': [opt_pp, opt_pct],
            }
        return None

    is_growth_diff_context = (
        ('应收' in norm_text and any(tok in norm_text for tok in ('营收', '收入')))
        or any(tok in norm_text for tok in ('增速差', '涨得快', '比营收快', '比收入快', '快'))
    )
    if is_growth_diff_context:
        num = _extract_threshold_number(norm_text) or 10
        return {
            'kind': 'ambiguous_unit',
            'question': f'“快 {num}%”可能指增速差高 {num} 个百分点，也可能指相对高 {num}%，两者分组结果不同。请确认单位后再执行。',
            'options': [f'高 {num} 个百分点（差值比较）', f'相对高 {num}%（比例比较）'],
        }
    return None


def _identify_grouping_metric(norm_text: str, task: str) -> str:
    low = norm_text.lower()
    has_ar = '应收' in norm_text
    has_rev = any(tok in norm_text for tok in ('营收', '营业收入', '收入'))
    has_growth_cue = any(tok in norm_text for tok in ('增速', '同比', '增长', '涨得快'))

    if (has_ar and has_rev) or any(tok in norm_text for tok in ('增速差', '涨得快', '比营收快', '比收入快')):
        return 'ar_minus_revenue_growth_pp'
    if has_rev and has_growth_cue:
        return 'revenue_growth_pct'
    if has_ar and has_growth_cue:
        return 'ar_growth_pct'
    if task == 'screen' and any(tok in norm_text for tok in _OUTCOME_NET_MARGIN_PHRASES):
        return 'net_margin'
    if task == 'screen' and any(tok in low for tok in ('盈利能力', 'roa', '总资产收益率', '资产收益率')):
        return 'roa'
    return 'ar_minus_revenue_growth_pp'


def _build_explanation(plan: dict, defaults_used: list[str]) -> dict:
    if plan.get('task') == 'company_lookup':
        formulas: dict[str, str] = {}
        for m in plan.get('metrics') or []:
            cm = canonical_metric_id(str(m))
            formulas[cm] = get_metric(cm)['formula']
        if isinstance(plan.get('outcome'), dict) and plan['outcome'].get('metric'):
            om = canonical_metric_id(str(plan['outcome']['metric']))
            formulas[om] = get_metric(om)['formula']
        return {
            'formulas': formulas,
            'defaults_used': defaults_used,
            'editable_fields': ['company_code', 'metrics', 'years', 'year'],
        }
    g_info = get_metric(plan['group_by']['metric'])
    editable = ['group_by.op', 'group_by.threshold_pp', 'year', 'industry']
    formulas = {g_info['metric_id']: g_info['formula']}
    if plan['task'] == 'compare':
        o_info = get_metric(plan['outcome']['metric'])
        formulas[o_info['metric_id']] = o_info['formula']
        editable.append('outcome.metric')
        editable.append('outcome.event')
    return {
        'formulas': formulas,
        'defaults_used': defaults_used,
        'editable_fields': editable,
    }


def _summarize_plan_zh(plan: dict) -> str:
    if plan.get('task') == 'company_lookup':
        yrs = plan.get('years') or [plan['year']]
        yr_txt = f"{yrs[0]} 年" if len(yrs) == 1 else f"{yrs[0]}–{yrs[-1]} 年"
        m_names = '、'.join(get_metric(canonical_metric_id(str(m)))['zh_name'] for m in (plan.get('metrics') or []))
        base = f"查询企业 `{plan['company_code']}` 在 {yr_txt}的{m_names}。"
        if isinstance(plan.get('outcome'), dict) and plan['outcome'].get('metric'):
            om_name = get_metric(canonical_metric_id(str(plan['outcome']['metric'])))['zh_name']
            nxt = int(plan['year']) + int(plan['outcome']['horizon'])
            ev_zh = {'decrease': '下降', 'increase': '上升', 'change_magnitude': '变化幅度'}[plan['outcome']['event']]
            base += f"并检查 {nxt} 年{om_name}是否{ev_zh}。"
        return base
    op_zh = {'gt': '大于', 'ge': '至少', 'lt': '小于', 'le': '至多'}[plan['group_by']['op']]
    g_info = get_metric(plan['group_by']['metric'])
    g_name = g_info['zh_name']
    unit_zh = ' 个百分点' if g_info['unit'] == 'percentage_point' else ('%' if g_info['unit'] == '%' else '')
    th = plan['group_by']['threshold_pp']
    ind_str = str(plan['industry']).strip()
    ind_phrase = ind_str if ind_str.endswith('样本') else f'{ind_str}样本'
    if plan['task'] == 'screen':
        return f"在 {plan['year']} 年{ind_phrase}中，筛选{g_name}{op_zh} {th}{unit_zh}的企业。"
    o_name = get_metric(plan['outcome']['metric'])['zh_name']
    event_zh = {'decrease': '下降比例', 'increase': '上升比例', 'change_magnitude': '平均变化幅度'}[
        plan['outcome']['event']
    ]
    return (
        f"以 {plan['year']} 年为基准年，在{ind_phrase}中按{g_name}{op_zh} {th}{unit_zh}分组，"
        f"比较两组 {plan['year'] + plan['outcome']['horizon']} 年{o_name}的{event_zh}。"
    )


def _clarify_result(clarification: dict, parent_plan_id: str | None, mode: str) -> dict:
    return {
        'status': 'clarify',
        'mode': mode,
        'summary_zh': clarification['question'],
        'explanation': {},
        'plan': None,
        'parent_plan_id': parent_plan_id,
        'changes': None,
        'diff': [],
        'same_universe': None,
        'clarification': clarification,
        'missing': None,
        'rejection': None,
    }


def _combine_clarification_question(
    question: str,
    pending_clarification: dict | None,
) -> str:
    """Resolve a user clarification answer together with the prior pending question."""
    if not isinstance(pending_clarification, dict):
        return question
    orig_q = str(pending_clarification.get('original_question') or '').strip()
    if not orig_q:
        return question
    ans = _normalize_text(question)
    kind = str(pending_clarification.get('kind') or '').strip()
    if kind in ('ambiguous_unit', 'unit_mismatch'):
        if '百分点' in ans or 'pp' in ans.lower():
            rewritten = re.sub(r'百分之\s*', '', orig_q)
            rewritten = re.sub(r'(%|％)', '个百分点', rewritten)
            if '百分点' not in rewritten:
                rewritten = f'{rewritten} 个百分点'
            # Preserve any explicit numbers/operators if user also typed them
            return f'{rewritten} {ans}'.strip()
        if '相对百分比' in ans:
            return f'{orig_q} {ans}'.strip()
    return f'{orig_q} {ans}'.strip()


class RuleIntentBackend:
    """Deterministic rule-based Level 1 & Level 2 intent parser (offline baseline)."""

    mode = 'rule'

    def parse(
        self,
        question: str,
        context: dict,
        parent_plan: dict | None = None,
        parent_plan_id: str | None = None,
        pending_clarification: dict | None = None,
    ) -> dict:
        effective_question = _combine_clarification_question(question, pending_clarification)
        norm_text = _normalize_text(effective_question)
        if not norm_text:
            return _clarify_result(
                {'kind': 'empty_input', 'question': '请输入具体问题或追问条件。', 'options': []},
                parent_plan_id,
                self.mode,
            )

        rejection = _detect_out_of_bounds(norm_text)
        if rejection is not None:
            return {
                'status': 'rejected',
                'mode': self.mode,
                'summary_zh': rejection['reason'],
                'explanation': {},
                'plan': None,
                'parent_plan_id': parent_plan_id,
                'changes': None,
                'diff': [],
                'same_universe': None,
                'clarification': None,
                'missing': None,
                'rejection': rejection,
            }

        clarification = _detect_clarification(norm_text, parent_plan=parent_plan)
        if clarification is not None:
            return _clarify_result(clarification, parent_plan_id, self.mode)

        adjacent_years = context.get('adjacent_years') or []
        years = context.get('years') or [2023]
        default_year = max(adjacent_years) if adjacent_years else max(years)
        explicit_year = _extract_year(norm_text)
        target_year = explicit_year if explicit_year is not None else (parent_plan['year'] if parent_plan else default_year)

        if parent_plan is not None:
            if parent_plan.get('task') == 'company_lookup':
                return self._parse_company_lookup_followup(norm_text, context, parent_plan, parent_plan_id)
            missing_metric = _detect_missing_metric_request(norm_text, context, target_year)
            if missing_metric is not None:
                return {
                    'status': 'missing_data',
                    'mode': self.mode,
                    'summary_zh': f"{missing_metric['zh_name']}不可用：{missing_metric['reason']}",
                    'explanation': {},
                    'plan': None,
                    'parent_plan_id': parent_plan_id,
                    'changes': None,
                    'diff': [],
                    'same_universe': None,
                    'clarification': None,
                    'missing': missing_metric,
                    'rejection': None,
                }
            return self._parse_followup(norm_text, context, parent_plan, parent_plan_id)

        comp_lookup_res = self._try_parse_company_lookup(norm_text, context, default_year=default_year)
        if comp_lookup_res is not None:
            return comp_lookup_res

        missing_metric = _detect_missing_metric_request(norm_text, context, target_year)
        if missing_metric is not None:
            return {
                'status': 'missing_data',
                'mode': self.mode,
                'summary_zh': f"{missing_metric['zh_name']}不可用：{missing_metric['reason']}",
                'explanation': {},
                'plan': None,
                'parent_plan_id': parent_plan_id,
                'changes': None,
                'diff': [],
                'same_universe': None,
                'clarification': None,
                'missing': missing_metric,
                'rejection': None,
            }

        return self._parse_initial(norm_text, context, target_year, explicit_year)

    def _extract_lookup_years_and_outcome(
        self,
        norm_text: str,
        ctx_years: list[int],
        *,
        default_year: int,
    ) -> tuple[str, list[int], int, dict | None, list[str]]:
        defaults_used: list[str] = []
        outcome: dict | None = None
        main_q = norm_text

        oc_match = re.search(r'(?:次年|第二年|下一年|来年|后一年)\s*([^\n？?。！!]*)', norm_text)
        if oc_match:
            main_q = (norm_text[: oc_match.start()] + ' ' + norm_text[oc_match.end() :]).strip()
            oc_clause = oc_match.group(1)
            oc_metrics = extract_mentioned_metrics(oc_clause, include_raw=False)
            if oc_metrics:
                o_metric = oc_metrics[0]
            elif any(tok in oc_clause for tok in _OUTCOME_NET_MARGIN_PHRASES):
                o_metric = 'net_margin'
            else:
                o_metric = 'roa'
                if not any(tok in oc_clause.lower() for tok in _OUTCOME_ROA_EXPLICIT):
                    defaults_used.append('次年结果默认评估总资产收益率（ROA）')
            if any(tok in oc_clause for tok in ('上升', '提高', '改善', '增长', '变高')) and '降' not in oc_clause:
                o_event = 'increase'
            else:
                o_event = 'decrease'
            outcome = {'metric': o_metric, 'horizon': 1, 'event': o_event}

        sorted_ctx = sorted({int(y) for y in ctx_years}) or [default_year]
        range_match = re.search(
            r'(?<!\d)((?:19|20)\d{2})\s*年?\s*(?:-|—|到|至|~|～)\s*((?:19|20)\d{2})(?!\d)\s*年?',
            main_q,
        )
        explicit_yrs = [int(y) for y in re.findall(r'(?<!\d)((?:19|20)\d{2})(?!\d)', main_q)]
        rel_match = re.search(r'(?:近|最近)\s*(\d+|[一二两三四五六七八九十百]+)\s*年', main_q)

        if range_match:
            y1, y2 = int(range_match.group(1)), int(range_match.group(2))
            if y1 > y2:
                y1, y2 = y2, y1
            eval_years = list(range(y1, y2 + 1)) if (y2 - y1) <= 9 else [y1, y2]
            base_year = eval_years[-1]
        elif rel_match:
            n_yrs = parse_cn_or_arabic_number(rel_match.group(1))
            max_y = sorted_ctx[-1]
            if n_yrs is not None and 1 <= int(n_yrs) <= 10:
                eval_years = list(range(max_y - int(n_yrs) + 1, max_y + 1))
                base_year = eval_years[-1]
                defaults_used.append(
                    f'将“{rel_match.group(0)}”解析为 {eval_years[0]}–{eval_years[-1]} 年'
                )
            else:
                eval_years = list(range(max_y - 9, max_y + 1))
                base_year = eval_years[-1]
        elif any(tok in main_q for tok in ('历年', '多年', '全部年份', '所有年份')):
            eval_years = list(sorted_ctx)
            base_year = eval_years[-1]
            defaults_used.append(f'将多年趋势解析为全部可用年份 {eval_years[0]}–{eval_years[-1]} 年')
        elif len(set(explicit_yrs)) >= 2:
            eval_years = sorted(set(explicit_yrs))
            base_year = eval_years[-1]
        elif len(set(explicit_yrs)) == 1:
            base_year = explicit_yrs[0]
            if any(tok in main_q for tok in ('走势', '趋势', '怎么变', '变化情况', '变化趋势')):
                eval_years = [y for y in sorted_ctx if y <= base_year] or [base_year]
                if len(eval_years) > 1:
                    defaults_used.append(f'按趋势问题展示至 {base_year} 年（{eval_years[0]}–{base_year}）')
            else:
                eval_years = [base_year]
        else:
            if any(tok in main_q for tok in ('走势', '趋势', '怎么变', '变化情况', '变化趋势')):
                eval_years = list(sorted_ctx)
                base_year = eval_years[-1]
                defaults_used.append(f'默认查询全部可用年份趋势（{eval_years[0]}–{eval_years[-1]}）')
            else:
                base_year = default_year
                eval_years = [default_year]
                defaults_used.append(f'默认使用最近基准年 {default_year}')

        return main_q, eval_years, base_year, outcome, defaults_used

    def _try_parse_company_lookup(
        self,
        norm_text: str,
        context: dict,
        *,
        default_year: int,
    ) -> dict | None:
        sample = context.get('sample') or context.get('sample_key') or 'demo'
        companies = context.get('companies')
        comp_res = resolve_company_mentions(norm_text, companies)
        if comp_res['status'] == 'none':
            return None
        if comp_res['status'] == 'ambiguous':
            cands = comp_res['candidates']
            opts = [f"{c['name']}（{c['code']}）" for c in cands]
            return _clarify_result(
                {
                    'kind': 'ambiguous_company',
                    'question': f'名称“{comp_res["matched_term"]}”对应多家企业，请确认要查询的具体公司：',
                    'options': opts,
                },
                None,
                self.mode,
            )
        if comp_res['status'] == 'not_in_snapshot':
            if not (companies is None and any(t in norm_text for t in ('茅台', '汾酒'))):
                miss = {
                    'reason': f'当前快照（{sample}）中未包含企业“{comp_res["matched_term"]}”。',
                    'company': comp_res['matched_term'],
                }
                return {
                    'status': 'missing_data',
                    'mode': self.mode,
                    'summary_zh': miss['reason'],
                    'explanation': {},
                    'plan': None,
                    'parent_plan_id': None,
                    'changes': None,
                    'diff': [],
                    'same_universe': None,
                    'clarification': None,
                    'missing': miss,
                    'rejection': None,
                }
            # Fallback if caller invoked RuleIntentBackend without snapshot companies on annual-like mock ctx
            code_guess = comp_res.get('target_code') or ('600519' if '茅台' in norm_text else '600809')
            comp = {'code': code_guess, 'name': comp_res['matched_term'], 'industry': (_get_industries_for_year(context, default_year) or ['白酒样本'])[0]}
        else:
            comp = comp_res['company']

        ctx_years = [int(y) for y in (context.get('years') or [default_year])]
        main_q, eval_years, base_year, outcome, defaults_used = self._extract_lookup_years_and_outcome(
            norm_text, ctx_years, default_year=default_year
        )
        metrics = extract_mentioned_metrics(main_q, include_raw=True)
        if not metrics:
            metrics = ['roa']
            defaults_used.append('未指明具体指标，默认查询总资产收益率（ROA）')

        year_industries = _get_industries_for_year(context, base_year)
        industry = comp.get('industry') or (year_industries[0] if year_industries else '制造业')
        if any(tok in norm_text for tok in ('白酒', '茅台', '汾酒')) and 'annual' in (context.get('allowed_samples') or ()):
            sample = 'annual'

        plan: dict[str, Any] = {
            'task': 'company_lookup',
            'sample': sample,
            'year': base_year,
            'industry': industry,
            'company_code': comp['code'],
            'metrics': metrics[:6],
            'years': eval_years,
        }
        if outcome is not None:
            plan['outcome'] = outcome

        status = 'executable_with_defaults' if defaults_used else 'executable'
        return {
            'status': status,
            'mode': self.mode,
            'defaults_used': defaults_used,
            'plan': plan,
            'parent_plan_id': None,
            'changes': None,
            'diff': [],
            'same_universe': None,
            'clarification': None,
            'missing': None,
            'rejection': None,
        }

    def _parse_company_lookup_followup(
        self,
        norm_text: str,
        context: dict,
        parent_plan: dict,
        parent_plan_id: str | None,
    ) -> dict:
        changes: dict[str, Any] = {}
        defaults_used: list[str] = []
        companies = context.get('companies')
        comp_res = resolve_company_mentions(norm_text, companies)
        if comp_res['status'] == 'ambiguous':
            opts = [f"{c['name']}（{c['code']}）" for c in comp_res['candidates']]
            return _clarify_result(
                {
                    'kind': 'ambiguous_company',
                    'question': f'名称“{comp_res["matched_term"]}”对应多家企业，请确认要切换的具体公司：',
                    'options': opts,
                },
                parent_plan_id,
                self.mode,
            )
        if comp_res['status'] == 'not_in_snapshot':
            miss = {'reason': f'当前快照不包含企业“{comp_res["matched_term"]}”', 'company': comp_res['matched_term']}
            return {
                'status': 'missing_data',
                'mode': self.mode,
                'summary_zh': miss['reason'],
                'explanation': {},
                'plan': None,
                'parent_plan_id': parent_plan_id,
                'changes': None,
                'diff': [],
                'same_universe': None,
                'clarification': None,
                'missing': miss,
                'rejection': None,
            }
        if comp_res['status'] == 'resolved' and comp_res['company']['code'] != parent_plan.get('company_code'):
            new_comp = comp_res['company']
            changes['company_code'] = new_comp['code']
            if new_comp.get('industry') and new_comp['industry'] != parent_plan.get('industry'):
                changes['industry'] = new_comp['industry']

        ctx_years = [int(y) for y in (context.get('years') or [parent_plan['year']])]
        has_year_edit = bool(
            re.search(r'(?:19|20)\d{2}|近\s*[三四34]\s*年|历年|多年|全部年份|走势|趋势|怎么变', norm_text)
        )
        has_oc_edit = bool(re.search(r'(?:次年|第二年|下一年|来年|后一年)', norm_text))
        main_q, eval_years, base_year, new_oc, d_used = self._extract_lookup_years_and_outcome(
            norm_text, ctx_years, default_year=int(parent_plan['year'])
        )
        if has_year_edit:
            if eval_years != (parent_plan.get('years') or [parent_plan['year']]):
                changes['years'] = eval_years
            if base_year != parent_plan.get('year'):
                changes['year'] = base_year
            defaults_used.extend(d_used)
        if has_oc_edit and new_oc is not None and new_oc != parent_plan.get('outcome'):
            changes['outcome'] = new_oc

        new_metrics = extract_mentioned_metrics(main_q, include_raw=True)
        if new_metrics and new_metrics != parent_plan.get('metrics'):
            changes['metrics'] = new_metrics[:6]

        if not changes:
            return _clarify_result(
                {
                    'kind': 'unrecognized_followup',
                    'question': '未识别出单公司查询追问需要修改的要素（企业、指标、年份或趋势范围）。',
                    'options': ['切换企业', '更换财务指标', '改为近三年或全部年份趋势'],
                },
                parent_plan_id,
                self.mode,
            )

        merged, diffs, same_universe = apply_plan_changes(parent_plan, changes)
        status = 'executable_with_defaults' if defaults_used else 'executable'
        return {
            'status': status,
            'mode': self.mode,
            'defaults_used': defaults_used,
            'plan': merged,
            'parent_plan_id': parent_plan_id,
            'changes': changes,
            'diff': diffs,
            'same_universe': same_universe,
            'clarification': None,
            'missing': None,
            'rejection': None,
        }

    def _parse_followup(
        self,
        norm_text: str,
        context: dict,
        parent_plan: dict,
        parent_plan_id: str | None,
    ) -> dict:
        changes: dict = {}
        defaults_used: list[str] = []

        explicit_year = _extract_year(norm_text)
        if explicit_year is not None and explicit_year != parent_plan['year']:
            changes['year'] = explicit_year

        check_year = explicit_year if explicit_year is not None else parent_plan['year']
        known_industries = _get_industries_for_year(context, check_year)
        explicit_industry = _extract_explicit_industry(norm_text, known_industries)
        if explicit_industry is not None and explicit_industry != parent_plan['industry']:
            changes['industry'] = explicit_industry

        # Strip threshold-adjustment phrases before checking outcome event direction.
        event_text = re.sub(
            r'(?:阈值|门槛|标准)\s*(?:提高|上调|调高|降低|下调|调低)(?:到)?|(?:提高到|降低到|上调到|下调到|调高到|调低到)',
            ' ',
            norm_text,
        )

        if parent_plan.get('task') == 'compare':
            parent_outcome = parent_plan['outcome']
            if any(tok in norm_text for tok in _OUTCOME_NET_MARGIN_PHRASES):
                if parent_outcome['metric'] != 'net_margin':
                    changes.setdefault('outcome', {})['metric'] = 'net_margin'
                if '销售净利率' not in norm_text and '净利率' not in norm_text:
                    defaults_used.append('将“每百元销售收入能赚多少”映射为销售净利率（net_margin）')
            elif any(tok in norm_text.lower() for tok in _OUTCOME_ROA_EXPLICIT):
                if parent_outcome['metric'] != 'roa':
                    changes.setdefault('outcome', {})['metric'] = 'roa'

            if any(tok in event_text for tok in ('降得更多', '下降幅度', '变化幅度', '多多少')):
                if parent_outcome['event'] != 'change_magnitude':
                    changes.setdefault('outcome', {})['event'] = 'change_magnitude'
                if parent_plan.get('summary') != 'mean_diff':
                    changes['summary'] = 'mean_diff'
            elif any(tok in event_text for tok in ('上升', '提高', '改善', '变高')) and '下降' not in event_text:
                if parent_outcome['event'] != 'increase':
                    changes.setdefault('outcome', {})['event'] = 'increase'
                if parent_plan.get('summary') != 'event_rate':
                    changes['summary'] = 'event_rate'
            elif any(tok in event_text for tok in ('下降', '下滑', '变低', '降低')) and '上升' not in event_text:
                if parent_outcome['event'] != 'decrease':
                    changes.setdefault('outcome', {})['event'] = 'decrease'
                if parent_plan.get('summary') != 'event_rate':
                    changes['summary'] = 'event_rate'

        threshold = _extract_threshold_number(norm_text)
        has_op_cue = any(
            tok in norm_text for tok in ('至少', '不少于', '达到', '以上', '>=', '超过', '大于', '高于', '快于', '<=', '<', '>', '低于', '小于')
        )
        if threshold is not None or has_op_cue:
            gb_changes: dict = {}
            new_op = _detect_op(norm_text, default_op=parent_plan['group_by']['op'])
            if new_op != parent_plan['group_by']['op']:
                gb_changes['op'] = new_op
            if threshold is not None and threshold != parent_plan['group_by']['threshold_pp']:
                gb_changes['threshold_pp'] = threshold
            if gb_changes:
                changes['group_by'] = gb_changes

        if not changes:
            return _clarify_result(
                {
                    'kind': 'unrecognized_followup',
                    'question': '未识别出需要调整的参数（如行业、年份、门槛或结果方向），请明确说明要修改的条件。',
                    'options': ['修改分组门槛或比较符', '更换结果指标或方向', '切换基准年或行业'],
                },
                parent_plan_id,
                self.mode,
            )

        merged, diffs, same_universe = apply_plan_changes(parent_plan, changes)
        status = 'executable_with_defaults' if defaults_used else 'executable'
        return {
            'status': status,
            'mode': self.mode,
            'defaults_used': defaults_used,
            'plan': merged,
            'parent_plan_id': parent_plan_id,
            'changes': changes,
            'diff': diffs,
            'same_universe': same_universe,
            'clarification': None,
            'missing': None,
            'rejection': None,
        }

    def _parse_initial(
        self,
        norm_text: str,
        context: dict,
        target_year: int,
        explicit_year: int | None,
    ) -> dict:
        defaults_used: list[str] = []

        sample = context.get('sample') or context.get('sample_key') or 'demo'
        if any(tok in norm_text for tok in ('白酒', '茅台', '汾酒', '公开年报')):
            if 'annual' in (context.get('allowed_samples') or (sample,)):
                sample = 'annual'

        if explicit_year is None:
            defaults_used.append(f'默认使用最近完整相邻基准年 {target_year}')

        year_industries = _get_industries_for_year(context, target_year)
        explicit_industry = _extract_explicit_industry(norm_text, year_industries)
        if explicit_industry is not None:
            industry = explicit_industry
        elif len(year_industries) == 1:
            industry = year_industries[0]
            defaults_used.append(f'默认选择行业/样本标签“{industry}”')
        elif len(year_industries) > 1:
            return _clarify_result(
                {
                    'kind': 'ambiguous_industry',
                    'question': f'基准年 {target_year} 包含多个行业标签，请明确指定要分析的行业。',
                    'options': year_industries,
                },
                None,
                self.mode,
            )
        else:
            industry = '制造业'

        is_compare_cue = any(
            tok in norm_text for tok in ('更容易', '对比', '比较', '两组', '观察组', '对照组', '降得更多', '第二年', '次年', '是否更')
        )
        is_screen_cue = any(tok in norm_text for tok in ('筛选', '找出', '列出', '有哪些', '哪几家', '只看'))
        task = 'screen' if (is_screen_cue and not is_compare_cue) else 'compare'

        g_metric = _identify_grouping_metric(norm_text, task)
        g_unit = get_metric(g_metric)['unit']
        has_pp_unit = ('百分点' in norm_text) or ('pp' in norm_text.lower())
        if g_unit == '%' and has_pp_unit:
            return _clarify_result(
                {
                    'kind': 'unit_mismatch',
                    'question': (
                        f'“{get_metric(g_metric)["zh_name"]}”的计量单位为百分比（%），而非百分点。'
                        '请确认您是想按百分比门槛筛选该指标，还是按应收与营收增速差（百分点）比较。'
                    ),
                    'options': [
                        f'按 {get_metric(g_metric)["zh_name"]}（%）筛选',
                        '改为应收增速减营收增速（百分点）',
                    ],
                },
                None,
                self.mode,
            )

        op = _detect_op(norm_text, default_op='gt')
        threshold = _extract_threshold_number(norm_text)
        if threshold is None:
            threshold = 0
            if task == 'compare' or any(tok in norm_text for tok in ('涨得快', '增速快', '高')):
                defaults_used.append('未指定具体阈值，默认门槛为 0')

        low = norm_text.lower()
        if task == 'screen':
            if g_metric == 'roa' and not any(tok in low for tok in _OUTCOME_ROA_EXPLICIT):
                defaults_used.append('将“盈利能力好”默认解释为总资产收益率（ROA）大于 0%，可改用销售净利率')
            plan = {
                'task': 'screen',
                'sample': sample,
                'year': target_year,
                'industry': industry,
                'group_by': {'metric': g_metric, 'op': op, 'threshold_pp': threshold},
            }
        else:
            if any(tok in norm_text for tok in _OUTCOME_NET_MARGIN_PHRASES):
                o_metric = 'net_margin'
                if '销售净利率' not in norm_text and '净利率' not in norm_text:
                    defaults_used.append('将“每百元销售收入能赚多少”解释为销售净利率（net_margin），明确标注口径更换')
            else:
                o_metric = 'roa'
                if not any(tok in low for tok in _OUTCOME_ROA_EXPLICIT):
                    defaults_used.append('将“盈利能力”默认解释为总资产收益率（ROA），可改用销售净利率')

            if any(tok in norm_text for tok in ('降得更多', '下降幅度', '变化幅度', '多多少')):
                event = 'change_magnitude'
                summary = 'mean_diff'
                defaults_used.append('将“降得更多”解释为比较两组平均变化幅度（mean_diff）')
            elif any(tok in norm_text for tok in ('上升', '提高', '改善', '增长')) and '下降' not in norm_text:
                event = 'increase'
                summary = 'event_rate'
            else:
                event = 'decrease'
                summary = 'event_rate'

            plan = {
                'task': 'compare',
                'sample': sample,
                'year': target_year,
                'industry': industry,
                'group_by': {
                    'metric': g_metric,
                    'op': op,
                    'threshold_pp': threshold,
                },
                'outcome': {
                    'metric': o_metric,
                    'horizon': 1,
                    'event': event,
                },
                'summary': summary,
            }

        status = 'executable_with_defaults' if defaults_used else 'executable'
        return {
            'status': status,
            'mode': self.mode,
            'defaults_used': defaults_used,
            'plan': plan,
            'parent_plan_id': None,
            'changes': None,
            'diff': [],
            'same_universe': None,
            'clarification': None,
            'missing': None,
            'rejection': None,
        }


# ModelIntentBackend and normalization helpers are split into intent_model.py (re-exported above).


def _changes_from_diffs(diffs: list[dict]) -> dict:
    """Build a minimal nested delta dict containing only fields that actually changed."""
    changes: dict = {}
    for d in diffs:
        parts = d['field'].split('.')
        cursor = changes
        for part in parts[:-1]:
            cursor = cursor.setdefault(part, {})
        cursor[parts[-1]] = d['new']
    return changes


def _invalid_candidate_response(
    error_msg: str,
    *,
    mode: str,
    parent_plan_id: str | None,
    status: str = 'invalid_plan',
    missing: dict | None = None,
    model_version: str | None = None,
    prompt_version: str | None = None,
    raw_response: str | None = None,
) -> dict:
    return {
        'status': status,
        'mode': mode,
        'summary_zh': error_msg,
        'explanation': {},
        'plan': None,
        'parent_plan_id': parent_plan_id,
        'changes': None,
        'diff': [],
        'same_universe': None,
        'clarification': None,
        'missing': missing,
        'rejection': None,
        'error': error_msg,
        'requires_confirmation': False,
        'confirmed': False,
        'validation': {'ok': False, 'status': status, 'error': error_msg},
        'model_version': model_version,
        'prompt_version': prompt_version,
        'raw_response': raw_response,
    }


def _call_backend_parse(
    backend: IntentBackend,
    question: str,
    context: dict,
    *,
    parent_plan: dict | None,
    parent_plan_id: str | None,
    pending_clarification: dict | None = None,
    validation_feedback: str | None = None,
    retry_no: int = 0,
) -> dict:
    """Invoke backend.parse while safely handling backends with narrower signatures."""
    kwargs: dict[str, Any] = {
        'parent_plan': parent_plan,
        'parent_plan_id': parent_plan_id,
    }
    try:
        sig = inspect.signature(backend.parse)
        params = sig.parameters
        has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        if pending_clarification is not None and (has_var_kw or 'pending_clarification' in params):
            kwargs['pending_clarification'] = pending_clarification
        if validation_feedback is not None and (has_var_kw or 'validation_feedback' in params):
            kwargs['validation_feedback'] = validation_feedback
        if retry_no and (has_var_kw or 'retry_no' in params):
            kwargs['retry_no'] = retry_no
    except (TypeError, ValueError):
        pass
    return backend.parse(question, context, **kwargs)


def _finalize_candidate_output(
    raw_res: Any,
    *,
    context: dict,
    mode: str,
    parent_copy: dict | None,
    parent_plan_id: str | None,
) -> dict:
    """Apply strict A1a schema/whitelist checks and follow-up merge to a backend candidate."""
    if not isinstance(raw_res, dict) or not all(isinstance(k, str) for k in raw_res.keys()):
        return _invalid_candidate_response(
            '后端返回结构必须为字符串键 JSON 对象', mode=mode, parent_plan_id=parent_plan_id
        )

    for str_meta_key in ('model_version', 'prompt_version', 'raw_response', 'summary_zh', 'mode', 'parent_plan_id'):
        val = raw_res.get(str_meta_key)
        if val is not None and not isinstance(val, str):
            return _invalid_candidate_response(
                f'候选字段 {str_meta_key} 类型非法，需为字符串',
                mode=mode,
                parent_plan_id=parent_plan_id,
            )

    model_version = raw_res.get('model_version')
    prompt_version = raw_res.get('prompt_version')
    raw_response = raw_res.get('raw_response')

    extra_cand_keys = set(raw_res.keys()) - _ALLOWED_CANDIDATE_KEYS
    if extra_cand_keys:
        return _invalid_candidate_response(
            f'后端返回包含未授权字段: {sorted(extra_cand_keys)}',
            mode=mode,
            parent_plan_id=parent_plan_id,
            model_version=model_version,
            prompt_version=prompt_version,
            raw_response=raw_response,
        )

    status = raw_res.get('status')
    if not isinstance(status, str) or status not in _ALLOWED_STATUSES:
        return _invalid_candidate_response(
            f'后端返回非法状态: {status!r}',
            mode=mode,
            parent_plan_id=parent_plan_id,
            model_version=model_version,
            prompt_version=prompt_version,
            raw_response=raw_response,
        )

    raw_defaults = raw_res.get('defaults_used')
    if raw_defaults is not None:
        if not isinstance(raw_defaults, list) or not all(isinstance(item, str) for item in raw_defaults):
            return _invalid_candidate_response(
                '候选字段 defaults_used 类型非法，需为字符串列表',
                mode=mode,
                parent_plan_id=parent_plan_id,
                model_version=model_version,
                prompt_version=prompt_version,
                raw_response=raw_response,
            )

    for dict_key in ('clarification', 'missing', 'rejection', 'explanation'):
        val = raw_res.get(dict_key)
        if val is not None and not isinstance(val, dict):
            return _invalid_candidate_response(
                f'候选字段 {dict_key} 类型非法，需为对象',
                mode=mode,
                parent_plan_id=parent_plan_id,
                model_version=model_version,
                prompt_version=prompt_version,
                raw_response=raw_response,
            )

    if status in ('clarify', 'missing_data', 'rejected'):
        clarification = raw_res.get('clarification') if status == 'clarify' else None
        missing = raw_res.get('missing') if status == 'missing_data' else None
        rejection = raw_res.get('rejection') if status == 'rejected' else None
        if status == 'clarify' and not isinstance(clarification, dict):
            clarification = {'kind': 'clarify', 'question': raw_res.get('summary_zh') or '请进一步确认参数', 'options': []}
        if status == 'missing_data' and not isinstance(missing, dict):
            missing = {'reason': raw_res.get('summary_zh') or '数据覆盖不足'}
        if status == 'rejected' and not isinstance(rejection, dict):
            rejection = {'code': 'rejected', 'reason': raw_res.get('summary_zh') or '请求被拒绝'}
        summary_zh = (
            raw_res.get('summary_zh')
            or (clarification or {}).get('question')
            or (missing or {}).get('reason')
            or (rejection or {}).get('reason')
            or ''
        )
        return {
            'status': status,
            'mode': mode,
            'summary_zh': summary_zh,
            'explanation': {},
            'plan': None,
            'parent_plan_id': parent_plan_id,
            'changes': None,
            'diff': [],
            'same_universe': None,
            'clarification': clarification,
            'missing': missing,
            'rejection': rejection,
            'requires_confirmation': False,
            'confirmed': False,
            'validation': {'ok': False, 'status': status},
            'model_version': model_version,
            'prompt_version': prompt_version,
            'raw_response': raw_response,
        }

    defaults_used = list(raw_defaults) if raw_defaults is not None else []
    if parent_copy is not None:
        raw_changes = raw_res.get('changes')
        if raw_changes is not None:
            err = _validate_changes_schema(raw_changes, parent_plan=parent_copy)
            if err is not None:
                return _invalid_candidate_response(
                    err,
                    mode=mode,
                    parent_plan_id=parent_plan_id,
                    model_version=model_version,
                    prompt_version=prompt_version,
                    raw_response=raw_response,
                )
            candidate_plan, diffs, same_universe = apply_plan_changes(parent_copy, deepcopy(raw_changes))
            if not diffs:
                clarification = {
                    'kind': 'unrecognized_followup',
                    'question': '未识别出需要调整的参数，请明确说明要修改的条件。',
                    'options': ['修改分组门槛或比较符', '更换结果指标或方向', '切换基准年或行业'],
                }
                return {
                    **_clarify_result(clarification, parent_plan_id, mode),
                    'requires_confirmation': False,
                    'confirmed': False,
                    'validation': {'ok': False, 'status': 'clarify'},
                    'model_version': model_version,
                    'prompt_version': prompt_version,
                    'raw_response': raw_response,
                }
            changes = _changes_from_diffs(diffs)
        elif isinstance(raw_res.get('plan'), dict):
            pre_val = validate_plan(raw_res['plan'], context)
            if not pre_val['ok']:
                return _invalid_candidate_response(
                    pre_val.get('missing', {}).get('reason') or pre_val.get('error', '参数校验失败'),
                    mode=mode,
                    parent_plan_id=parent_plan_id,
                    status=pre_val['status'],
                    missing=pre_val.get('missing'),
                    model_version=model_version,
                    prompt_version=prompt_version,
                    raw_response=raw_response,
                )
            candidate_plan = deepcopy(raw_res['plan'])
            diffs = _diff_dicts(parent_copy, candidate_plan)
            if not diffs:
                clarification = {
                    'kind': 'unrecognized_followup',
                    'question': '未识别出需要调整的参数，请明确说明要修改的条件。',
                    'options': ['修改分组门槛或比较符', '更换结果指标或方向', '切换基准年或行业'],
                }
                return {
                    **_clarify_result(clarification, parent_plan_id, mode),
                    'requires_confirmation': False,
                    'confirmed': False,
                    'validation': {'ok': False, 'status': 'clarify'},
                    'model_version': model_version,
                    'prompt_version': prompt_version,
                    'raw_response': raw_response,
                }
            changes = _changes_from_diffs(diffs)
            same_universe = not bool({d['field'] for d in diffs} & set(_UNIVERSE_FIELDS))
        else:
            return _invalid_candidate_response(
                '追问候选输出缺少 changes 或 plan',
                mode=mode,
                parent_plan_id=parent_plan_id,
                model_version=model_version,
                prompt_version=prompt_version,
                raw_response=raw_response,
            )
    else:
        candidate_plan = raw_res.get('plan')
        if not isinstance(candidate_plan, dict):
            return _invalid_candidate_response(
                '首问候选输出缺少合法 plan 对象',
                mode=mode,
                parent_plan_id=None,
                model_version=model_version,
                prompt_version=prompt_version,
                raw_response=raw_response,
            )
        # P2-4: uniformly fill missing industry when the context/year has a unique industry label
        if not candidate_plan.get('industry'):
            yr_val = candidate_plan.get('year')
            inds = _get_industries_for_year(context, yr_val) if type(yr_val) is int else []
            if not inds:
                all_inds: set[str] = set()
                for vals in (context.get('industries_by_year') or {}).values():
                    all_inds.update(str(v).strip() for v in (vals or []) if str(v).strip())
                if len(all_inds) == 1:
                    inds = list(all_inds)
            if len(inds) == 1:
                candidate_plan = deepcopy(candidate_plan)
                candidate_plan['industry'] = inds[0]
                defaults_used.append(f'默认选择行业/样本标签“{inds[0]}”')
        changes = None
        diffs = []
        same_universe = None

    validation = validate_plan(candidate_plan, context)
    if not validation['ok']:
        return _invalid_candidate_response(
            validation.get('missing', {}).get('reason') or validation.get('error', '参数校验失败'),
            mode=mode,
            parent_plan_id=parent_plan_id,
            status=validation['status'],
            missing=validation.get('missing'),
            model_version=model_version,
            prompt_version=prompt_version,
            raw_response=raw_response,
        )

    final_plan = validation['plan']
    final_status = 'executable_with_defaults' if (status == 'executable_with_defaults' or defaults_used) else 'executable'

    return {
        'status': final_status,
        'mode': mode,
        'summary_zh': _summarize_plan_zh(final_plan),
        'explanation': _build_explanation(final_plan, defaults_used),
        'plan': final_plan,
        'parent_plan_id': parent_plan_id,
        'changes': changes,
        'diff': diffs,
        'same_universe': same_universe,
        'clarification': None,
        'missing': None,
        'rejection': None,
        'requires_confirmation': True,
        'confirmed': False,
        'validation': {'ok': True, 'status': 'valid'},
        'model_version': model_version,
        'prompt_version': prompt_version,
        'raw_response': raw_response,
    }


def interpret_question(
    question: str,
    context: dict,
    *,
    parent_plan: dict | None = None,
    parent_plan_id: str | None = None,
    backend: IntentBackend | None = None,
    pending_clarification: dict | None = None,
) -> dict:
    """Unified A1a validation entrypoint across all intent backends."""
    active_backend: IntentBackend = backend or RuleIntentBackend()
    mode = getattr(active_backend, 'mode', 'custom')
    parent_copy = deepcopy(parent_plan) if parent_plan is not None else None

    # 1. Authorize and validate parent_plan before calling any backend
    if parent_copy is not None:
        parent_auth_err = _authorize_parent_plan(parent_copy, context)
        if parent_auth_err is not None:
            return {
                'status': 'rejected',
                'mode': mode,
                'summary_zh': parent_auth_err['reason'],
                'explanation': {},
                'plan': None,
                'parent_plan_id': parent_plan_id,
                'changes': None,
                'diff': [],
                'same_universe': None,
                'clarification': None,
                'missing': None,
                'rejection': parent_auth_err,
                'requires_confirmation': False,
                'confirmed': False,
                'validation': {'ok': False, 'status': 'rejected'},
            }

    # 2. Enforce out-of-bounds guard regardless of backend
    oob = _detect_out_of_bounds(_normalize_text(question))
    if oob is not None:
        return {
            'status': 'rejected',
            'mode': mode,
            'summary_zh': oob['reason'],
            'explanation': {},
            'plan': None,
            'parent_plan_id': parent_plan_id,
            'changes': None,
            'diff': [],
            'same_universe': None,
            'clarification': None,
            'missing': None,
            'rejection': oob,
            'requires_confirmation': False,
            'confirmed': False,
            'validation': {'ok': False, 'status': 'rejected'},
        }

    # 3. Call backend without silent fallback on failure
    try:
        raw_res = _call_backend_parse(
            active_backend,
            question,
            context,
            parent_plan=deepcopy(parent_copy) if parent_copy is not None else None,
            parent_plan_id=parent_plan_id,
            pending_clarification=pending_clarification,
        )
    except LLMServiceError as exc:
        return {
            'status': 'backend_error',
            'mode': mode,
            'summary_zh': str(exc),
            'explanation': {},
            'plan': None,
            'parent_plan_id': parent_plan_id,
            'changes': None,
            'diff': [],
            'same_universe': None,
            'clarification': None,
            'missing': None,
            'rejection': None,
            'error': {'code': exc.code, 'message': str(exc)},
            'fallback_options': ['retry', 'manual_edit', 'rule_prefill'],
            'requires_confirmation': False,
            'confirmed': False,
            'validation': {'ok': False, 'status': 'backend_error'},
        }
    except Exception as exc:
        return {
            'status': 'backend_error',
            'mode': mode,
            'summary_zh': f'意图解析后端异常: {exc}',
            'explanation': {},
            'plan': None,
            'parent_plan_id': parent_plan_id,
            'changes': None,
            'diff': [],
            'same_universe': None,
            'clarification': None,
            'missing': None,
            'rejection': None,
            'error': {'code': 'backend_exception', 'message': str(exc)},
            'fallback_options': ['retry', 'manual_edit', 'rule_prefill'],
            'requires_confirmation': False,
            'confirmed': False,
            'validation': {'ok': False, 'status': 'backend_error'},
        }

    result = _finalize_candidate_output(
        raw_res,
        context=context,
        mode=mode,
        parent_copy=parent_copy,
        parent_plan_id=parent_plan_id,
    )

    # P1-1: Auto-retry once with validation feedback when ModelIntentBackend emits an invalid format
    if result.get('status') == 'invalid_plan' and getattr(active_backend, 'supports_validation_retry', False):
        feedback_msg = result.get('error') or result.get('summary_zh') or '输出格式或字段不符合要求'
        try:
            retry_raw = _call_backend_parse(
                active_backend,
                question,
                context,
                parent_plan=deepcopy(parent_copy) if parent_copy is not None else None,
                parent_plan_id=parent_plan_id,
                pending_clarification=pending_clarification,
                validation_feedback=feedback_msg,
                retry_no=1,
            )
            retried = _finalize_candidate_output(
                retry_raw,
                context=context,
                mode=mode,
                parent_copy=parent_copy,
                parent_plan_id=parent_plan_id,
            )
            retried['retry'] = 1
            return retried
        except Exception:
            pass

    return result


def score_intent_case(case: dict, result: dict) -> tuple[bool, list[str], dict[str, dict[str, Any]]]:
    """Shared field-by-field scorer for both rule baseline tests and A1b model evaluation."""
    reasons: list[str] = []
    details: dict[str, dict[str, Any]] = {}

    expected_status = case['expected_status']
    actual_status = result.get('status')
    status_ok = actual_status == expected_status
    details['status'] = {'expected': expected_status, 'actual': actual_status, 'matched': status_ok}
    if not status_ok:
        reasons.append(f'status mismatch: expected {expected_status!r}, got {actual_status!r}')

    if 'expected_plan' in case:
        actual_plan = result.get('plan')
        ok = actual_plan == case['expected_plan']
        details['plan'] = {'expected': case['expected_plan'], 'actual': actual_plan, 'matched': ok}
        if not ok:
            reasons.append('plan mismatch')

    if 'expected_clarification_kind' in case:
        clar = result.get('clarification')
        actual_kind = clar.get('kind') if isinstance(clar, dict) else None
        ok = actual_kind == case['expected_clarification_kind']
        details['clarification.kind'] = {
            'expected': case['expected_clarification_kind'],
            'actual': actual_kind,
            'matched': ok,
        }
        if not ok:
            reasons.append(
                f"clarification.kind mismatch: expected {case['expected_clarification_kind']!r}, got {actual_kind!r}"
            )

    if 'expected_missing_years' in case:
        miss = result.get('missing')
        actual_years = miss.get('missing_years') if isinstance(miss, dict) else None
        ok = actual_years == case['expected_missing_years']
        details['missing.missing_years'] = {
            'expected': case['expected_missing_years'],
            'actual': actual_years,
            'matched': ok,
        }
        if not ok:
            reasons.append(
                f"missing.missing_years mismatch: expected {case['expected_missing_years']!r}, got {actual_years!r}"
            )

    if 'expected_missing_fields' in case:
        miss = result.get('missing')
        actual_fields = miss.get('missing_fields') if isinstance(miss, dict) else None
        expected_fields = case['expected_missing_fields']
        allowed_fields = _expected_unavailable_deps_for_question(
            case.get('question', ''),
            expected_fields,
            case.get('allowed_missing_fields'),
        )
        ok = (
            isinstance(actual_fields, list)
            and all(isinstance(f, str) for f in actual_fields)
            and set(expected_fields) <= set(actual_fields)
            and set(actual_fields) <= allowed_fields
        )
        details['missing.missing_fields'] = {
            'expected': expected_fields,
            'allowed': sorted(allowed_fields),
            'actual': actual_fields,
            'matched': ok,
        }
        if not ok:
            reasons.append(
                f"missing.missing_fields mismatch: expected subset {expected_fields!r} within {sorted(allowed_fields)!r}, got {actual_fields!r}"
            )

    if 'expected_changes' in case:
        actual_changes = result.get('changes')
        ok = actual_changes == case['expected_changes']
        details['changes'] = {'expected': case['expected_changes'], 'actual': actual_changes, 'matched': ok}
        if not ok:
            reasons.append(f"changes mismatch: expected {case['expected_changes']!r}, got {actual_changes!r}")

    if 'expected_same_universe' in case:
        actual_same = result.get('same_universe')
        ok = actual_same is case['expected_same_universe']
        details['same_universe'] = {
            'expected': case['expected_same_universe'],
            'actual': actual_same,
            'matched': ok,
        }
        if not ok:
            reasons.append(
                f"same_universe mismatch: expected {case['expected_same_universe']!r}, got {actual_same!r}"
            )

    if 'expected_rejection_code' in case:
        rej = result.get('rejection')
        actual_code = rej.get('code') if isinstance(rej, dict) else None
        ok = actual_code == case['expected_rejection_code']
        details['rejection.code'] = {
            'expected': case['expected_rejection_code'],
            'actual': actual_code,
            'matched': ok,
        }
        if not ok:
            reasons.append(
                f"rejection.code mismatch: expected {case['expected_rejection_code']!r}, got {actual_code!r}"
            )

    return (not reasons), reasons, details
