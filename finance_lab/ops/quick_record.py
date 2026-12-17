"""G2-7：快速回答的操作程序记录。

快速回答仍由任务插件计算并给出答案；导出时再把每个方案编译成深入研究的操作程序，
在同一份原始数据上运行，记录完整的运行结果（``ops.json``），并核对两条路径给出相同的数字。
离线复核时重新编译、重新运行并重新核对，这样两类研究包都能按操作程序复算。
旧研究包没有 ``ops.json``，仍按任务插件复算（版本适配）。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .compile import check_equivalence, compile_task_plan
from .engine import OPS_VERSION, OpsValidationError, replay_program, run_program
from .panel import Panel

QUICK_OPS_FORMAT = 'g2-7-quick-ops-v1'
REMOVED_REASON = '已按指定条件移除'
_TARGET_TASKS = ('company_lookup', 'dupont', 'peer_compare', 'financial_checks')


def meta_digest(meta: dict | None) -> str | None:
    if not isinstance(meta, dict):
        return None
    return hashlib.sha256(json.dumps(meta, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()


def compile_quick_plan(plan: dict, exclude_codes: list[str] | None, panel: Panel) -> dict:
    """把快速回答的方案编译成操作程序；用户移除的公司改写为同业集合的显式名单。"""
    prog = compile_task_plan(plan, panel=panel)
    excl = {str(c) for c in exclude_codes or []}
    if excl:
        if plan['task'] in _TARGET_TASKS and str(plan.get('company_code')) in excl:
            raise ValueError('目标公司已被移除，没有可对应的操作程序')
        for st in prog['steps']:
            if st['op'] == 'peer_set':
                y = st['args']['year']
                members = st['args'].get('codes')
                if members is None:
                    members = panel.members(y, st['args']['industry'])
                st['args'] = {'year': y, 'codes': [c for c in members if c not in excl]}
    return prog


def _task_view(task_result: dict) -> dict:
    """按指定条件移除的公司不出现在操作程序的同业集合里，比对排除名单时去掉它们。"""
    out = dict(task_result)
    exc = task_result.get('excluded')
    if isinstance(exc, dict):
        out['excluded'] = {c: r for c, r in exc.items() if r != REMOVED_REASON}
    return out


def build_entry(plan: dict, exclude_codes: list[str] | None, task_result: dict, panel: Panel, template: str,
                *, version: str = OPS_VERSION) -> dict[str, Any]:
    """一个方案的操作程序记录：status 为 replayable（已运行并与任务结果核对一致）或 not_compiled（附原因）。"""
    try:
        prog = compile_quick_plan(plan, exclude_codes, panel)
        rec = run_program(prog, panel, template=template, version=version)
    except (OpsValidationError, ValueError, KeyError) as exc:
        return {'status': 'not_compiled', 'reason': str(exc)[:300]}
    diff = _compare(plan, task_result, rec)
    if diff is None:
        return {'status': 'unchecked', 'reason': '任务结果为旧格式（如标准分组比较），未与操作程序逐项核对', 'record': rec}
    if diff:
        return {'status': 'not_equivalent', 'reason': '；'.join(diff[:5]), 'record': rec}
    return {'status': 'replayable', 'record': rec}


def _compare(plan: dict, task_result: dict, rec: dict) -> list[str] | None:
    """逐项核对；任务结果的格式无法核对时返回 None。"""
    try:
        return check_equivalence(plan, _task_view(task_result), rec)
    except (KeyError, TypeError, IndexError, ValueError):
        return None


def verify_entry(entry: dict, plan: dict, exclude_codes: list[str] | None, task_result: dict, blob: bytes,
                 meta: dict | None) -> list[str]:
    """复核一个方案的操作程序记录；返回问题说明（空表示通过）。"""
    status = entry.get('status')
    if status == 'not_compiled':
        return []
    rec = entry.get('record')
    if not isinstance(rec, dict):
        return ['缺少操作程序运行记录']
    panel = Panel.from_blob(blob, meta)
    try:
        prog = compile_quick_plan(plan, exclude_codes, panel)
    except (ValueError, KeyError) as exc:
        return [f'方案无法编译：{exc}']
    if json.dumps(prog, sort_keys=True) != json.dumps(rec.get('program'), sort_keys=True):
        return ['操作程序与方案不一致']
    rp = replay_program(rec, blob, meta)
    if not rp['ok']:
        return [m.get('message', '复算不一致') for m in rp['mismatches'][:5]]
    diff = _compare(plan, task_result, rec)
    if status == 'unchecked':
        return [] if diff is None else ['记录为无法核对，复算时却可以核对']
    if diff is None:
        return ['任务结果的格式无法与操作程序核对']
    if status == 'replayable' and diff:
        return ['操作程序结果与任务结果不一致：' + '；'.join(diff[:3])]
    if status == 'not_equivalent' and not diff:
        return ['记录为不一致，复算却一致']
    if status not in ('replayable', 'not_equivalent', 'unchecked'):
        return [f'未知状态 {status!r}']
    return []


def build_ops_file(plans: list[dict], results: list[dict], blob: bytes, meta: dict | None, template: str) -> dict[str, Any]:
    """研究包里的 ``ops.json``：按结果逐个记录编译后的操作程序与运行结果。"""
    panel = Panel.from_blob(blob, meta)
    by_plan = {p['plan_id']: p for p in plans}
    entries = []
    for r in results:
        p = by_plan.get(r.get('plan_id'))
        if p is None:
            continue
        e = build_entry(p.get('params') or {}, r.get('exclude_codes'), r.get('result') or {}, panel, template)
        entries.append({'result_id': r['result_id'], 'plan_id': r['plan_id'], **e})
    return {'format': QUICK_OPS_FORMAT, 'ops_version': OPS_VERSION, 'template': template,
            'meta_sha256': meta_digest(meta), 'entries': entries}


def verify_ops_file(ops_file: Any, plans: list[dict], results: list[dict], blob: bytes, meta: dict | None) -> tuple[list[dict], dict]:
    """复核 ``ops.json``。返回 (不一致清单, 统计)；不一致项的格式与研究包复核的其它条目相同。"""
    bad: list[dict] = []
    stats = {'replayed': 0, 'not_compiled': 0}

    def add(rid: str | None, pid: str | None, field: str, msg: str) -> None:
        bad.append({'plan_id': pid, 'result_id': rid, 'file': 'ops.json', 'field': field, 'message': msg})

    if not isinstance(ops_file, dict) or ops_file.get('format') != QUICK_OPS_FORMAT:
        add(None, None, 'format', '操作程序记录的格式无法识别')
        return bad, stats
    if ops_file.get('meta_sha256') != meta_digest(meta):
        # 本地私有数据的研究包不随附 dataset.json：不算失败（任务插件复算照常），只说明本项跳过
        stats['skipped'] = '没有取得导出时的口径元数据（dataset.json），未按操作程序复算'
        return bad, stats
    by_plan = {p['plan_id']: p for p in plans if isinstance(p, dict) and 'plan_id' in p}
    by_rid = {e.get('result_id'): e for e in ops_file.get('entries') or [] if isinstance(e, dict)}
    for r in results:
        rid, pid = r.get('result_id'), r.get('plan_id')
        e = by_rid.get(rid)
        if e is None or e.get('plan_id') != pid or pid not in by_plan:
            add(rid, pid, 'entries', '缺少该结果的操作程序记录')
            continue
        if (by_plan[pid].get('params') or {}).get('task') == 'financial_checks' and e.get('status') != 'replayable':
            add(rid, pid, 'status', '五项财务检查须有已核对且可复算的操作记录')
            continue
        if e.get('status') == 'not_compiled':
            stats['not_compiled'] += 1
            continue
        for msg in verify_entry(e, by_plan[pid].get('params') or {}, r.get('exclude_codes'), r.get('result') or {}, blob, meta):
            add(rid, pid, 'record', msg)
        stats['replayed'] += 1
    return bad, stats


def quick_evidence(plan: dict, exclude_codes: list[str] | None, task_result: dict, blob: bytes, meta: dict | None,
                   *, template: str, currency: str, snapshot_id: str | None) -> dict[str, Any]:
    """快速回答的计算依据：编译成操作程序后，与深入研究共用同一个证据接口（口径、公式、原始字段、精确值）。"""
    from ..research import summarize_result
    from ..research_branch import inspect_evidence

    panel = Panel.from_blob(blob, meta)
    entry = build_entry(plan, exclude_codes, task_result, panel, template)
    base = {'entries': [], 'summary': [], 'currency': currency, 'snapshot': snapshot_id or panel.dataset_sha256,
            'operation': None, 'ops_status': entry['status'], 'ops_reason': entry.get('reason')}
    if entry['status'] != 'replayable':
        return base
    rec = entry['record']
    if plan['task'] == 'financial_checks':
        record = rec['results'][0]['output']
        base.update(operation='financial_checks', ops_version=rec['ops_version'],
                    financial_checks=record['checks'])
        return base
    results = [{**r, 'summary': summarize_result(r, currency)} for r in rec['results'] if r['op'] != 'peer_set']
    fake = {'results': results, 'currency': currency, 'snapshot': {'id': base['snapshot']}, 'dataset': rec['dataset']}
    for r in results:
        ev = inspect_evidence(fake, panel, r['result_id'])
        base['entries'] += ev['entries']
        base['summary'] += ev['summary']
    base['operation'] = '、'.join(r['op'] for r in results)
    base['ops_version'] = rec['ops_version']
    return base
