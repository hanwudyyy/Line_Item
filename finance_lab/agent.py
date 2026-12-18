"""C2 bounded research agent loop integrating methodology skills, C1 tools, and E1 evidence."""
from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from .dictionary import DICT_VERSION
from .evidence import _canonical_params_view, create_study, list_study_executions
from .llm_client import LLMClient, LLMServiceError
from .mandatory_checks import (
    MANDATORY_CHECKS_VERSION,
    find_existing_mandatory_run,
    run_task_mandatory_checks,
    save_mandatory_checks_run,
)
from .skills import SKILLS_VERSION, select_skills_for_stage, skills_manifest
from .storage import _authorize_snapshot, _connect, init_db
from .tools import (
    ALLOWED_TOOLS,
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT_SEC,
    ToolRunner,
    get_tool_schemas,
    validate_group_compare_params,
)

AGENT_PROMPT_VERSION = 'c2-agent-v3'
DEFAULT_MAX_EXTRA_ROUNDS = 3
DEFAULT_STUDY_MAX_CALLS = 12
DEFAULT_MANDATORY_THRESHOLDS = (10, 20)
SENSITIVITY_NARROWING_RATIO = 0.6

_AGENT_SYSTEM_PROMPT = """你是一个受控财报研究助手（C2 研究规划模块），只能输出一个 JSON 对象，禁止输出 Markdown 或解释性长文本。
必须严格遵守以下规则：
1. 只能从 tool_schemas 列出的白名单工具中挑选；禁止请求联网、读取本地任意文件、执行自由 SQL 或任意 Python 代码。
2. 调用 group_compare 时只允许使用唯一规范格式：params = {"plan": <primary_plan 的完整副本按需改动条件>, "exclude_codes": [<可选移除代码>]}。sample 只允许写在 plan 内部，禁止在 params 顶层放置 sample、exploratory、is_primary 或 parent_plan_id。
3. 数据中 observed=true 表示观察组，observed=false 表示对照组；父方案绑定、探索标记与数据权限均由程序自动管理。
4. 请认真阅读 completed_steps 中的工具观察摘要（统计量、样本数、缺失数、换组名单、comparable 口径判定、diff_emerged/both_zero 零值标记），并区分 failed_checks 中的请求格式失败（request_error）与真实统计反证。
5. 遇到不可估计（空组）、小样本（<=2 家）、不可比视角、重复方案或预算不足时，应调整方向或返回 action="stop"。

输出 JSON 格式：
{
  "action": "run_check" | "stop",
  "skill_id": "robustness_critique" | "eda" | "statistical_analysis" | "research_writing",
  "check_type": "可选检查类型标签",
  "reason": "用简短中文说明为什么要做这一步（或为什么停止）",
  "expected_criterion": "预期要检查的具体判据（仅 run_check 时填写）",
  "tool_name": "允许的工具名（仅 run_check 时填写）",
  "params": { ... }
}"""


def _count_study_calls(db_path: Path | str, study_id: str) -> int:
    """Count persisted tool calls (successes, retries, and audited rejections) for a study."""
    with _connect(db_path, read_only=True) as con:
        row = con.execute(
            '''SELECT COUNT(*)
               FROM calls c
               LEFT JOIN plans p ON p.plan_id = c.plan_id
               WHERE p.study_id = ? OR c.plan_id IN (?, ?)''',
            [study_id, f'AUDIT:{study_id}', f'TOOL:{study_id}'],
        ).fetchone()
    return int(row[0] or 0)


def _canonical_action_key(tool_name: str, params: dict) -> str:
    try:
        return json.dumps({'tool': tool_name, 'params': params}, sort_keys=True, ensure_ascii=False, default=str)
    except ValueError:
        return f'{tool_name}:{repr(params)}'


def _canonical_group_compare_key(
    snapshot_id: str,
    plan: dict,
    exclude_codes: list[str] | set[str] | None = None,
) -> str:
    """Build a normalized deduplication key stripping parent/primary wrapper fields."""
    canon_plan = _canonical_params_view(plan)
    norm_excludes = sorted({str(c).strip() for c in (exclude_codes or []) if str(c).strip()})
    payload = {
        'snapshot_id': snapshot_id,
        'plan': canon_plan,
        'exclude_codes': norm_excludes,
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def _build_per_company_summary(result_obj: dict) -> list[dict]:
    items = []
    for rec in result_obj.get('records') or []:
        items.append(
            {
                'code': rec['code'],
                'name': rec['name'],
                'observed': bool(rec.get('observed')),
                'metric_value': rec.get('gap_pp') if 'gap_pp' in rec else rec.get('metric_value'),
                'outcome_pct': rec.get('roa_pct') if 'roa_pct' in rec else rec.get('outcome_pct'),
                'next_outcome_pct': rec.get('next_roa_pct') if 'next_roa_pct' in rec else rec.get('next_outcome_pct'),
                'event_hit': bool(rec.get('event_hit', rec.get('down'))),
            }
        )
    return items


def _build_tool_output_summary(tool_name: str, res: dict) -> dict:
    """Build a bounded, informative observation summary for non-group_compare tool outputs."""
    if tool_name == 'describe':
        return {
            'metric': res.get('metric'),
            'unit': res.get('unit'),
            'year': res.get('year'),
            'industry': res.get('industry'),
            'valid_n': res.get('valid_n'),
            'excluded_n': res.get('excluded_n'),
            'stats': res.get('stats'),
            'extremes': res.get('extremes'),
        }
    if tool_name == 'query_data':
        return {
            'total_rows': res.get('total_rows'),
            'returned_rows': res.get('returned_rows'),
            'truncated': res.get('truncated'),
            'fields': res.get('fields'),
        }
    if tool_name == 'construct_variable':
        return {
            'name': res.get('name'),
            'role': res.get('role'),
            'unit': res.get('unit'),
            'valid_n': res.get('valid_n'),
            'excluded_n': res.get('excluded_n'),
        }
    if tool_name == 'plot':
        return {
            'chart_type': res.get('chart_type'),
            'result_id': res.get('result_id'),
            'table_sha256': res.get('table_sha256'),
            'table_rows': res.get('table_rows'),
        }
    return {
        k: v
        for k, v in res.items()
        if k in ('valid_n', 'excluded_n', 'stats', 'extremes', 'table_sha256', 'comparable')
    }


def _summarize_step_for_prompt(step: dict) -> dict:
    """Create a bounded step observation summary so the model can react to stats and comparability."""
    tool_name = step.get('tool_name')
    base: dict[str, Any] = {
        'step_no': step.get('step_no'),
        'round_no': step.get('round_no'),
        'tool_name': tool_name,
        'call_id': step.get('call_id'),
        'skill_id': step.get('skill_id'),
        'check_type': step.get('check_type'),
        'is_primary': step.get('is_primary'),
        'exploratory': step.get('exploratory'),
        'reason': step.get('reason'),
        'expected_criterion': step.get('expected_criterion'),
    }
    if tool_name == 'group_compare':
        base.update(
            {
                'plan_id': step.get('plan_id'),
                'result_id': step.get('result_id'),
                'groups': step.get('groups'),
                'group_diff_pp': step.get('group_diff_pp'),
                'empty_group': bool(step.get('empty_group')),
                'empty_groups': step.get('empty_groups') or [],
                'excluded_count': len(step.get('excluded') or {}),
                'moved_companies': step.get('moved_companies') or [],
                'removed_codes': step.get('removed_codes') or [],
                'requested_exclude_codes': step.get('requested_exclude_codes') or [],
                'unmatched_exclude_codes': step.get('unmatched_exclude_codes') or [],
                'partial_exclusion_warning': step.get('partial_exclusion_warning'),
                'comparison_status': step.get('comparison_status'),
            }
        )
        if 'comparison' in step:
            base['comparison'] = deepcopy(step['comparison'])
    elif 'output_summary' in step:
        base['output_summary'] = deepcopy(step['output_summary'])
    return base


def _validate_model_proposal(parsed: Any) -> tuple[bool, str | None, str | None]:
    """Validate model JSON response structure and field types before reading nested keys."""
    if not isinstance(parsed, dict):
        return False, 'invalid_proposal_type', '模型返回必须为 JSON 对象'
    action = parsed.get('action')
    if not isinstance(action, str) or action not in ('run_check', 'stop'):
        return False, 'invalid_agent_action', f'非法模型动作 action: {action!r}'

    for opt_str in ('skill_id', 'reason', 'expected_criterion', 'check_type', 'stop_reason'):
        if opt_str in parsed and parsed[opt_str] is not None and not isinstance(parsed[opt_str], str):
            return False, 'invalid_proposal_type', f'字段 {opt_str} 必须为字符串'

    if action == 'stop':
        return True, None, None

    tool_name = parsed.get('tool_name')
    if not isinstance(tool_name, str) or not tool_name.strip():
        return False, 'invalid_proposal_type', 'run_check 缺少有效的字符串 tool_name'

    params = parsed.get('params')
    if params is None:
        return True, None, None
    if not isinstance(params, dict):
        return False, 'invalid_proposal_type', f'工具参数 params 必须为 JSON 对象，收到 {type(params).__name__}'
    if 'plan' in params and params['plan'] is not None and not isinstance(params['plan'], dict):
        return False, 'invalid_proposal_type', 'params.plan 必须为 JSON 对象'
    return True, None, None


def _classify_comparison(comp_res: dict, check_meta: dict) -> tuple[str, dict]:
    """Classify a compare_results outcome into supporting, contrary, alternative, or inconclusive."""
    entry: dict[str, Any] = {
        'check_type': check_meta['check_type'],
        'reason': check_meta['reason'],
        'expected_criterion': check_meta['expected_criterion'],
        'skill_id': check_meta['skill_id'],
        'plan_id': check_meta['plan_id'],
        'result_id': check_meta['result_id'],
        'groups': check_meta.get('groups'),
        'empty_group': bool(check_meta.get('empty_group')),
        'empty_groups': check_meta.get('empty_groups') or [],
        'modification_hints': check_meta.get('modification_hints') or [],
        'comparable': comp_res.get('comparable'),
        'comparability_reason': comp_res.get('comparability_reason'),
        'estimand_differences': comp_res.get('estimand_differences') or [],
        'moved_companies': comp_res.get('moved_companies') or [],
        'added_codes': comp_res.get('added_codes') or [],
        'removed_codes': comp_res.get('removed_codes') or [],
        'requested_exclude_codes': check_meta.get('requested_exclude_codes') or [],
        'actual_removed_codes': comp_res.get('removed_codes') or [],
        'unmatched_exclude_codes': check_meta.get('unmatched_exclude_codes') or [],
        'partial_exclusion_warning': check_meta.get('partial_exclusion_warning'),
        'base_group_diff_pp': comp_res.get('base_group_diff_pp'),
        'compare_group_diff_pp': comp_res.get('compare_group_diff_pp'),
        'base_is_zero': comp_res.get('base_is_zero'),
        'compare_is_zero': comp_res.get('compare_is_zero'),
        'group_diff_change_pp': comp_res.get('group_diff_change_pp'),
        'direction_reversed': bool(comp_res.get('direction_reversed')),
        'diff_disappeared': bool(comp_res.get('diff_disappeared')),
        'diff_emerged': bool(comp_res.get('diff_emerged')),
        'both_zero': bool(comp_res.get('both_zero')),
        'compare_direction': comp_res.get('compare_direction'),
        'inconclusive_reason': None,
        'sensitivity_flag': None,
        'classification_note': None,
    }
    if not comp_res.get('comparable'):
        return 'alternative', entry

    if entry['requested_exclude_codes'] and not entry['removed_codes']:
        entry['inconclusive_reason'] = '请求排除指定企业但实际未移除任何有效样本，不可计入支持证据。'
        return 'inconclusive', entry

    base_diff = comp_res.get('base_group_diff_pp')
    comp_diff = comp_res.get('compare_group_diff_pp')
    if check_meta.get('empty_group') or comp_diff is None or base_diff is None:
        entry['inconclusive_reason'] = '当前条件下存在空组（无样本）或缺少有效差值，无法估计组间差异，禁止计入支持或反对证据。'
        return 'inconclusive', entry

    if comp_res.get('diff_emerged'):
        dir_label = '正值（观察组高于对照组）' if comp_res.get('compare_direction') == 'positive' else '负值（观察组低于对照组）'
        entry['sensitivity_flag'] = 'gap_emerged_from_zero'
        entry['classification_note'] = f'原样本主分析差值为 0，调整条件或移除样本后出现 {dir_label}，需检查敏感性，不能计为支持证据。'
        return 'contrary', entry

    if comp_res.get('both_zero'):
        entry['inconclusive_reason'] = '主分析与本次检查差值均为 0，仅说明本次检查未观察到差异，不作为独立支持佐证。'
        return 'inconclusive', entry

    if comp_res.get('direction_reversed') or comp_res.get('diff_disappeared'):
        return 'contrary', entry

    if base_diff != 0 and abs(comp_diff) < abs(base_diff) * SENSITIVITY_NARROWING_RATIO:
        entry['sensitivity_flag'] = 'gap_narrowed_below_60pct'
    return 'supporting', entry


def _select_stage_skills_for_prompt() -> list[dict]:
    """Select active EDA/primary/supplemental skill methods and counterexamples without leaking test cases."""
    selected: list[dict] = []
    seen: set[str] = set()
    for stage in ('explore', 'primary', 'supplemental'):
        for sk in select_skills_for_stage(stage):
            sid = sk['skill_id']
            if sid in seen:
                continue
            seen.add(sid)
            selected.append(
                {
                    'skill_id': sid,
                    'title': sk['title'],
                    'trigger': sk['trigger'],
                    'methods': sk['methods'],
                    'counterexamples': sk['counterexamples'],
                    'exit_conditions': sk['exit_conditions'],
                }
            )
    return selected


class ResearchAgent:
    """Bounded C2 research agent executing primary and exploratory analyses via C1 tools."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        session_id: str,
        snapshot_id: str,
        study_id: str | None = None,
        max_extra_rounds: int = DEFAULT_MAX_EXTRA_ROUNDS,
        max_calls: int = DEFAULT_STUDY_MAX_CALLS,
        timeout_sec: float = DEFAULT_TIMEOUT_SEC,
        max_retries: int = DEFAULT_MAX_RETRIES,
        llm_client: LLMClient | None = None,
        chart_dir: Path | str | None = None,
        fault_injector: Callable[[str, dict, int], None] | None = None,
        mandatory_thresholds: list[int | float] | tuple[int | float, ...] | None = None,
        run_task_mandatory: bool = False,
        budget_from_baseline: bool = False,
    ) -> None:
        if not session_id or not isinstance(session_id, str):
            raise ValueError('必须提供有效的 session_id')
        if not snapshot_id or not isinstance(snapshot_id, str):
            raise ValueError('必须提供有效的 snapshot_id')
        if max_extra_rounds < 0:
            raise ValueError('max_extra_rounds 不能为负数')
        if max_calls <= 0:
            raise ValueError('max_calls 必须为正整数')

        self.db_path = Path(db_path)
        self.session_id = session_id
        self.snapshot_id = snapshot_id
        self.study_id = study_id
        self.max_extra_rounds = int(max_extra_rounds)
        self.max_calls = int(max_calls)
        self.timeout_sec = float(timeout_sec)
        self.max_retries = int(max_retries)
        self.llm_client = llm_client
        self.chart_dir = Path(chart_dir) if chart_dir is not None else None
        self.fault_injector = fault_injector
        self.mandatory_thresholds = tuple(mandatory_thresholds) if mandatory_thresholds else ()
        self.run_task_mandatory = bool(run_task_mandatory)
        self.budget_from_baseline = bool(budget_from_baseline)
        self._budget_baseline = 0
        self.cancelled = False
        self.cancel_reason: str | None = None

        init_db(self.db_path)
        with _connect(self.db_path, read_only=True) as con:
            _authorize_snapshot(con, self.snapshot_id, session_id=self.session_id)
            if self.study_id is not None:
                row = con.execute(
                    'SELECT session_id, snapshot_id FROM studies WHERE study_id = ?',
                    [self.study_id],
                ).fetchone()
                if row is None:
                    raise KeyError(f'研究记录不存在: {self.study_id}')
                if row[0] != self.session_id:
                    raise PermissionError(f'无权访问其他会话的研究: {self.study_id}')
                if row[1] != self.snapshot_id:
                    raise ValueError(f'研究快照 {row[1]} 与当前快照 {self.snapshot_id} 不一致')

    def cancel(self, reason: str = '用户中止') -> None:
        """Abort the research loop cleanly."""
        self.cancelled = True
        self.cancel_reason = str(reason or '用户中止')

    def _used_study_calls(self, study_id: str) -> int:
        used = _count_study_calls(self.db_path, study_id)
        return max(0, used - self._budget_baseline) if self.budget_from_baseline else used

    def _remaining_study_calls(self, study_id: str) -> int:
        return max(0, self.max_calls - self._used_study_calls(study_id))

    def _choose_tightened_threshold(
        self,
        *,
        op: str,
        threshold_pp: int | float,
        records: list[dict],
    ) -> tuple[str, int | float] | None:
        """Tighten threshold along the original tail direction (upper: raise lower bound; lower: lower upper bound)."""
        vals = sorted(
            float(r['gap_pp'] if 'gap_pp' in r else r.get('metric_value', 0))
            for r in records
            if r.get('observed')
        )
        unique_vals = sorted(set(vals))
        th = float(threshold_pp)

        if op in ('gt', 'ge'):
            if op == 'gt' and th == 0 and any(0.0 < v < 10.0 for v in unique_vals):
                return 'ge', 10
            above = [v for v in unique_vals if v > th]
            if op == 'gt' and th < 10 and above:
                return 'ge', 10
            if len(above) >= 2:
                return 'ge', above[1]
            return 'ge', (int(th) + 10 if th.is_integer() else th + 10.0)

        if op in ('lt', 'le'):
            if len(unique_vals) >= 2:
                # Pick second-largest observed value with <= so the closest upper-boundary member flips to control
                cand = unique_vals[-2]
                return 'le', (int(cand) if cand.is_integer() else cand)
            return 'le', (int(th) - 10 if th.is_integer() else th - 10.0)

        return None

    def _plan_heuristic_check(
        self,
        *,
        slot_index: int,
        primary_plan: dict,
        primary_res: dict,
        cov: dict,
        primary_plan_id: str,
        skipped_checks: list[dict],
    ) -> list[dict]:
        """Generate ordered exploratory checks for offline deterministic mode per execution plan section 6.3."""
        records = primary_res['result'].get('records') or []
        eligible_n = len(records)
        industry = primary_plan['industry']
        year = primary_plan['year']
        gb = primary_plan['group_by']
        out = primary_plan.get('outcome') or {'metric': 'roa', 'horizon': 1, 'event': 'decrease'}

        candidates: list[dict] = []

        # 1. Direction-aware threshold sensitivity (covers gt, ge, lt, le)
        tightened = self._choose_tightened_threshold(
            op=gb['op'],
            threshold_pp=gb['threshold_pp'],
            records=records,
        )
        if tightened is not None:
            next_op, next_th = tightened
            candidates.append(
                {
                    'check_type': 'threshold_sensitivity',
                    'skill_id': 'robustness_critique',
                    'reason': f"沿原分布方向将阈值收紧为 {next_op} {next_th}（原 {gb['op']} {gb['threshold_pp']}），检验分组与结论是否稳定。",
                    'expected_criterion': '观察哪些企业换组，以及组间差是否缩小或消失。',
                    'tool_name': 'group_compare',
                    'params': {
                        'year': year,
                        'industry': industry,
                        'metric': gb['metric'],
                        'op': next_op,
                        'threshold_pp': next_th,
                        'outcome': deepcopy(out),
                        'summary': primary_plan.get('summary', 'event_rate'),
                        'parent_plan_id': primary_plan_id,
                        'is_primary': False,
                    },
                    'plot_sensitivity': True,
                }
            )

        # 2. Leave-one-out: pick observed company closest to threshold by absolute distance, tie-break by code
        if eligible_n >= 4:
            observed_recs = [r for r in records if r.get('observed')]
            if observed_recs:
                th_val = float(gb['threshold_pp'])
                key_fn = lambda r: (
                    abs(float(r['gap_pp'] if 'gap_pp' in r else r.get('metric_value', 0)) - th_val),
                    r['code'],
                )
                boundary = min(observed_recs, key=key_fn)
                candidates.append(
                    {
                        'check_type': 'leave_one_out',
                        'skill_id': 'robustness_critique',
                        'reason': f"移除距阈值绝对距离最近的观察组边界企业 {boundary['name']}（{boundary['code']}），检验结论是否依赖单个样本。",
                        'expected_criterion': '移除该企业后组间差幅度与样本结构变化。',
                        'tool_name': 'group_compare',
                        'params': {
                            'plan': deepcopy(primary_plan),
                            'exclude_codes': [boundary['code']],
                            'parent_plan_id': primary_plan_id,
                            'is_primary': False,
                        },
                        'plot_sensitivity': False,
                    }
                )

        # 3. Cross-year check if >1 adjacent years exist; otherwise record skip & test alternative metric
        adj_years = [int(y) for y in (cov.get('adjacent_years') or [])]
        ind_by_yr = cov.get('industries_by_year') or {}
        valid_other_years = [
            y
            for y in adj_years
            if y != year and industry in (ind_by_yr.get(y) or ind_by_yr.get(str(y)) or [])
        ]
        if valid_other_years:
            target_year = valid_other_years[-1]
            alt_plan = deepcopy(primary_plan)
            alt_plan['year'] = target_year
            candidates.append(
                {
                    'check_type': 'cross_year_recompute',
                    'skill_id': 'robustness_critique',
                    'reason': f'在另一有效基准年 {target_year} 重算相同比较逻辑，检验跨年稳健性。',
                    'expected_criterion': '比较不同基准年下分组方向是否保持一致。',
                    'tool_name': 'group_compare',
                    'params': {
                        'plan': alt_plan,
                        'parent_plan_id': primary_plan_id,
                        'is_primary': False,
                    },
                    'plot_sensitivity': False,
                }
            )
        else:
            if not any(s.get('check') == 'cross_year_recompute' for s in skipped_checks):
                skipped_checks.append(
                    {
                        'check': 'cross_year_recompute',
                        'reason': f'行业“{industry}”当前仅存在 1 个有效基准年（{year}），按研究指南跳过跨年重算。',
                    }
                )
            if primary_plan.get('task') == 'compare':
                alt_metric = 'net_margin' if out.get('metric') == 'roa' else 'roa'
                alt_out = {**deepcopy(out), 'metric': alt_metric}
                candidates.append(
                    {
                        'check_type': 'alternative_outcome_metric',
                        'skill_id': 'robustness_critique',
                        'reason': f'改用替代盈利指标 {alt_metric} 作为补充视角，核对不同盈利口径下的表现。',
                        'expected_criterion': '标记为不同统计口径补充视角，不与主指标直接混淆方向反转。',
                        'tool_name': 'group_compare',
                        'params': {
                            'year': year,
                            'industry': industry,
                            'metric': gb['metric'],
                            'op': gb['op'],
                            'threshold_pp': gb['threshold_pp'],
                            'outcome': alt_out,
                            'summary': primary_plan.get('summary', 'event_rate'),
                            'parent_plan_id': primary_plan_id,
                            'is_primary': False,
                        },
                        'plot_sensitivity': False,
                    }
                )

        if slot_index < len(candidates):
            return [candidates[slot_index]]
        return []

    def run(
        self,
        primary_intent: dict,
        *,
        confirmed: bool,
        question: str | None = None,
    ) -> dict:
        """Execute a confirmed primary analysis plus bounded supplemental checks."""
        if confirmed is not True:
            raise ValueError('主方案尚未经用户确认，禁止启动研究循环')

        if not isinstance(primary_intent, dict) or primary_intent.get('status') not in (
            'executable',
            'executable_with_defaults',
        ):
            raise ValueError('主方案状态不可执行，无法启动研究')
        if (primary_intent.get('validation') or {}).get('ok') is not True:
            raise ValueError('主方案未通过公共校验，禁止启动研究')
        primary_plan = deepcopy(primary_intent.get('plan'))
        if not isinstance(primary_plan, dict):
            raise ValueError('主方案缺少合法 plan 对象')

        q_text = (question or primary_intent.get('summary_zh') or '受控财报研究').strip()
        model_version = self.llm_client.config.model if self.llm_client is not None else 'offline-heuristic'
        prompt_ver = AGENT_PROMPT_VERSION if self.llm_client is not None else 'c2-heuristic-v2'

        study_id = self.study_id
        if study_id is None:
            study_id = create_study(
                self.db_path,
                session_id=self.session_id,
                question=q_text,
                snapshot_id=self.snapshot_id,
                dict_version=DICT_VERSION,
                model_version=model_version,
                prompt_version=prompt_ver,
            )
            self.study_id = study_id

        steps: list[dict] = []
        supporting: list[dict] = []
        contrary: list[dict] = []
        alternative: list[dict] = []
        inconclusive: list[dict] = []
        failed_checks: list[dict] = []
        skipped_checks: list[dict] = []
        charts: list[dict] = []
        loaded_skills = ['financial_semantics', 'research_design']
        seen_actions: set[str] = set()
        executed_compare_keys: dict[str, dict[str, str]] = {}
        degraded_mode = False
        service_error: str | None = None
        run_mode = 'model' if self.llm_client is not None else 'offline_heuristic'
        stop_reason = 'completed'
        stop_explanation = '研究已完成。'
        primary_plan_id: str | None = None
        primary_result_id: str | None = None
        per_company_summary: list[dict] = []
        model_requests = 0
        # G3-4：补充检查的模型请求经统一模型网关，额度为补充轮数，调用日志随结果保存
        model_record: dict[str, Any] = {'budget': {'model_calls': int(self.max_extra_rounds)}}
        gateway = None
        if self.llm_client is not None:
            from .model_gateway import ModelGateway
            gateway = ModelGateway(self.llm_client, model_record, keep_client_retries=True)
        valid_proposals = 0
        executed_checks = 0
        completed_comparisons = 0
        mandatory_checks_out: dict[str, Any] | None = None

        def _finish(runner_obj: ToolRunner | None) -> dict:
            used_now = self._used_study_calls(study_id)
            open_questions: list[str] = []
            has_sensitivity_flag = any(e.get('sensitivity_flag') for e in supporting)
            if any(e.get('diff_emerged') for e in contrary):
                open_questions.append('原样本两组差值为 0，但移除边界企业或调整门槛后出现非零差值，方向与幅度对样本选择敏感。')
            elif contrary or has_sensitivity_flag:
                open_questions.append('主结论对门槛收紧或单个边界样本敏感，进一步扩大行业样本前不宜外推。')
            if inconclusive or stop_reason in ('small_sample_stop', 'empty_group_stop'):
                open_questions.append('存在空组、双零未观察到差异或样本量较小情况，需扩充可比企业后再作稳定比例推断。')
            if any(s.get('check') == 'cross_year_recompute' for s in skipped_checks):
                open_questions.append('当前仅涵盖单个有效基准年，需补充更长年度区间后方可检验跨年稳定性。')
            if degraded_mode:
                open_questions.append('补充分析阶段因模型服务不可用触发降级回退，可用离线复算或手动方式继续核验。')
            return {
                'study_id': study_id,
                'session_id': self.session_id,
                'snapshot_id': self.snapshot_id,
                'question': q_text,
                'run_mode': run_mode,
                'model_version': model_version,
                'prompt_version': prompt_ver,
                'skills_version': SKILLS_VERSION,
                'skills_manifest': skills_manifest(),
                'loaded_skills': loaded_skills,
                'primary_plan_id': primary_plan_id,
                'primary_result_id': primary_result_id,
                'steps': steps,
                'supporting_evidence': supporting,
                'contrary_evidence': contrary,
                'alternative_perspective_evidence': alternative,
                'inconclusive_evidence': inconclusive,
                'failed_checks': failed_checks,
                'skipped_checks': skipped_checks,
                'per_company_summary': per_company_summary,
                'charts': charts,
                'open_questions': open_questions,
                'stop_reason': stop_reason,
                'stop_explanation': stop_explanation,
                'degraded_mode': degraded_mode,
                'service_error': service_error,
                'mandatory_checks': mandatory_checks_out,
                'model_usage': {k: (model_record.get('usage') or {}).get(k, 0)
                                for k in ('model_calls', 'successes', 'failures')},
                'model_call_log': [{k: e.get(k) for k in ('role', 'prompt_version', 'ok', 'error', 'latency_ms', 'model')}
                                   for e in model_record.get('model_calls') or []],
                'run_metrics': {
                    'model_requests': model_requests,
                    'valid_proposals': valid_proposals,
                    'executed_checks': executed_checks,
                    'completed_comparisons': completed_comparisons,
                    'rejected_requests': len(failed_checks),
                    'skipped_requests': len(skipped_checks),
                },
                'budget': {
                    'used_calls': used_now,
                    'max_calls': self.max_calls,
                    'remaining_calls': max(0, self.max_calls - used_now),
                    'retry_count': runner_obj.retry_count if runner_obj is not None else 0,
                    'cache_hits': runner_obj.cache_hits if runner_obj is not None else 0,
                },
            }

        prior_calls = _count_study_calls(self.db_path, study_id)
        if self.budget_from_baseline:
            self._budget_baseline = prior_calls
            runner_budget = self.max_calls
        else:
            if prior_calls >= self.max_calls:
                stop_reason = 'budget_exhausted'
                stop_explanation = f'研究 {study_id} 累计工具预算已耗尽（{prior_calls}/{self.max_calls}）。'
                return _finish(None)
            runner_budget = self.max_calls - prior_calls

        runner = ToolRunner(
            self.db_path,
            study_id=study_id,
            session_id=self.session_id,
            snapshot_id=self.snapshot_id,
            max_calls=runner_budget,
            timeout_sec=self.timeout_sec,
            max_retries=self.max_retries,
            chart_dir=self.chart_dir,
            fault_injector=self.fault_injector,
        )

        if self.cancelled:
            runner.cancel(self.cancel_reason or '用户中止')
            stop_reason = 'cancelled'
            stop_explanation = f'研究启动前已中止：{self.cancel_reason}'
            return _finish(runner)

        # Stage 1: EDA inspection
        loaded_skills.append('eda')
        ins_res = runner.call('inspect_dataset', {}, round_no=1)
        if not ins_res['ok']:
            stop_reason = 'budget_exhausted' if ins_res.get('status') == 'budget_exhausted' else 'inspect_failed'
            stop_explanation = ins_res.get('error') or '数据集检查失败'
            failed_checks.append(
                {
                    'tool_name': 'inspect_dataset',
                    'call_id': ins_res.get('call_id'),
                    'error_code': ins_res.get('error_code'),
                    'error': ins_res.get('error'),
                }
            )
            return _finish(runner)
        cov = ins_res['coverage']

        # Stage 2: Confirmed primary analysis (is_primary=True)
        loaded_skills.append('statistical_analysis')
        existing_exec = None
        if self.study_id is not None:
            prior_execs = list_study_executions(self.db_path, study_id, session_id=self.session_id)
            canon_target = _canonical_params_view(primary_plan)
            existing_exec = next(
                (ex for ex in prior_execs if _canonical_params_view(ex.get('plan')) == canon_target),
                None,
            )
            if existing_exec is None:
                existing_exec = next((ex for ex in prior_execs if ex.get('is_primary')), None)

        if existing_exec is not None:
            ex_res = existing_exec['result']
            ex_groups = ex_res.get('groups') or []
            primary_res = {
                'ok': True,
                'plan_id': existing_exec['plan_id'],
                'result_id': existing_exec['result_id'],
                'call_id': existing_exec.get('call_id'),
                'result': ex_res,
                'group_diff_pp': existing_exec.get('group_diff_pp'),
                'empty_group': len(ex_groups) >= 2 and any((g.get('n') or 0) == 0 for g in ex_groups[:2]),
                'empty_groups': [g.get('group') for g in ex_groups[:2] if (g.get('n') or 0) == 0],
            }
        else:
            primary_res = runner.call(
                'group_compare',
                {'plan': primary_plan, 'is_primary': True},
                round_no=1,
            )
        if not primary_res['ok']:
            failed_checks.append(
                {
                    'tool_name': 'group_compare',
                    'is_primary': True,
                    'call_id': primary_res.get('call_id'),
                    'error_code': primary_res.get('error_code'),
                    'error': primary_res.get('error'),
                }
            )
            stop_reason = 'budget_exhausted' if primary_res.get('status') == 'budget_exhausted' else 'primary_failed'
            stop_explanation = primary_res.get('error') or '主分析执行失败'
            return _finish(runner)

        primary_plan_id = primary_res['plan_id']
        primary_result_id = primary_res['result_id']
        primary_eligible_codes = {r['code'] for r in (primary_res['result'].get('records') or [])}
        primary_dedup_key = _canonical_group_compare_key(self.snapshot_id, primary_plan, [])
        executed_compare_keys[primary_dedup_key] = {
            'plan_id': primary_plan_id,
            'result_id': primary_result_id,
        }

        per_company_summary = _build_per_company_summary(primary_res['result'])
        steps.append(
            {
                'step_no': len(steps) + 1,
                'round_no': 1,
                'is_primary': True,
                'exploratory': False,
                'skill_id': 'statistical_analysis',
                'tool_name': 'group_compare',
                'call_id': primary_res.get('_already_logged_call_id') or primary_res.get('call_id'),
                'reason': '执行经用户确认的主分析方案并固化主结果。',
                'expected_criterion': '主分析分组人数、事件比例及组间差',
                'plan_id': primary_plan_id,
                'result_id': primary_result_id,
                'parent_plan_id': None,
                'groups': primary_res['result'].get('groups'),
                'group_diff_pp': primary_res.get('group_diff_pp'),
                'empty_group': bool(primary_res.get('empty_group')),
                'empty_groups': primary_res.get('empty_groups') or [],
                'excluded': primary_res['result'].get('excluded'),
            }
        )

        # Optional primary bar chart when chart_dir is configured and enough budget remains
        if self.chart_dir is not None and self._remaining_study_calls(study_id) >= 3:
            p_chart = runner.call(
                'plot',
                {'result_id': primary_result_id, 'chart_type': 'group_rate_bar'},
                round_no=1,
            )
            if p_chart['ok']:
                charts.append(
                    {
                        'chart_type': 'group_rate_bar',
                        'result_id': primary_result_id,
                        'chart_path': p_chart.get('chart_path'),
                        'table_path': p_chart.get('table_path'),
                        'table_sha256': p_chart.get('table_sha256'),
                    }
                )

        # Stage 3: Small sample / empty group guard
        eligible_n = len(per_company_summary)
        if primary_res.get('empty_group'):
            inconclusive.append(
                {
                    'check_type': 'primary_empty_group',
                    'plan_id': primary_plan_id,
                    'result_id': primary_result_id,
                    'groups': primary_res['result'].get('groups'),
                    'empty_groups': primary_res.get('empty_groups') or [],
                    'inconclusive_reason': '主分析存在空组（无样本），当前无法估计组间差，需调整门槛或样本条件。',
                    'modification_hints': primary_res.get('modification_hints') or [],
                }
            )
            stop_reason = 'empty_group_stop'
            stop_explanation = '主分析存在空组（无样本），已停止比例推断并列出逐家企业对比与可调条件。'
            loaded_skills.append('research_writing')
            return _finish(runner)
        if primary_plan.get('task') == 'compare' and eligible_n <= 2:
            stop_reason = 'small_sample_stop'
            stop_explanation = (
                f'有效样本仅 {eligible_n} 家企业，移除任一家均会导致空组，按研究指南停止比例推断并展示逐家差异。'
            )
            loaded_skills.append('research_writing')
            return _finish(runner)

        if self.run_task_mandatory and not self.cancelled:
            loaded_skills.append('robustness_critique')
            mc_options = {'max_calls': int(self.max_calls), 'agent_mandatory': True}
            existing_mc = find_existing_mandatory_run(
                self.db_path,
                study_id=study_id,
                primary_result_id=primary_result_id,
                checks_version=MANDATORY_CHECKS_VERSION,
                options=mc_options,
            )
            if existing_mc is not None:
                mandatory_checks_out = existing_mc
            else:
                raw_mc = run_task_mandatory_checks(
                    self.db_path,
                    session_id=self.session_id,
                    snapshot_id=self.snapshot_id,
                    study_id=study_id,
                    primary_plan_id=primary_plan_id,
                    primary_result_id=primary_result_id,
                    primary_plan=primary_plan,
                    primary_result=primary_res['result'],
                    runner=runner,
                    start_round_no=len(steps) + 2,
                    max_calls_remaining=lambda: self._remaining_study_calls(study_id),
                )
                mandatory_checks_out = save_mandatory_checks_run(
                    self.db_path,
                    study_id=study_id,
                    snapshot_id=self.snapshot_id,
                    primary_plan_id=primary_plan_id,
                    primary_result_id=primary_result_id,
                    task_id=str(raw_mc['task_id']),
                    checks_version=MANDATORY_CHECKS_VERSION,
                    options=mc_options,
                    payload=raw_mc,
                )
            executed_checks += int(mandatory_checks_out.get('completed_count') or 0)
            for mc in mandatory_checks_out.get('checks') or []:
                if mc['status'] == 'skipped':
                    skipped_checks.append(
                        {'check': mc['check_id'], 'ref_result_id': mc['ref_result_id'], 'reason': mc['reason']}
                    )
                elif mc['status'] == 'failed':
                    failed_checks.append(
                        {
                            'failure_kind': 'mandatory_check_error',
                            'check': mc['check_id'],
                            'reason': mc['reason'],
                            'error': mc['reason'],
                        }
                    )

        # Optional deterministic mandatory threshold sensitivity checks (P2-5) before LLM exploration
        if self.mandatory_thresholds and primary_plan.get('task') == 'compare':
            loaded_skills.append('robustness_critique')
            for m_idx, m_th in enumerate(self.mandatory_thresholds):
                if self.cancelled or self._remaining_study_calls(study_id) < 2:
                    break
                m_plan = deepcopy(primary_plan)
                m_plan['group_by'] = {
                    'metric': primary_plan['group_by']['metric'],
                    'op': 'ge',
                    'threshold_pp': m_th,
                }
                m_key = _canonical_group_compare_key(self.snapshot_id, m_plan, [])
                if m_key in executed_compare_keys:
                    continue
                m_params = {'plan': m_plan, 'is_primary': False, 'parent_plan_id': primary_plan_id, 'exclude_codes': []}
                m_round = len(steps) + 1
                m_res = runner.call('group_compare', m_params, round_no=m_round)
                if not m_res['ok']:
                    failed_checks.append(
                        {
                            'round_no': m_round,
                            'tool_name': 'group_compare',
                            'failure_kind': 'tool_execution_error',
                            'reason': f'固定门槛敏感性检查（ge {m_th}）失败',
                            'error_code': m_res.get('error_code'),
                            'error': m_res.get('error'),
                            'call_id': m_res.get('call_id'),
                        }
                    )
                    continue
                executed_checks += 1
                executed_compare_keys[m_key] = {'plan_id': m_res['plan_id'], 'result_id': m_res['result_id']}
                m_step: dict[str, Any] = {
                    'step_no': len(steps) + 1,
                    'round_no': m_round,
                    'is_primary': False,
                    'exploratory': True,
                    'mandatory': True,
                    'check_type': 'mandatory_threshold_sensitivity',
                    'skill_id': 'robustness_critique',
                    'tool_name': 'group_compare',
                    'call_id': m_res.get('_already_logged_call_id') or m_res.get('call_id'),
                    'reason': f'规则固定执行门槛敏感性检查（至少 {m_th} 个百分点）',
                    'expected_criterion': '检查主分析差值在关键门槛下是否消失或反转',
                    'plan_id': m_res['plan_id'],
                    'result_id': m_res['result_id'],
                    'parent_plan_id': primary_plan_id,
                    'groups': m_res['result'].get('groups'),
                    'group_diff_pp': m_res.get('group_diff_pp'),
                    'empty_group': bool(m_res.get('empty_group')),
                    'empty_groups': m_res.get('empty_groups') or [],
                    'excluded': m_res['result'].get('excluded'),
                    'moved_companies': m_res.get('moved_companies'),
                    'removed_codes': (m_res.get('universe_changes') or {}).get('removed') or [],
                    'requested_exclude_codes': [],
                    'unmatched_exclude_codes': [],
                    'partial_exclusion_warning': None,
                    'comparison_status': 'pending',
                }
                if self._remaining_study_calls(study_id) >= 1:
                    comp_res = runner.call(
                        'compare_results',
                        {'base_result_id': primary_result_id, 'compare_result_id': m_res['result_id']},
                        round_no=m_round,
                    )
                    if comp_res['ok']:
                        completed_comparisons += 1
                        bucket, ev_entry = _classify_comparison(
                            comp_res,
                            {
                                'check_type': 'mandatory_threshold_sensitivity',
                                'reason': m_step['reason'],
                                'expected_criterion': m_step['expected_criterion'],
                                'skill_id': 'robustness_critique',
                                'plan_id': m_res['plan_id'],
                                'result_id': m_res['result_id'],
                                'groups': m_res['result'].get('groups'),
                                'empty_group': bool(m_res.get('empty_group')),
                                'empty_groups': m_res.get('empty_groups') or [],
                                'modification_hints': m_res.get('modification_hints') or [],
                                'requested_exclude_codes': [],
                                'unmatched_exclude_codes': [],
                                'partial_exclusion_warning': None,
                            },
                        )
                        if bucket == 'supporting':
                            supporting.append(ev_entry)
                        elif bucket == 'contrary':
                            contrary.append(ev_entry)
                        elif bucket == 'inconclusive':
                            inconclusive.append(ev_entry)
                        else:
                            alternative.append(ev_entry)
                        m_step['comparison'] = ev_entry
                        m_step['comparison_status'] = bucket
                steps.append(m_step)

        # Stage 4: Bounded supplemental exploration (max_extra_rounds)
        loaded_skills.append('robustness_critique')
        stage_skills = _select_stage_skills_for_prompt()

        extra_done = 0
        for extra_idx in range(self.max_extra_rounds):
            if self.cancelled:
                runner.cancel(self.cancel_reason or '用户中止')
                stop_reason = 'cancelled'
                stop_explanation = f'研究在第 {extra_idx + 1} 轮补充检查前已中止：{self.cancel_reason}'
                break

            if self._remaining_study_calls(study_id) <= 0:
                stop_reason = 'budget_exhausted'
                stop_explanation = f'已达到研究工具调用上限（{self.max_calls} 次），停止补充检查。'
                break

            if self.llm_client is not None:
                rem_calls = self._remaining_study_calls(study_id)
                prompt_payload = {
                    'question': q_text,
                    'snapshot_coverage': {
                        'snapshot_id': self.snapshot_id,
                        'years': cov.get('years'),
                        'adjacent_years': cov.get('adjacent_years'),
                        'company_count': cov.get('company_count'),
                        'industries_by_year': cov.get('industries_by_year'),
                    },
                    'primary_plan': primary_plan,
                    'primary_result': {
                        'result_id': primary_result_id,
                        'plan_id': primary_plan_id,
                        'eligible_n': eligible_n,
                        'groups': primary_res['result'].get('groups'),
                        'group_diff_pp': primary_res.get('group_diff_pp'),
                        'per_company_summary': per_company_summary,
                    },
                    'completed_steps': [_summarize_step_for_prompt(s) for s in steps],
                    'inconclusive_evidence': inconclusive,
                    'alternative_perspective_evidence': alternative,
                    'failed_checks': failed_checks,
                    'skipped_checks': skipped_checks,
                    'remaining_extra_rounds': self.max_extra_rounds - extra_idx,
                    'remaining_calls': rem_calls,
                    'allowed_tools': list(ALLOWED_TOOLS),
                    'tool_schemas': get_tool_schemas(),
                    'skills': stage_skills,
                }
                from .model_gateway import ModelBudgetExceeded
                try:
                    model_requests += 1
                    llm_out = gateway.call('explorer', _AGENT_SYSTEM_PROMPT, prompt_payload, AGENT_PROMPT_VERSION, full=True)
                except ModelBudgetExceeded:
                    model_requests -= 1  # 未发送
                    stop_reason = 'budget_exhausted'
                    stop_explanation = f'补充检查的模型请求已达上限（{self.max_extra_rounds} 次），停止补充检查。'
                    break
                except LLMServiceError as exc:
                    degraded_mode = True
                    run_mode = 'degraded_fallback'
                    service_error = f'{exc.code}: {exc}'
                    stop_reason = 'model_unavailable_fallback'
                    stop_explanation = f'模型服务异常（{exc.code}），已保留主分析与已完成结果并回退。'
                    break

                parsed = llm_out['parsed']
                ok_prop, prop_err_code, prop_err_msg = _validate_model_proposal(parsed)
                if not ok_prop:
                    failed_checks.append(
                        {
                            'failure_kind': 'request_error',
                            'error_code': prop_err_code,
                            'error': prop_err_msg,
                            'raw': parsed,
                        }
                    )
                    continue

                action = parsed['action']
                if action == 'stop':
                    stop_reason = str(parsed.get('stop_reason') or 'model_stopped')
                    stop_explanation = str(parsed.get('reason') or '模型根据已有证据判断研究已充分，主动停止。')
                    break

                tool_name = parsed['tool_name'].strip()
                raw_tool_params = deepcopy(parsed.get('params') or {})
                reason = str(parsed.get('reason') or '模型建议补充检查')
                expected_criterion = str(parsed.get('expected_criterion') or '观察补充检验与主结果对比变化')
                skill_id = str(parsed.get('skill_id') or 'robustness_critique')
                check_type = str(parsed.get('check_type') or 'model_proposed_check')
                plot_sensitivity = False
                exclusion_audit: dict[str, Any] = {}

                # Single base-year guard against invalid cross-year requests
                adj_years = [int(y) for y in (cov.get('adjacent_years') or [])]
                req_year = (
                    (raw_tool_params.get('plan') or {}).get('year')
                    if isinstance(raw_tool_params.get('plan'), dict)
                    else raw_tool_params.get('year')
                )
                if (
                    tool_name == 'group_compare'
                    and type(req_year) is int
                    and req_year != primary_plan['year']
                    and len(adj_years) <= 1
                ):
                    skipped_checks.append(
                        {
                            'check': 'cross_year_recompute',
                            'requested_year': req_year,
                            'reason': f'仅存在 1 个有效基准年（{primary_plan["year"]}），按研究指南跳过跨年重算。',
                        }
                    )
                    continue

                if tool_name == 'group_compare':
                    raw_tool_params['is_primary'] = False
                    raw_tool_params.setdefault('parent_plan_id', primary_plan_id)

                    # Validate full schema, nested types, unknown keys, and conflicts BEFORE deduplication
                    param_check = validate_group_compare_params(raw_tool_params, cov)
                    if not param_check['ok']:
                        failed_checks.append(
                            {
                                'round_no': extra_idx + 2,
                                'tool_name': 'group_compare',
                                'failure_kind': param_check.get('failure_kind') or 'request_error',
                                'reason': reason,
                                'error_code': param_check.get('error_code') or 'invalid_params',
                                'error': param_check.get('error') or '参数校验失败',
                                'allowed_fields': param_check.get('allowed_fields') or ['plan', 'exclude_codes'],
                                'params': raw_tool_params,
                            }
                        )
                        continue

                    cand_plan = param_check['plan']
                    requested_excludes = param_check['exclude_codes']
                    effective_excludes = list(requested_excludes)

                    if requested_excludes and (
                        cand_plan.get('year') == primary_plan.get('year')
                        and cand_plan.get('industry') == primary_plan.get('industry')
                        and cand_plan.get('task') == primary_plan.get('task')
                    ):
                        matched_excludes = [c for c in requested_excludes if c in primary_eligible_codes]
                        unmatched_excludes = [c for c in requested_excludes if c not in primary_eligible_codes]
                        if not matched_excludes:
                            skipped_checks.append(
                                {
                                    'check': 'exclusion_no_match',
                                    'requested_exclude_codes': requested_excludes,
                                    'matched_exclude_codes': [],
                                    'unmatched_exclude_codes': unmatched_excludes,
                                    'reason': (
                                        f"请求排除的企业代码（{', '.join(unmatched_excludes)}）均不在父方案有效样本中，"
                                        '实际未发生移除，已跳过且不计入支持证据。'
                                    ),
                                }
                            )
                            continue
                        effective_excludes = matched_excludes
                        if unmatched_excludes:
                            raw_tool_params['exclude_codes'] = matched_excludes
                            exclusion_audit = {
                                'requested_exclude_codes': requested_excludes,
                                'unmatched_exclude_codes': unmatched_excludes,
                                'partial_exclusion_warning': (
                                    f"请求排除 {requested_excludes} 中仅 {matched_excludes} 命中有效样本，"
                                    f"未命中 {unmatched_excludes}。"
                                ),
                            }
                        else:
                            exclusion_audit = {'requested_exclude_codes': requested_excludes}
                    elif requested_excludes:
                        exclusion_audit = {'requested_exclude_codes': requested_excludes}

                    cand_key = _canonical_group_compare_key(self.snapshot_id, cand_plan, effective_excludes)
                    if cand_key in executed_compare_keys:
                        reused = executed_compare_keys[cand_key]
                        skipped_checks.append(
                            {
                                'check': 'duplicate_group_compare',
                                'reused_plan_id': reused['plan_id'],
                                'reused_result_id': reused['result_id'],
                                'reason': f"请求与已执行方案（{reused['plan_id']} / {reused['result_id']}）等价，已复用既有结果且不重复计入证据。",
                            }
                        )
                        continue

                action_sig = _canonical_action_key(tool_name, raw_tool_params)
                if action_sig in seen_actions:
                    skipped_checks.append({'check': tool_name, 'reason': '检测到重复检查请求，已复用既有结果并阻止重复循环。'})
                    continue
                seen_actions.add(action_sig)
                valid_proposals += 1
            else:
                planned = self._plan_heuristic_check(
                    slot_index=extra_idx,
                    primary_plan=primary_plan,
                    primary_res=primary_res,
                    cov=cov,
                    primary_plan_id=primary_plan_id,
                    skipped_checks=skipped_checks,
                )
                if not planned:
                    stop_reason = 'no_more_checks'
                    stop_explanation = '已无更多适用补充检查，研究正常收敛结束。'
                    break
                item = planned[0]
                tool_name = item['tool_name']
                raw_tool_params = item['params']
                reason = item['reason']
                expected_criterion = item['expected_criterion']
                skill_id = item['skill_id']
                check_type = item['check_type']
                plot_sensitivity = bool(item.get('plot_sensitivity'))
                valid_proposals += 1
                exclusion_audit = (
                    {'requested_exclude_codes': list(raw_tool_params.get('exclude_codes') or [])}
                    if raw_tool_params.get('exclude_codes')
                    else {}
                )

            # Reserve 2 calls for exploratory group_compare + automatic compare_results
            if tool_name == 'group_compare':
                rem_for_pair = self._remaining_study_calls(study_id)
                if rem_for_pair < 2:
                    skipped_checks.append(
                        {
                            'check': 'group_compare',
                            'remaining_calls': rem_for_pair,
                            'reason': f'剩余研究预算仅 {rem_for_pair} 次，不足以完成分组计算与自动对比所需的 2 次调用，已停止补充检查。',
                        }
                    )
                    stop_reason = 'budget_exhausted'
                    stop_explanation = f'剩余研究工具预算不足以成对完成分组与对比（{rem_for_pair} < 2），停止补充检查。'
                    break

            extra_done += 1
            round_no = extra_idx + 2
            res = runner.call(tool_name, raw_tool_params, round_no=round_no)
            if not res['ok']:
                err_c = res.get('error_code')
                f_kind = (
                    'disallowed_action'
                    if err_c == 'disallowed_tool'
                    else ('request_error' if err_c in ('invalid_params', 'invalid_plan', 'disallowed_param') else 'tool_execution_error')
                )
                failed_checks.append(
                    {
                        'round_no': round_no,
                        'tool_name': tool_name,
                        'failure_kind': f_kind,
                        'reason': reason,
                        'error_code': err_c,
                        'error': res.get('error'),
                        'call_id': res.get('call_id'),
                    }
                )
                if res.get('status') == 'budget_exhausted':
                    stop_reason = 'budget_exhausted'
                    stop_explanation = f'研究工具预算已耗尽（{self.max_calls} 次）。'
                    break
                continue

            executed_checks += 1
            if tool_name == 'group_compare':
                res_plan = res.get('result', {}).get('params')
                if isinstance(res_plan, dict):
                    res_excludes = raw_tool_params.get('exclude_codes') if isinstance(raw_tool_params.get('exclude_codes'), list) else []
                    res_key = _canonical_group_compare_key(self.snapshot_id, res_plan, res_excludes)
                    executed_compare_keys[res_key] = {
                        'plan_id': res['plan_id'],
                        'result_id': res['result_id'],
                    }

                step_entry: dict[str, Any] = {
                    'step_no': len(steps) + 1,
                    'round_no': round_no,
                    'is_primary': False,
                    'exploratory': True,
                    'check_type': check_type,
                    'skill_id': skill_id,
                    'tool_name': tool_name,
                    'call_id': res.get('_already_logged_call_id') or res.get('call_id'),
                    'reason': reason,
                    'expected_criterion': expected_criterion,
                    'plan_id': res['plan_id'],
                    'result_id': res['result_id'],
                    'parent_plan_id': primary_plan_id,
                    'groups': res['result'].get('groups'),
                    'group_diff_pp': res.get('group_diff_pp'),
                    'empty_group': bool(res.get('empty_group')),
                    'empty_groups': res.get('empty_groups') or [],
                    'excluded': res['result'].get('excluded'),
                    'moved_companies': res.get('moved_companies'),
                    'removed_codes': (res.get('universe_changes') or {}).get('removed') or [],
                    'requested_exclude_codes': exclusion_audit.get('requested_exclude_codes') or [],
                    'unmatched_exclude_codes': exclusion_audit.get('unmatched_exclude_codes') or [],
                    'partial_exclusion_warning': exclusion_audit.get('partial_exclusion_warning'),
                    'comparison_status': 'pending',
                }

                if self._remaining_study_calls(study_id) >= 1:
                    comp_res = runner.call(
                        'compare_results',
                        {'base_result_id': primary_result_id, 'compare_result_id': res['result_id']},
                        round_no=round_no,
                    )
                    if comp_res['ok']:
                        completed_comparisons += 1
                        bucket, ev_entry = _classify_comparison(
                            comp_res,
                            {
                                'check_type': check_type,
                                'reason': reason,
                                'expected_criterion': expected_criterion,
                                'skill_id': skill_id,
                                'plan_id': res['plan_id'],
                                'result_id': res['result_id'],
                                'groups': res['result'].get('groups'),
                                'empty_group': bool(res.get('empty_group')),
                                'empty_groups': res.get('empty_groups') or [],
                                'modification_hints': res.get('modification_hints') or [],
                                'requested_exclude_codes': exclusion_audit.get('requested_exclude_codes') or [],
                                'unmatched_exclude_codes': exclusion_audit.get('unmatched_exclude_codes') or [],
                                'partial_exclusion_warning': exclusion_audit.get('partial_exclusion_warning'),
                            },
                        )
                        if bucket == 'supporting':
                            supporting.append(ev_entry)
                        elif bucket == 'contrary':
                            contrary.append(ev_entry)
                        elif bucket == 'inconclusive':
                            inconclusive.append(ev_entry)
                        else:
                            alternative.append(ev_entry)
                        step_entry['comparison'] = ev_entry
                        step_entry['comparison_status'] = bucket
                    else:
                        step_entry['comparison_status'] = 'failed'
                        failed_checks.append(
                            {
                                'round_no': round_no,
                                'tool_name': 'compare_results',
                                'failure_kind': 'tool_execution_error',
                                'result_id': res['result_id'],
                                'reason': f"自动对比结果 {res['result_id']} 失败",
                                'error_code': comp_res.get('error_code'),
                                'error': comp_res.get('error'),
                                'call_id': comp_res.get('call_id'),
                            }
                        )
                else:
                    step_entry['comparison_status'] = 'skipped_budget'
                    skipped_checks.append(
                        {
                            'check': 'compare_results',
                            'result_id': res['result_id'],
                            'reason': f"预算不足以对 {res['result_id']} 执行自动口径对比。",
                        }
                    )

                if plot_sensitivity and self.chart_dir is not None and self._remaining_study_calls(study_id) >= 1:
                    sens_plt = runner.call(
                        'plot',
                        {
                            'chart_type': 'sensitivity_compare',
                            'result_id': primary_result_id,
                            'compare_result_id': res['result_id'],
                        },
                        round_no=round_no,
                    )
                    if sens_plt['ok']:
                        charts.append(
                            {
                                'chart_type': 'sensitivity_compare',
                                'result_id': primary_result_id,
                                'compare_result_id': res['result_id'],
                                'chart_path': sens_plt.get('chart_path'),
                                'table_path': sens_plt.get('table_path'),
                                'table_sha256': sens_plt.get('table_sha256'),
                            }
                        )
                steps.append(step_entry)
            else:
                steps.append(
                    {
                        'step_no': len(steps) + 1,
                        'round_no': round_no,
                        'is_primary': False,
                        'exploratory': True,
                        'check_type': check_type,
                        'skill_id': skill_id,
                        'tool_name': tool_name,
                        'call_id': res.get('call_id'),
                        'reason': reason,
                        'expected_criterion': expected_criterion,
                        'output_summary': _build_tool_output_summary(tool_name, res),
                    }
                )
        else:
            stop_reason = 'max_extra_rounds_reached'
            stop_explanation = f'已完成主分析及全部 {extra_done} 轮补充检验（达到默认上限 {self.max_extra_rounds} 轮），输出全部支持与相反证据。'

        loaded_skills.append('research_writing')
        return _finish(runner)


def run_research_session(
    db_path: Path | str,
    *,
    session_id: str,
    snapshot_id: str,
    primary_intent: dict,
    confirmed: bool,
    question: str | None = None,
    study_id: str | None = None,
    max_extra_rounds: int = DEFAULT_MAX_EXTRA_ROUNDS,
    max_calls: int = DEFAULT_STUDY_MAX_CALLS,
    llm_client: LLMClient | None = None,
    chart_dir: Path | str | None = None,
    mandatory_thresholds: list[int | float] | tuple[int | float, ...] | None = None,
) -> dict:
    """Convenience wrapper to initialize and run a bounded ResearchAgent session."""
    agent = ResearchAgent(
        db_path,
        session_id=session_id,
        snapshot_id=snapshot_id,
        study_id=study_id,
        max_extra_rounds=max_extra_rounds,
        max_calls=max_calls,
        llm_client=llm_client,
        chart_dir=chart_dir,
        mandatory_thresholds=mandatory_thresholds,
    )
    return agent.run(primary_intent, confirmed=confirmed, question=question)
