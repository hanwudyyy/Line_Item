"""Built-in `screen` task plugin preserving exact 0.2 behavior and report/replay parity."""
from __future__ import annotations

import hashlib
import json
import math
from copy import deepcopy
from fractions import Fraction
from typing import Any, Callable

from .base import OPS_MAP, TaskPlugin, fraction_str, validate_group_by_clause


class ScreenTask(TaskPlugin):
    task_id = 'screen'
    task_version = '0.1'
    tool_name = 'group_compare'

    def input_contract(self) -> dict:
        return {
            'task': self.task_id,
            'task_version': self.task_version,
            'tool_name': self.tool_name,
            'allowed_plan_keys': sorted(self.allowed_plan_keys),
            'allowed_change_keys': sorted(self.allowed_change_keys or self.allowed_plan_keys),
            'requires_outcome': False,
        }

    def validate_plan_fields(
        self,
        plan: dict,
        context: dict,
        *,
        available_fields: set[str],
        available_years: set[int],
    ) -> dict | None:
        _gb, err = validate_group_by_clause(plan, available_fields, available_years)
        if err is not None:
            return err
        if plan.get('outcome') is not None:
            return {'ok': False, 'status': 'invalid_plan', 'error': 'screen 任务不应设置 outcome'}
        return None

    def execute(
        self,
        plan: dict,
        *,
        selected: list[tuple[str, str, dict[int, dict[str, Fraction | None]]]],
        dataset_sha256: str,
        exclude_set: set[str],
        excluded: dict[str, str],
        compute_metric,
        rule_version: str,
    ) -> dict:
        year = int(plan['year'])
        gb = plan['group_by']
        g_metric = gb['metric']
        op_fn = OPS_MAP[gb['op']]
        threshold = Fraction(str(gb['threshold_pp']))

        records = []
        for code, name, ymap in selected:
            if code in exclude_set:
                excluded[code] = '已按指定条件移除'
                continue
            g_val, g_err = compute_metric(g_metric, ymap, year)
            if g_err is not None or g_val is None:
                excluded[code] = g_err or '缺少必要字段'
                continue
            observed = op_fn(g_val, threshold)
            records.append(
                {
                    'code': code,
                    'name': name,
                    'metric_value': float(g_val),
                    'matched': observed,
                    'observed': observed,
                }
            )

        groups = []
        for flag in (True, False):
            subset = [r for r in records if r['observed'] == flag]
            groups.append(
                {
                    'n': len(subset),
                    'matched': len(subset) if flag else 0,
                    'rate': len(subset) / len(records) if records else None,
                }
            )

        result = {
            'version': rule_version,
            'dataset': dataset_sha256,
            'params': deepcopy(plan),
            'records': records,
            'excluded': excluded,
            'groups': groups,
        }
        result['id'] = hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()[:16]
        return result

    def compute_exact_stats(self, result: dict, canon_plan: dict) -> dict[str, Any]:
        records = result.get('records') or []
        obs_recs = [r for r in records if r.get('observed') is True]
        ctrl_recs = [r for r in records if r.get('observed') is False]
        obs_n, ctrl_n = len(obs_recs), len(ctrl_recs)
        obs_cnt = sum(1 for r in obs_recs if bool(r.get('down')))
        ctrl_cnt = sum(1 for r in ctrl_recs if bool(r.get('down')))
        return {
            'task': 'screen',
            'summary_kind': canon_plan.get('summary') or 'event_rate',
            'event': 'decrease',
            'observed': {
                'n': obs_n,
                'count': obs_cnt,
                'rate': Fraction(obs_cnt, obs_n) if obs_n else None,
                'mean_change': None,
                'records': obs_recs,
            },
            'control': {
                'n': ctrl_n,
                'count': ctrl_cnt,
                'rate': Fraction(ctrl_cnt, ctrl_n) if ctrl_n else None,
                'mean_change': None,
                'records': ctrl_recs,
            },
            'exact_diff_pp': None,
            'diff_pp': None,
        }

    def validate_result_bundle(
        self,
        *,
        summary: dict,
        canon_plan: dict,
        records: list[dict],
        groups: list[dict],
    ) -> dict[str, Any]:
        stats = self.compute_exact_stats(summary, canon_plan)
        obs_n, ctrl_n = stats['observed']['n'], stats['control']['n']
        failed: list[str] = []
        if len(groups) < 2:
            failed.append('groups')
        else:
            g0, g1 = groups[0], groups[1]
            total_n = len(records)
            obs_share = Fraction(obs_n, total_n) if total_n else None
            ctrl_share = Fraction(ctrl_n, total_n) if total_n else None
            if g0.get('n') != obs_n:
                failed.append('denominator')
            if g0.get('matched') != obs_n:
                failed.append('matched')
            if g1.get('n') != ctrl_n:
                failed.append('denominator')
            if g1.get('matched') != 0:
                failed.append('matched')
            if obs_share is None and g0.get('rate') is not None:
                failed.append('rate')
            elif obs_share is not None and (g0.get('rate') is None or abs(float(obs_share) - float(g0['rate'])) > 1e-12):
                failed.append('rate')
            if ctrl_share is None and g1.get('rate') is not None:
                failed.append('rate')
            elif ctrl_share is not None and (g1.get('rate') is None or abs(float(ctrl_share) - float(g1['rate'])) > 1e-12):
                failed.append('rate')
        return {
            'failed_fields': sorted(set(failed)),
            'plan_event': 'decrease',
            'observed': stats['observed'],
            'control': stats['control'],
            'exact_diff_pp': None,
            'diff_pp': None,
        }

    def compare_member_record(
        self,
        code: str,
        expected_rec: dict,
        actual_rec: dict,
        add_mismatch: Callable[[str, Any, Any, str], None],
    ) -> bool:
        for bkey in ('observed', 'matched'):
            if bkey not in actual_rec or type(actual_rec[bkey]) is not bool:
                add_mismatch(bkey, expected_rec[bkey], actual_rec.get(bkey), f'成员 {code} 缺少或损坏 {bkey} 布尔标记')
                return False
            if actual_rec[bkey] != expected_rec[bkey]:
                add_mismatch(bkey, expected_rec[bkey], actual_rec[bkey], f'成员 {code} 的 {bkey} 与重算不一致')
                return False
        if actual_rec['matched'] != actual_rec['observed']:
            add_mismatch('matched', actual_rec['observed'], actual_rec['matched'], f'成员 {code} 的 matched 与 observed 不一致')
            return False

        if 'metric_value' not in actual_rec or actual_rec['metric_value'] is None:
            add_mismatch('metric_value', expected_rec['metric_value'], None, f'成员 {code} 缺少必需字段 metric_value')
            return False
        act_mv = actual_rec['metric_value']
        if type(act_mv) not in (int, float) or not math.isfinite(float(act_mv)):
            add_mismatch('metric_value', expected_rec['metric_value'], act_mv, f'成员 {code} 的 metric_value 类型或数值非法')
            return False
        if abs(float(expected_rec['metric_value']) - float(act_mv)) > 1e-6:
            add_mismatch('metric_value', expected_rec['metric_value'], act_mv, f'成员 {code} 的 metric_value 与重算不一致')
            return False

        if actual_rec.get('name') != expected_rec.get('name'):
            add_mismatch('name', expected_rec.get('name'), actual_rec.get('name'), f'成员 {code} 的名称与重算不一致')
            return False
        return True

    def compare_groups(
        self,
        saved_res: dict,
        expected_res: dict,
        exp_stats: dict,
        saved_exact_groups: list[dict] | None,
        add_mismatch: Callable[[str, Any, Any, str], None],
    ) -> None:
        exp_groups = expected_res.get('groups') or []
        act_groups = saved_res.get('groups') or []
        exp_recs = expected_res.get('records') or []
        if len(exp_groups) != len(act_groups):
            add_mismatch('groups', len(exp_groups), len(act_groups), 'groups 数组长度与重算不一致')
            return
        for idx, (eg, ag) in enumerate(zip(exp_groups, act_groups)):
            grp_label = 'observed' if idx == 0 else 'control'
            if ag.get('n') != eg.get('n'):
                add_mismatch('denominator', eg.get('n'), ag.get('n'), f'{grp_label} 组样本数（分母 n）与重算不一致')
            if ag.get('matched') != eg.get('matched'):
                add_mismatch('matched', eg.get('matched'), ag.get('matched'), f'{grp_label} 组命中数 matched 与重算不一致')
            e_rate, a_rate = eg.get('rate'), ag.get('rate')
            if (e_rate is None) != (a_rate is None):
                add_mismatch('rate', e_rate, a_rate, f'{grp_label} 组比例与重算不一致')
            elif e_rate is not None and a_rate is not None and abs(float(e_rate) - float(a_rate)) > 1e-9:
                add_mismatch('rate', e_rate, a_rate, f'{grp_label} 组比例与重算不一致')
            if saved_exact_groups and idx < len(saved_exact_groups):
                seg = saved_exact_groups[idx]
                exp_rf = fraction_str(Fraction(eg['n'], len(exp_recs))) if exp_recs else None
                if seg.get('n') != eg.get('n'):
                    add_mismatch('denominator', eg.get('n'), seg.get('n'), f'exact_groups[{idx}].n 与重算不一致')
                if seg.get('rate_fraction') != exp_rf:
                    add_mismatch('rate', exp_rf, seg.get('rate_fraction'), f'exact_groups[{idx}].rate_fraction 与重算不一致')

    def build_exact_groups(self, recomp: dict, summary_groups: list[dict]) -> list[dict]:
        obs_n = int(recomp['observed']['n'])
        ctrl_n = int(recomp['control']['n'])
        total = obs_n + ctrl_n
        obs_share = Fraction(obs_n, total) if total else None
        ctrl_share = Fraction(ctrl_n, total) if total else None
        return [
            {
                'group': 'observed',
                'n': obs_n,
                'matched': obs_n,
                'rate_fraction': fraction_str(obs_share),
                'rate': float(obs_share) if obs_share is not None else None,
            },
            {
                'group': 'control',
                'n': ctrl_n,
                'matched': 0,
                'rate_fraction': fraction_str(ctrl_share),
                'rate': float(ctrl_share) if ctrl_share is not None else None,
            },
        ]

    def format_condition(
        self,
        plan: dict,
        *,
        metric_labels: dict[str, str],
        op_symbols: dict[str, str],
        exclude_codes: list[str] | None = None,
    ) -> str:
        gb = plan.get('group_by') or {}
        g_metric = metric_labels.get(gb.get('metric', ''), str(gb.get('metric') or '-'))
        op_sym = op_symbols.get(gb.get('op', ''), str(gb.get('op') or ''))
        th_val = gb.get('threshold_pp')
        th_str = f'{th_val:g}' if isinstance(th_val, (int, float)) else str(th_val)
        unit_s = '%' if gb.get('metric') in ('revenue_growth_pct', 'ar_growth_pct') else ' pp'
        desc = f'筛选：{g_metric} {op_sym} {th_str}{unit_s}'
        if exclude_codes:
            desc += f"；移除 `{','.join(exclude_codes)}`"
        return desc

    def format_group_summary(self, recomp: dict, summary_groups: list[dict], group_key: str) -> str:
        n = int(recomp[group_key]['n'])
        return f'命中 {n} 家' if group_key == 'observed' else f'未命中 {n} 家'

    def format_diff(self, recomp: dict) -> str:
        return '不适用（筛选）'

    def render_primary_lines(self, primary: dict, summary: dict, recomp: dict) -> list[str]:
        recs = summary.get('records') or []
        g0 = (summary.get('groups') or [{}])[0]
        matched_names = '、'.join(f"{r['name']}({r['code']})" for r in recs if r.get('observed')) or '无'
        return [f"- **筛选命中**：`{g0.get('n', 0)}/{len(recs)}` 家（{matched_names}）"]
