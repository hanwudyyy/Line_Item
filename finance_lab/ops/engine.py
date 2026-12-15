"""G1-C 受控操作集：schema 校验、执行、结果编号、充分性信号与离线复算。

一个“操作程序”是若干步骤的列表::

    {"steps": [
        {"id": "R1", "op": "peer_set", "args": {"year": 2024, "industry": "美股·汽车整车（SIC 3711）"}},
        {"id": "R2", "op": "cross_section", "args": {"metric": "roa", "year": 2024,
                                                    "peers": {"ref": "R1"}, "target": "TSLA"}}
    ]}

- 每步输入受 schema 约束（键白名单、类型、指标与公司存在、年份范围、报表模板适用性、引用合法）。
- 每步输出一个带编号的结果：所有数值同时给出浮点值与精确分数，可离线复算并逐项比对。
- 步骤可以用 ``{"ref": "Rk"}`` 引用前面步骤的结果（参照系名单、或比较两个结果）。
- 输出附带程序计算的充分性信号，供研究循环判断“够不够”。

所有数字都由程序计算；模型只能提出程序，不能写入数值。
"""
from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from fractions import Fraction
from typing import Any, Callable

from .. import semantics as _sem
from ..dictionary import INDICATOR_DICTIONARY, canonical_metric_id, get_metric
from ..stats_engine import (
    DEFAULT_DUPONT_CHAIN_ORDER,
    evaluate_dupont_change,
    fisher_exact_two_sided,
    permutation_mean_diff_test,
)
from ..tasks.ranking import exact_quantiles, rank_metric_items
from .panel import Panel

OPS_VERSION = 'g1c-ops-v1'
MAX_STEPS = 24
SMALL_SAMPLE_N = 5
HIGH_MISSING_SHARE = Fraction(3, 10)
OUTLIER_PCT = 10

_OPS_CMP: dict[str, Callable[[Fraction, Fraction], bool]] = {
    'gt': lambda a, b: a > b,
    'ge': lambda a, b: a >= b,
    'lt': lambda a, b: a < b,
    'le': lambda a, b: a <= b,
}


class OpsValidationError(ValueError):
    def __init__(self, errors: list[dict[str, Any]]):
        self.errors = errors
        super().__init__('；'.join(f"{e.get('step') or '程序'}：{e['message']}" for e in errors))

    def to_dict(self) -> dict[str, Any]:
        return {'code': 'invalid_program', 'message': str(self), 'errors': self.errors}


# ---------------------------------------------------------------- 数值表示

def fstr(v: Fraction | None) -> str | None:
    return None if v is None else f'{v.numerator}/{v.denominator}'


def num(v: Fraction | None) -> dict[str, Any] | None:
    return None if v is None else {'value': float(v), 'fraction': fstr(v)}


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(',', ':'))


def _digest(obj: Any) -> str:
    return hashlib.sha256(_canon(obj).encode('utf-8')).hexdigest()


def _signal(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {'code': code, 'message': message, **extra}


# ---------------------------------------------------------------- 操作 schema

# 参数类型：'int' 'str' 'metric' 'metrics' 'company' 'years' 'order' 'peers' 'ref' 'conditions' 'expr' 'enum:a|b'
OP_SPECS: dict[str, dict[str, Any]] = {
    'peer_set': {
        'zh': '定义比较对象',
        'required': {'year': 'int'},
        'optional': {'industry': 'str', 'codes': 'companies', 'size_near': 'size_near'},
        'produces': 'peers',
        'description': '同行业（industry）、指定名单（codes）或规模相近（size_near: company, metric=revenue|assets, k）三选一；未给时取该年唯一行业。',
    },
    'series': {
        'zh': '单公司多指标多年取值',
        'required': {'company': 'company', 'metrics': 'metrics', 'years': 'years'},
        'optional': {},
        'produces': 'series',
        'description': '最多 6 个指标；逐年取值与相邻年变化（精确分数）。',
    },
    'cross_section': {
        'zh': '某年某指标的同业分布与位置',
        'required': {'metric': 'metric', 'year': 'int'},
        'optional': {'peers': 'peers', 'target': 'company', 'order': 'order'},
        'produces': 'cross_section',
        'description': '中位数、四分位、极值、排名与分位；order 未给时按指标方向取默认（越低越好的指标从低到高）。',
    },
    'trend': {
        'zh': '区间变化',
        'required': {'company': 'company', 'metric': 'metric', 'start_year': 'int', 'end_year': 'int'},
        'optional': {},
        'produces': 'trend',
        'description': '期初期末、变化量、变化率、逐年方向与连续增长判断；复合增速为近似值（开方无法精确表示）。',
    },
    'decompose': {
        'zh': '拆解',
        'required': {'company': 'company', 'kind': 'enum:dupont|profit|expense_structure', 'year': 'int'},
        'optional': {'base_year': 'int', 'chain_order': 'chain_order'},
        'produces': 'decompose',
        'description': 'dupont：杜邦三因子连环替代（base_year→year）；profit：净利润变化 = 营收变化贡献 + 净利率变化贡献；expense_structure：各项成本费用占营收比例。',
    },
    'screen': {
        'zh': '多条件筛选',
        'required': {'year': 'int', 'conditions': 'conditions'},
        'optional': {'peers': 'peers', 'sort_by': 'sort_by', 'top_n': 'int'},
        'produces': 'screen',
        'description': '最多 3 个“且”条件；给出名单与每个条件淘汰了谁；并列名次一并保留。',
    },
    'group_compare': {
        'zh': '分组比较',
        'required': {'year': 'int', 'group_by': 'group_by', 'outcome': 'outcome'},
        'optional': {'peers': 'peers', 'summary': 'enum:event_rate|mean_diff', 'permutation_seed': 'int', 'n_permutations': 'int'},
        'produces': 'group_compare',
        'description': '按条件分两组，比较 horizon 年后结果指标的事件比例（Fisher 精确检验）或平均变化（置换检验）。分组指标不得使用未来年份。',
    },
    'derive': {
        'zh': '受控表达式衍生指标',
        'required': {'name': 'str', 'expr': 'expr', 'year': 'int'},
        'optional': {'peers': 'peers', 'role': 'enum:group|outcome'},
        'produces': 'derive',
        'description': '表达式语法同 construct_variable（field/lag/yoy/add/sub/div/mean/consecutive_growth/const）；role=group 时禁止未来年份。',
    },
    'diff_results': {
        'zh': '两个结果的精确差值',
        'required': {'base': 'ref', 'target': 'ref'},
        'optional': {},
        'produces': 'diff',
        'description': '同类型结果之间逐项相减：series、cross_section、trend、decompose。',
    },
}

_DIFFABLE = {'series', 'cross_section', 'trend', 'decompose'}
_GROUP_BY_KEYS = {'metric', 'op', 'threshold'}
_OUTCOME_KEYS = {'metric', 'horizon', 'event'}


def op_catalog() -> dict[str, Any]:
    """供模型与界面使用的操作说明（不含实现细节）。"""
    return {
        'version': OPS_VERSION,
        'max_steps': MAX_STEPS,
        'ops': {
            k: {
                'zh': v['zh'],
                'required': v['required'],
                'optional': v['optional'],
                'description': v['description'],
            }
            for k, v in OP_SPECS.items()
        },
        'ref_syntax': {'ref': 'R1'},
        'signals': {
            'single_point': '只有一个时间点，无法判断趋势',
            'small_sample': f'有效样本少于 {SMALL_SAMPLE_N} 家',
            'high_missing': '缺失比例超过 30%',
            'outlier_target': f'目标公司处于前后 {OUTLIER_PCT}% 的极端位置',
            'target_missing': '目标公司该指标无法计算',
            'inconclusive': '组间差异未得到检验支持',
            'empty_result': '没有公司满足条件',
            'sign_change': '期初值非正，变化率没有意义',
        },
    }


# ---------------------------------------------------------------- 校验

class _Validator:
    def __init__(self, panel: Panel, template: str):
        self.panel = panel
        self.template = _sem.normalize_template(template)
        self.years = set(panel.years)
        self.errors: list[dict[str, Any]] = []
        self.step_id = ''
        self.produced: dict[str, str] = {}

    def err(self, code: str, message: str, **extra: Any) -> None:
        self.errors.append({'step': self.step_id or None, 'code': code, 'message': message, **extra})

    def metric(self, v: Any, key: str) -> str | None:
        if not isinstance(v, str) or canonical_metric_id(v) not in INDICATOR_DICTIONARY:
            self.err('unknown_metric', f'{key} 不是已登记的指标：{v!r}')
            return None
        mid = canonical_metric_id(v)
        chk = _sem.applicability(mid, self.template)
        if not chk['ok']:
            self.err('not_applicable', _sem.not_applicable_message(chk), metric=mid, alternatives=chk['alternatives'])
            return None
        return mid

    def company(self, v: Any, key: str) -> None:
        if not isinstance(v, str) or not self.panel.has_company(v):
            self.err('unknown_company', f'{key} 不在当前数据集中：{v!r}')

    def year(self, v: Any, key: str) -> None:
        if type(v) is not int:
            self.err('bad_type', f'{key} 必须为整数年份')
        elif v not in self.years:
            self.err('year_out_of_range', f'{key}={v} 不在数据集年份 {min(self.years)}–{max(self.years)} 内')

    def ref(self, v: Any, key: str, kinds: set[str] | None = None) -> str | None:
        if not (isinstance(v, dict) and set(v) == {'ref'} and isinstance(v['ref'], str)):
            self.err('bad_ref', f'{key} 必须写成 {{"ref": "Rk"}}')
            return None
        rid = v['ref']
        if rid not in self.produced:
            self.err('ref_missing', f'{key} 引用了不存在或尚未计算的结果 {rid}')
            return None
        if kinds and self.produced[rid] not in kinds:
            self.err('ref_type', f'{key} 引用的 {rid} 是 {self.produced[rid]} 结果，这里需要 {"/".join(sorted(kinds))}')
            return None
        return rid

    def peers(self, v: Any, key: str) -> None:
        if isinstance(v, dict):
            self.ref(v, key, {'peers'})
        elif isinstance(v, str):
            if v not in self.panel.industries():
                self.err('unknown_industry', f'{key} 行业不存在：{v!r}')
        else:
            self.err('bad_type', f'{key} 必须为行业名称或 {{"ref": "Rk"}}（peer_set 结果）')

    def check_type(self, typ: str, v: Any, key: str, args: dict) -> None:
        if typ == 'int':
            if key.endswith('year'):
                self.year(v, key)
            elif type(v) is not int or v <= 0:
                self.err('bad_type', f'{key} 必须为正整数')
            elif key == 'top_n' and v > 100:
                self.err('bad_value', 'top_n 不能超过 100')
            elif key == 'n_permutations' and not 500 <= v <= 10000:
                self.err('bad_value', 'n_permutations 必须为 500–10000')
        elif typ == 'str':
            if not isinstance(v, str) or not v.strip():
                self.err('bad_type', f'{key} 必须为非空字符串')
            elif key == 'industry' and v not in self.panel.industries():
                self.err('unknown_industry', f'行业不存在：{v!r}')
        elif typ == 'metric':
            self.metric(v, key)
        elif typ == 'metrics':
            if not isinstance(v, list) or not v or len(v) > 6:
                self.err('bad_type', f'{key} 必须为 1–6 个指标的数组')
            else:
                for i, m in enumerate(v):
                    self.metric(m, f'{key}[{i}]')
        elif typ == 'company':
            self.company(v, key)
        elif typ == 'companies':
            if not isinstance(v, list) or not v or len(v) > 200:
                self.err('bad_type', f'{key} 必须为非空公司代码数组')
            else:
                for i, c in enumerate(v):
                    self.company(c, f'{key}[{i}]')
        elif typ == 'years':
            if not isinstance(v, list) or not v or len(v) > 20 or v != sorted(set(v)):
                self.err('bad_type', f'{key} 必须为升序不重复的年份数组')
            else:
                for y in v:
                    self.year(y, key)
        elif typ == 'order':
            if v not in ('asc', 'desc'):
                self.err('bad_value', f'{key} 只能是 asc 或 desc')
        elif typ == 'peers':
            self.peers(v, key)
        elif typ == 'ref':
            self.ref(v, key, _DIFFABLE)
        elif typ.startswith('enum:'):
            if v not in typ[5:].split('|'):
                self.err('bad_value', f'{key} 只能是 {typ[5:].replace("|", "、")}')
        elif typ == 'size_near':
            if not isinstance(v, dict) or set(v) - {'company', 'metric', 'k'} or 'company' not in v:
                self.err('bad_type', 'size_near 需要 {company, metric(revenue|assets), k}')
            else:
                self.company(v['company'], 'size_near.company')
                if v.get('metric', 'revenue') not in ('revenue', 'assets'):
                    self.err('bad_value', 'size_near.metric 只能是 revenue 或 assets')
                k = v.get('k', 5)
                if type(k) is not int or not 1 <= k <= 50:
                    self.err('bad_value', 'size_near.k 必须为 1–50 的整数')
        elif typ == 'conditions':
            if not isinstance(v, list) or not 1 <= len(v) <= 3:
                self.err('bad_type', 'conditions 必须为 1–3 个条件（仅支持“且”）')
            else:
                for i, c in enumerate(v):
                    if not isinstance(c, dict) or set(c) != {'metric', 'op', 'threshold'}:
                        self.err('bad_type', f'conditions[{i}] 必须恰好包含 metric、op、threshold')
                        continue
                    self.metric(c['metric'], f'conditions[{i}].metric')
                    if c['op'] not in _OPS_CMP:
                        self.err('bad_value', f'conditions[{i}].op 只能是 gt/ge/lt/le')
                    if type(c['threshold']) not in (int, float) or not math.isfinite(c['threshold']):
                        self.err('bad_type', f'conditions[{i}].threshold 必须为有限数值')
        elif typ == 'sort_by':
            if not isinstance(v, dict) or set(v) - {'metric', 'order'} or 'metric' not in v:
                self.err('bad_type', 'sort_by 需要 {metric, order}')
            else:
                self.metric(v['metric'], 'sort_by.metric')
                if 'order' in v and v['order'] not in ('asc', 'desc'):
                    self.err('bad_value', 'sort_by.order 只能是 asc 或 desc')
        elif typ == 'group_by':
            if not isinstance(v, dict) or set(v) != _GROUP_BY_KEYS:
                self.err('bad_type', 'group_by 必须恰好包含 metric、op、threshold')
            else:
                self.metric(v['metric'], 'group_by.metric')
                if v['op'] not in _OPS_CMP:
                    self.err('bad_value', 'group_by.op 只能是 gt/ge/lt/le')
                if type(v['threshold']) not in (int, float) or not math.isfinite(v['threshold']):
                    self.err('bad_type', 'group_by.threshold 必须为有限数值')
        elif typ == 'outcome':
            if not isinstance(v, dict) or set(v) != _OUTCOME_KEYS:
                self.err('bad_type', 'outcome 必须恰好包含 metric、horizon、event')
            else:
                self.metric(v['metric'], 'outcome.metric')
                if type(v['horizon']) is not int or not 0 <= v['horizon'] <= 3:
                    self.err('bad_value', 'outcome.horizon 必须为 0–3 的整数')
                if v['event'] not in ('decrease', 'increase', 'change_magnitude'):
                    self.err('bad_value', 'outcome.event 只能是 decrease、increase、change_magnitude')
        elif typ == 'chain_order':
            if not isinstance(v, list) or sorted(v) != sorted(DEFAULT_DUPONT_CHAIN_ORDER):
                self.err('bad_value', f'chain_order 必须是 {list(DEFAULT_DUPONT_CHAIN_ORDER)} 的一个排列')
        elif typ == 'expr':
            if not isinstance(v, dict):
                self.err('bad_type', 'expr 必须为表达式对象')
        else:  # pragma: no cover
            self.err('internal', f'未知参数类型 {typ}')

    def step(self, idx: int, step: Any) -> None:
        if not isinstance(step, dict) or set(step) - {'id', 'op', 'args', 'reason'}:
            self.step_id = f'第 {idx + 1} 步'
            self.err('bad_step', '每步只能包含 id、op、args、reason')
            return
        sid = step.get('id')
        self.step_id = sid if isinstance(sid, str) else f'第 {idx + 1} 步'
        if sid != f'R{idx + 1}':
            self.err('bad_id', f'步骤编号必须依次为 R1、R2……，这里应为 R{idx + 1}')
        op = step.get('op')
        if op not in OP_SPECS:
            self.err('unknown_op', f'未知操作 {op!r}，可用：{"、".join(OP_SPECS)}')
            return
        args = step.get('args')
        if not isinstance(args, dict):
            self.err('bad_args', 'args 必须为对象')
            return
        spec = OP_SPECS[op]
        missing = [k for k in spec['required'] if k not in args]
        unknown = sorted(set(args) - set(spec['required']) - set(spec['optional']))
        if missing:
            self.err('missing_arg', f'{op} 缺少参数：{"、".join(missing)}')
        if unknown:
            self.err('unknown_arg', f'{op} 不接受参数：{"、".join(unknown)}')
        before = len(self.errors)
        for k, typ in {**spec['required'], **spec['optional']}.items():
            if k in args:
                self.check_type(typ, args[k], k, args)
        if len(self.errors) == before:
            self.cross_checks(op, args)
        if isinstance(sid, str):
            self.produced[sid] = spec['produces']

    def cross_checks(self, op: str, args: dict) -> None:
        if op in ('cross_section', 'screen', 'group_compare', 'derive') and 'peers' not in args:
            if len(self.panel.industries(args['year'])) != 1:
                self.err('missing_arg', f'{op} 需要 peers（行业名称或 peer_set 结果）：该年有多个行业')
        if op == 'peer_set':
            modes = [k for k in ('industry', 'codes', 'size_near') if k in args]
            if len(modes) > 1:
                self.err('bad_args', 'peer_set 只能在 industry、codes、size_near 中选一种')
            if not modes and len(self.panel.industries(args['year'])) != 1:
                self.err('missing_arg', 'peer_set 需要指定 industry：该年有多个行业')
        if op == 'trend' and args['start_year'] >= args['end_year']:
            self.err('bad_value', 'trend 的 start_year 必须早于 end_year')
        if op == 'decompose':
            by = args.get('base_year')
            if args['kind'] in ('dupont', 'profit'):
                by = by if by is not None else args['year'] - 1
                if by >= args['year']:
                    self.err('bad_value', 'base_year 必须早于 year')
                elif by not in self.years:
                    self.err('year_out_of_range', f'base_year={by} 不在数据集年份内')
            elif 'base_year' in args:
                self.err('unknown_arg', 'expense_structure 不需要 base_year')
            if 'chain_order' in args and args['kind'] != 'dupont':
                self.err('unknown_arg', '只有 dupont 拆解接受 chain_order')
        if op == 'group_compare':
            out = args['outcome']
            if out['event'] == 'change_magnitude' and args.get('summary', 'event_rate') != 'mean_diff':
                self.err('bad_args', 'event=change_magnitude 需要 summary=mean_diff')
            if args['year'] + out['horizon'] not in self.years:
                self.err('year_out_of_range', f'结果年份 {args["year"] + out["horizon"]} 不在数据集内')
            gm = canonical_metric_id(args['group_by']['metric'])
            if min(get_metric(gm).get('window_offsets') or [0]) < -10:  # pragma: no cover
                self.err('bad_value', '分组指标窗口异常')
        if op == 'derive':
            from ..tools import MAX_EXPR_DEPTH, ToolRunner, _ExprError

            class _E:
                _analyze_expr_ast = ToolRunner._analyze_expr_ast

            try:
                _, _, max_off = _E()._analyze_expr_ast(args['expr'], depth=1, max_depth=MAX_EXPR_DEPTH, active_ids=set(), shift=0)
            except _ExprError as exc:
                self.err('bad_expr', exc.message)
                return
            except (ValueError, TypeError, KeyError) as exc:
                self.err('bad_expr', f'表达式不合法：{exc}')
                return
            if args.get('role', 'group') == 'group' and max_off > 0:
                self.err('lookahead', f'分组变量禁止使用未来年份（+{max_off}）')


def validate_program(program: Any, panel: Panel, *, template: str = 'general') -> list[dict[str, Any]]:
    v = _Validator(panel, template)
    if not isinstance(program, dict) or set(program) - {'steps', 'note'} or not isinstance(program.get('steps'), list):
        return [{'step': None, 'code': 'bad_program', 'message': '程序必须为 {"steps": [...]}'}]
    steps = program['steps']
    if not steps:
        return [{'step': None, 'code': 'empty_program', 'message': '程序至少需要一个步骤'}]
    if len(steps) > MAX_STEPS:
        return [{'step': None, 'code': 'too_many_steps', 'message': f'一个程序最多 {MAX_STEPS} 步'}]
    seen: set[str] = set()
    for i, step in enumerate(steps):
        v.step(i, step)
        if isinstance(step, dict):
            key = _canon({'op': step.get('op'), 'args': step.get('args')})
            if key in seen:
                v.err('duplicate_step', '与前面的步骤完全相同，不重复执行')
            seen.add(key)
    return v.errors


# ---------------------------------------------------------------- 执行

class _Runner:
    def __init__(self, panel: Panel, template: str):
        self.panel = panel
        self.template = template
        self.results: dict[str, dict[str, Any]] = {}

    # -- 参照系
    def peer_codes(self, peers: Any, year: int) -> tuple[list[str], str]:
        if isinstance(peers, dict):
            res = self.results[peers['ref']]
            return [m['code'] for m in res['output']['members']], f'{peers["ref"]} 名单'
        if isinstance(peers, str):
            return self.panel.members(year, peers), peers
        inds = self.panel.industries(year)
        return self.panel.members(year, inds[0]), inds[0]

    def nm(self, code: str, year: int | None = None) -> str:
        return self.panel.name(code, year)

    # -- 各操作
    def op_peer_set(self, a: dict) -> tuple[dict, list]:
        year = a['year']
        if 'codes' in a:
            codes = sorted(dict.fromkeys(a['codes']))
            mode, basis = 'list', '指定名单'
            missing_year = [c for c in codes if not self.panel.has_year(c, year)]
            codes = [c for c in codes if c not in missing_year]
        elif 'size_near' in a:
            sn = a['size_near']
            field, k, anchor = sn.get('metric', 'revenue'), sn.get('k', 5), sn['company']
            ind = self.panel.industry(anchor, year)
            pool = self.panel.members(year, ind) if ind else []
            av = self.panel.raw(anchor, field, year)
            missing_year = []
            if av is None:
                codes = []
            else:
                cand = [(abs(self.panel.raw(c, field, year) - av), c) for c in pool
                        if c != anchor and self.panel.raw(c, field, year) is not None]
                codes = sorted([anchor] + [c for _, c in sorted(cand)[:k]])
            mode, basis = 'size_near', f'与 {self.nm(anchor, year)} 同行业、{year} 年{get_metric(field)["zh_name"]}最接近的 {k} 家'
        else:
            ind = a.get('industry') or self.panel.industries(year)[0]
            codes = self.panel.members(year, ind)
            mode, basis, missing_year = 'industry', ind, []
        members = [{'code': c, 'name': self.nm(c, year)} for c in codes]
        sig = []
        if len(members) < SMALL_SAMPLE_N:
            sig.append(_signal('small_sample', f'比较对象只有 {len(members)} 家', n=len(members)))
        out = {'mode': mode, 'basis': basis, 'year': year, 'n': len(members), 'members': members}
        if missing_year:
            out['dropped_no_data'] = missing_year
        return out, sig

    def op_series(self, a: dict) -> tuple[dict, list]:
        code, years = a['company'], a['years']
        metrics_out, sig = [], []
        for m in a['metrics']:
            mid = canonical_metric_id(m)
            pts, prev = [], None
            for y in years:
                v, err = self.panel.metric(code, mid, y)
                p: dict[str, Any] = {'year': y, 'value': num(v), 'reason': err}
                if v is not None and prev is not None:
                    p['delta_from_prev'] = num(v - prev[1])
                    p['prev_year'] = prev[0]
                    p['direction'] = 'increase' if v > prev[1] else 'decrease' if v < prev[1] else 'flat'
                pts.append(p)
                if v is not None:
                    prev = (y, v)
            avail = [p for p in pts if p['value'] is not None]
            metrics_out.append({'metric_id': mid, 'zh_name': get_metric(mid)['zh_name'], 'unit': get_metric(mid)['unit'],
                                'points': pts, 'available_n': len(avail)})
            if not avail:
                sig.append(_signal('target_missing', f'{get_metric(mid)["zh_name"]}在所选年份都无法计算', metric=mid))
            elif len(avail) == 1:
                sig.append(_signal('single_point', f'{get_metric(mid)["zh_name"]}只有 1 个可用年份，无法判断趋势', metric=mid))
            if avail and len(years) - len(avail) and Fraction(len(years) - len(avail), len(years)) > HIGH_MISSING_SHARE:
                sig.append(_signal('high_missing', f'{get_metric(mid)["zh_name"]}缺失 {len(years) - len(avail)}/{len(years)} 年', metric=mid))
        return {'company': code, 'name': self.nm(code), 'years': years, 'metrics': metrics_out}, sig

    def op_cross_section(self, a: dict) -> tuple[dict, list]:
        mid, year = canonical_metric_id(a['metric']), a['year']
        order = a.get('order') or _sem.default_rank_order(mid)
        codes, basis = self.peer_codes(a.get('peers'), year)
        target = a.get('target')
        if target and target not in codes:
            codes = sorted(codes + [target])
        items, excluded = [], {}
        for c in codes:
            v, err = self.panel.metric(c, mid, year)
            if v is None:
                excluded[c] = err
            else:
                items.append({'code': c, 'name': self.nm(c, year), 'value_frac': v})
        ranked = rank_metric_items(items, order=order)
        out: dict[str, Any] = {
            'metric_id': mid, 'zh_name': get_metric(mid)['zh_name'], 'unit': get_metric(mid)['unit'],
            'year': year, 'basis': basis, 'order': order, 'order_default': 'order' not in a,
            'n': len(ranked), 'excluded': excluded,
            'members': [{'code': r['code'], 'name': r['name'], 'value': num(r['value_frac']), 'rank': r['rank'],
                         'tie_count': r['tie_count'], 'percentile': num(r['percentile_frac'])} for r in ranked],
        }
        sig = []
        if ranked:
            q = exact_quantiles([r['value_frac'] for r in ranked])
            out['stats'] = {k: num(v) for k, v in q.items()}
        if len(ranked) < SMALL_SAMPLE_N:
            sig.append(_signal('small_sample', f'有效样本只有 {len(ranked)} 家', n=len(ranked)))
        total = len(ranked) + len(excluded)
        if total and Fraction(len(excluded), total) > HIGH_MISSING_SHARE:
            sig.append(_signal('high_missing', f'{len(excluded)}/{total} 家无法计算该指标'))
        if target:
            hit = next((r for r in ranked if r['code'] == target), None)
            if hit is None:
                out['target'] = {'code': target, 'name': self.nm(target), 'available': False, 'reason': excluded.get(target)}
                sig.append(_signal('target_missing', f'{self.nm(target)}的{get_metric(mid)["zh_name"]}无法计算：{excluded.get(target)}'))
            else:
                med = q['median']
                out['target'] = {'code': target, 'name': hit['name'], 'available': True, 'value': num(hit['value_frac']),
                                 'rank': hit['rank'], 'tie_count': hit['tie_count'], 'percentile': num(hit['percentile_frac']),
                                 'diff_vs_median': num(hit['value_frac'] - med)}
                pct = hit['percentile_frac']
                if len(ranked) >= SMALL_SAMPLE_N and (pct <= OUTLIER_PCT or pct >= 100 - OUTLIER_PCT):
                    sig.append(_signal('outlier_target', f'{hit["name"]}处于同业{"最高" if pct >= 50 else "最低"}一端（分位 {float(pct):.1f}）'))
        return out, sig

    def op_trend(self, a: dict) -> tuple[dict, list]:
        code, mid = a['company'], canonical_metric_id(a['metric'])
        y0, y1 = a['start_year'], a['end_year']
        pts = []
        for y in range(y0, y1 + 1):
            v, err = self.panel.metric(code, mid, y)
            pts.append((y, v, err))
        avail = [(y, v) for y, v, _ in pts if v is not None]
        v0, v1 = pts[0][1], pts[-1][1]
        out: dict[str, Any] = {'company': code, 'name': self.nm(code), 'metric_id': mid, 'zh_name': get_metric(mid)['zh_name'],
                               'unit': get_metric(mid)['unit'], 'start_year': y0, 'end_year': y1,
                               'start': num(v0), 'end': num(v1),
                               'points': [{'year': y, 'value': num(v), 'reason': e} for y, v, e in pts]}
        sig = []
        if v0 is None or v1 is None:
            sig.append(_signal('single_point' if len(avail) <= 1 else 'high_missing',
                               f'{y0 if v0 is None else y1} 年无法计算，区间变化不可得'))
            return out, sig
        out['change'] = num(v1 - v0)
        is_pct = get_metric(mid)['unit'] in ('%', 'percentage_point')
        out['change_unit'] = '个百分点' if is_pct else get_metric(mid)['unit']
        if not is_pct:
            if v0 > 0:
                out['change_rate_pct'] = num(100 * (v1 - v0) / v0)
                if v1 > 0:
                    n = y1 - y0
                    out['cagr_pct_approx'] = round((float(v1 / v0) ** (1 / n) - 1) * 100, 6)
            else:
                sig.append(_signal('sign_change', '期初值非正，变化率没有意义'))
        steps = []
        for (ya, va), (yb, vb) in zip(avail, avail[1:]):
            steps.append('increase' if vb > va else 'decrease' if vb < va else 'flat')
        out['yearly_directions'] = steps
        out['consecutive_increase'] = bool(steps) and all(s == 'increase' for s in steps) and len(avail) == len(pts)
        out['consecutive_decrease'] = bool(steps) and all(s == 'decrease' for s in steps) and len(avail) == len(pts)
        out['pattern'] = ('持续上升' if out['consecutive_increase'] else '持续下降' if out['consecutive_decrease']
                          else '有升有降' if len(set(steps) - {'flat'}) > 1 else '基本单向但有持平或缺年')
        if len(avail) < len(pts):
            sig.append(_signal('high_missing', f'区间内 {len(pts) - len(avail)} 个年份无法计算'))
        return out, sig

    def op_decompose(self, a: dict) -> tuple[dict, list]:
        code, kind, year = a['company'], a['kind'], a['year']
        ymap = self.panel.year_map(code)
        out: dict[str, Any] = {'company': code, 'name': self.nm(code, year), 'kind': kind, 'year': year}
        sig = []
        if kind == 'dupont':
            by = a.get('base_year', year - 1)
            order = list(a.get('chain_order') or DEFAULT_DUPONT_CHAIN_ORDER)
            dec = evaluate_dupont_change(ymap, by, year, chain_order=order)
            out['base_year'] = by
            out['available'] = bool(dec.get('ok'))
            if not dec.get('ok'):
                out['reason'] = dec.get('reason')
                sig.append(_signal('target_missing', f'杜邦拆解无法计算：{dec.get("reason")}'))
                return out, sig
            keys = ('chain_order', 'reverse_order', 'roe_base_fraction', 'roe_curr_fraction', 'delta_roe_fraction',
                    'base_factors_fraction', 'curr_factors_fraction', 'contributions_fraction',
                    'reverse_contributions_fraction', 'dominant_factors', 'order_sensitive', 'identity_exact')
            for k in keys:
                out[k] = deepcopy(dec[k])
            out['roe_base'] = num(Fraction(dec['roe_base_fraction']))
            out['roe_curr'] = num(Fraction(dec['roe_curr_fraction']))
            out['delta_roe'] = num(Fraction(dec['delta_roe_fraction']))
            if dec.get('order_sensitive'):
                sig.append(_signal('order_sensitive', '正序与逆序替代的主导因素不同，归因对顺序敏感'))
            return out, sig
        if kind == 'profit':
            by = a.get('base_year', year - 1)
            r0, r1 = self.panel.raw(code, 'revenue', by), self.panel.raw(code, 'revenue', year)
            p0, p1 = self.panel.raw(code, 'profit', by), self.panel.raw(code, 'profit', year)
            out['base_year'] = by
            if None in (r0, r1, p0, p1) or r0 <= 0 or r1 <= 0:
                out['available'] = False
                out['reason'] = '缺营业收入或净利润，或营业收入非正'
                sig.append(_signal('target_missing', '净利润拆解无法计算：' + out['reason']))
                return out, sig
            m0, m1 = p0 / r0, p1 / r1
            rev_effect = (r1 - r0) * m0
            margin_effect = r1 * (m1 - m0)
            out.update({'available': True, 'profit_base': num(p0), 'profit_curr': num(p1), 'profit_change': num(p1 - p0),
                        'revenue_base': num(r0), 'revenue_curr': num(r1),
                        'net_margin_base_pct': num(100 * m0), 'net_margin_curr_pct': num(100 * m1),
                        'revenue_effect': num(rev_effect), 'margin_effect': num(margin_effect),
                        'identity_exact': rev_effect + margin_effect == p1 - p0,
                        'formula': '净利润变化 = (营收₁ − 营收₀) × 净利率₀ + 营收₁ × (净利率₁ − 净利率₀)'})
            return out, sig
        # expense_structure
        rev = self.panel.raw(code, 'revenue', year)
        if rev is None or rev <= 0:
            out['available'] = False
            out['reason'] = '缺营业收入或营业收入非正'
            sig.append(_signal('target_missing', '费用结构无法计算：' + out['reason']))
            return out, sig
        items = []
        for f in ('cost_of_revenue', 'sga_expense', 'sales_expense', 'admin_expense', 'rd_expense', 'finance_expense'):
            if f == 'sga_expense' and self.panel.raw(code, 'sales_expense', year) is not None:
                continue  # 已单独披露销售、管理费用时不再列合计，避免重复
            v = self.panel.raw(code, f, year)
            applicable = _sem.applicability(f, self.template)['ok']
            items.append({'field': f, 'zh_name': get_metric(f)['zh_name'], 'amount': num(v),
                          'share_of_revenue_pct': num(100 * v / rev) if v is not None else None,
                          'applicable': applicable})
        out.update({'available': True, 'revenue': num(rev), 'items': items})
        miss = [i['zh_name'] for i in items if i['amount'] is None and i['applicable']]
        if miss:
            sig.append(_signal('high_missing', '未披露：' + '、'.join(miss)))
        return out, sig

    def op_screen(self, a: dict) -> tuple[dict, list]:
        year = a['year']
        codes, basis = self.peer_codes(a.get('peers'), year)
        conds = [{'metric': canonical_metric_id(c['metric']), 'op': c['op'], 'threshold': Fraction(str(c['threshold']))}
                 for c in a['conditions']]
        sb = a.get('sort_by') or {}
        sort_m = canonical_metric_id(sb.get('metric') or conds[0]['metric'])
        sort_o = sb.get('order') or 'desc'
        eval_ms = list(dict.fromkeys([c['metric'] for c in conds] + [sort_m]))
        eligible, excluded = [], {}
        for c in codes:
            vals, miss = {}, None
            for m in eval_ms:
                v, err = self.panel.metric(c, m, year)
                if v is None:
                    miss = f"{get_metric(m)['zh_name']}: {err}"
                    break
                vals[m] = v
            if miss:
                excluded[c] = miss
            else:
                eligible.append({'code': c, 'name': self.nm(c, year), 'vals': vals})
        pool, funnel = list(eligible), []
        for i, cnd in enumerate(conds):
            fn = _OPS_CMP[cnd['op']]
            passed = [r for r in pool if fn(r['vals'][cnd['metric']], cnd['threshold'])]
            out_rows = [r for r in pool if r not in passed]
            funnel.append({'step': i + 1, 'metric': cnd['metric'], 'zh_name': get_metric(cnd['metric'])['zh_name'],
                           'op': cnd['op'], 'threshold': num(cnd['threshold']), 'input_count': len(pool),
                           'passed_count': len(passed), 'filtered_out_codes': [r['code'] for r in out_rows]})
            pool = passed
        ranked = rank_metric_items([{'code': r['code'], 'name': r['name'], 'value_frac': r['vals'][sort_m], 'vals': r['vals']}
                                    for r in pool], order=sort_o)
        top_n = a.get('top_n')
        tie_ext = False
        if top_n is not None and len(ranked) > top_n:
            cut = ranked[top_n - 1]['rank']
            sel = [r for r in ranked if r['rank'] <= cut]
            tie_ext = len(sel) > top_n
        else:
            sel = ranked
        out = {'year': year, 'basis': basis, 'eligible_n': len(eligible), 'excluded': excluded, 'funnel': funnel,
               'sort_by': {'metric': sort_m, 'order': sort_o}, 'top_n': top_n, 'cutoff_tie_extended': tie_ext,
               'matched_n': len(sel),
               'matched': [{'code': r['code'], 'name': r['name'], 'rank': r['rank'], 'tie_count': r['tie_count'],
                            'values': {m: num(v) for m, v in sorted(r['vals'].items())}} for r in sel]}
        sig = []
        if not sel:
            sig.append(_signal('empty_result', '没有公司满足全部条件'))
        if len(eligible) < SMALL_SAMPLE_N:
            sig.append(_signal('small_sample', f'可参与筛选的公司只有 {len(eligible)} 家', n=len(eligible)))
        total = len(eligible) + len(excluded)
        if total and Fraction(len(excluded), total) > HIGH_MISSING_SHARE:
            sig.append(_signal('high_missing', f'{len(excluded)}/{total} 家因缺数据未参与筛选'))
        return out, sig

    def op_group_compare(self, a: dict) -> tuple[dict, list]:
        year = a['year']
        gb, oc = a['group_by'], a['outcome']
        gm, om = canonical_metric_id(gb['metric']), canonical_metric_id(oc['metric'])
        th, fn = Fraction(str(gb['threshold'])), _OPS_CMP[gb['op']]
        horizon, event = oc['horizon'], oc['event']
        summary = a.get('summary', 'event_rate')
        codes, basis = self.peer_codes(a.get('peers'), year)
        rows, excluded = [], {}
        for c in codes:
            g, gerr = self.panel.metric(c, gm, year)
            if g is None:
                excluded[c] = gerr
                continue
            now, e1 = self.panel.metric(c, om, year)
            later, e2 = self.panel.metric(c, om, year + horizon)
            if now is None or later is None:
                excluded[c] = e1 or e2
                continue
            hit = later > now if event == 'increase' else later < now
            rows.append({'code': c, 'in_group': fn(g, th), 'group_value': g, 'change': later - now, 'hit': hit})
        groups = []
        for flag in (True, False):
            sub = [r for r in rows if r['in_group'] is flag]
            n, k = len(sub), sum(r['hit'] for r in sub)
            g = {'in_group': flag, 'n': n, 'event_count': k, 'rate': num(Fraction(k, n)) if n else None,
                 'mean_change': num(sum((r['change'] for r in sub), Fraction(0)) / n) if n else None,
                 'codes': sorted(r['code'] for r in sub)}
            groups.append(g)
        out: dict[str, Any] = {'year': year, 'basis': basis, 'group_by': {'metric': gm, 'op': gb['op'], 'threshold': num(th)},
                               'outcome': {'metric': om, 'horizon': horizon, 'event': event}, 'summary': summary,
                               'groups': groups, 'excluded': excluded}
        g0, g1 = groups
        sig = []
        if summary == 'mean_diff':
            obs = [r['change'] for r in sorted(rows, key=lambda r: r['code']) if r['in_group']]
            ctl = [r['change'] for r in sorted(rows, key=lambda r: r['code']) if not r['in_group']]
            seed = a.get('permutation_seed', 42)
            n_perm = a.get('n_permutations', 2000)
            test = permutation_mean_diff_test(obs, ctl, seed=seed, n_permutations=n_perm)
            out['test'] = {'method': 'permutation_mean_diff', **{k: test.get(k) for k in
                           ('p_value', 'p_value_fraction', 'obs_diff_fraction', 'permutation_seed', 'n_permutations', 'algorithm_version', 'suppressed', 'suppressed_code')}}
            if g0['n'] and g1['n']:
                out['diff'] = num(Fraction(g0['mean_change']['fraction']) - Fraction(g1['mean_change']['fraction']))
        else:
            test = fisher_exact_two_sided(g0['event_count'], g0['n'] - g0['event_count'], g1['event_count'], g1['n'] - g1['event_count'])
            out['test'] = {'method': 'fisher_exact', **{k: test.get(k) for k in ('p_value', 'p_value_fraction', 'suppressed', 'suppressed_code')}}
            if g0['n'] and g1['n']:
                out['diff_pp'] = num(100 * (Fraction(g0['event_count'], g0['n']) - Fraction(g1['event_count'], g1['n'])))
        if min(g0['n'], g1['n']) < SMALL_SAMPLE_N:
            sig.append(_signal('small_sample', f'两组样本为 {g0["n"]} 家与 {g1["n"]} 家，至少一组少于 {SMALL_SAMPLE_N} 家'))
        p = out['test'].get('p_value')
        if p is None or p >= 0.1:
            sig.append(_signal('inconclusive', '组间差异未得到检验支持' + (f'（p={p:.3f}）' if p is not None else '（无法检验）')))
        total = len(rows) + len(excluded)
        if total and Fraction(len(excluded), total) > HIGH_MISSING_SHARE:
            sig.append(_signal('high_missing', f'{len(excluded)}/{total} 家因缺数据未参与比较'))
        return out, sig

    def op_derive(self, a: dict) -> tuple[dict, list]:
        from ..tools import MAX_EXPR_DEPTH, ToolRunner

        class _E:
            _analyze_expr_ast = ToolRunner._analyze_expr_ast
            _eval_expr_ast = ToolRunner._eval_expr_ast

        e = _E()
        unit, offsets, _ = e._analyze_expr_ast(a['expr'], depth=1, max_depth=MAX_EXPR_DEPTH, active_ids=set(), shift=0)
        year = a['year']
        codes, basis = self.peer_codes(a.get('peers'), year)
        vals, excluded = [], {}
        for c in codes:
            v, err = e._eval_expr_ast(a['expr'], self.panel.year_map(c), year, 0)
            if err is not None or v is None:
                excluded[c] = err or '计算失败'
                continue
            vals.append({'code': c, 'name': self.nm(c, year),
                         'value': {'value': bool(v), 'fraction': None} if isinstance(v, bool) else num(Fraction(v))})
        out = {'name': a['name'], 'year': year, 'basis': basis, 'unit': unit, 'role': a.get('role', 'group'),
               'required_years': sorted(year + o for o in offsets), 'n': len(vals), 'values': vals, 'excluded': excluded}
        sig = []
        if len(vals) < SMALL_SAMPLE_N:
            sig.append(_signal('small_sample', f'只有 {len(vals)} 家可计算'))
        return out, sig

    def op_diff_results(self, a: dict) -> tuple[dict, list]:
        b, t = self.results[a['base']['ref']], self.results[a['target']['ref']]
        if b['op'] != t['op']:
            raise OpsValidationError([{'step': None, 'code': 'ref_type', 'message': f'只能比较同类型结果：{b["op"]} 与 {t["op"]}'}])
        items: list[dict[str, Any]] = []

        def add(label: str, x: dict | None, y: dict | None) -> None:
            if not isinstance(x, dict) or not isinstance(y, dict) or x.get('fraction') is None or y.get('fraction') is None:
                items.append({'label': label, 'base': x, 'target': y, 'delta': None})
                return
            items.append({'label': label, 'base': x, 'target': y,
                          'delta': num(Fraction(y['fraction']) - Fraction(x['fraction']))})

        bo, to = b['output'], t['output']
        if b['op'] == 'series':
            tm = {m['metric_id']: {p['year']: p['value'] for p in m['points']} for m in to['metrics']}
            for m in bo['metrics']:
                for p in m['points']:
                    if m['metric_id'] in tm and p['year'] in tm[m['metric_id']]:
                        add(f"{m['zh_name']}@{p['year']}", p['value'], tm[m['metric_id']][p['year']])
        elif b['op'] == 'cross_section':
            for k in ('median', 'q1', 'q3', 'min', 'max'):
                add(f'行业{k}', (bo.get('stats') or {}).get(k), (to.get('stats') or {}).get(k))
            bt, tt = bo.get('target') or {}, to.get('target') or {}
            if bt.get('available') and tt.get('available'):
                add('目标值', bt['value'], tt['value'])
                add('目标分位', bt['percentile'], tt['percentile'])
                items.append({'label': '目标排名', 'base': bt['rank'], 'target': tt['rank'], 'delta': {'value': tt['rank'] - bt['rank'], 'fraction': f"{tt['rank'] - bt['rank']}/1"}})
            add('有效样本数', num(Fraction(bo['n'])), num(Fraction(to['n'])))
        elif b['op'] == 'trend':
            for k in ('start', 'end', 'change', 'change_rate_pct'):
                add(k, bo.get(k), to.get(k))
        elif bo.get('kind') == 'expense_structure' and to.get('kind') == 'expense_structure':
            ti = {i['field']: i for i in to.get('items') or []}
            for i in bo.get('items') or []:
                if i['field'] in ti:
                    add(f"{i['zh_name']}占营收", i.get('share_of_revenue_pct'), ti[i['field']].get('share_of_revenue_pct'))
        else:  # decompose
            for k in ('roe_base', 'roe_curr', 'delta_roe', 'profit_change', 'revenue_effect', 'margin_effect'):
                if k in bo or k in to:
                    add(k, bo.get(k), to.get(k))
        out = {'base': a['base']['ref'], 'target': a['target']['ref'], 'op': b['op'], 'items': items}
        return out, []


def run_program(program: dict, panel: Panel, *, template: str = 'general') -> dict[str, Any]:
    """校验并执行操作程序；非法程序抛出 OpsValidationError（含逐条原因）。"""
    errors = validate_program(program, panel, template=template)
    if errors:
        raise OpsValidationError(errors)
    runner = _Runner(panel, _sem.normalize_template(template))
    steps_out = []
    for step in program['steps']:
        out, sig = getattr(runner, f'op_{step["op"]}')(step['args'])
        body = {'op': step['op'], 'args': deepcopy(step['args']), 'output': out, 'signals': sig}
        res = {'result_id': step['id'], **body, 'reason': step.get('reason'),
               'digest': _digest({**body, 'dataset': panel.dataset_sha256, 'ops_version': OPS_VERSION})}
        runner.results[step['id']] = res
        steps_out.append(res)
    return {
        'ops_version': OPS_VERSION,
        'dataset': panel.dataset_sha256,
        'template': _sem.normalize_template(template),
        'program': deepcopy(program),
        'program_digest': _digest({'program': program, 'dataset': panel.dataset_sha256, 'ops_version': OPS_VERSION}),
        'results': steps_out,
        'signals': [{'result_id': r['result_id'], **s} for r in steps_out for s in r['signals']],
    }


def replay_program(recorded: dict, blob: bytes) -> dict[str, Any]:
    """离线复算：用原始样本重新执行记录下的程序，逐个结果比对摘要与输出。"""
    panel = Panel.from_blob(blob)
    mismatches: list[dict[str, Any]] = []
    if recorded.get('dataset') != panel.dataset_sha256:
        return {'ok': False, 'mismatches': [{'field': 'dataset', 'message': '样本文件与记录的数据集摘要不一致'}]}
    if recorded.get('ops_version') != OPS_VERSION:
        return {'ok': False, 'mismatches': [{'field': 'ops_version', 'message': f'操作集版本 {recorded.get("ops_version")} 无法用 {OPS_VERSION} 复算'}]}
    fresh = run_program(recorded['program'], panel, template=recorded.get('template') or 'general')
    if fresh['program_digest'] != recorded.get('program_digest'):
        mismatches.append({'field': 'program_digest', 'message': '程序摘要不一致'})
    rec_by_id = {r['result_id']: r for r in recorded.get('results') or []}
    for r in fresh['results']:
        old = rec_by_id.get(r['result_id'])
        if old is None:
            mismatches.append({'result_id': r['result_id'], 'message': '记录中缺少该结果'})
            continue
        if old.get('digest') != r['digest']:
            mismatches.append({'result_id': r['result_id'], 'field': 'digest', 'message': '结果摘要不一致'})
        if _canon(old.get('output')) != _canon(r['output']):
            mismatches.append({'result_id': r['result_id'], 'field': 'output', 'message': '输出与重算不一致'})
        if _canon(old.get('signals')) != _canon(r['signals']):
            mismatches.append({'result_id': r['result_id'], 'field': 'signals', 'message': '充分性信号与重算不一致'})
    return {'ok': not mismatches, 'mismatches': mismatches, 'results_checked': len(fresh['results'])}
