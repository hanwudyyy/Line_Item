"""Independent research workflow service decoupling study state from UI frameworks."""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Protocol

from .dictionary import DICT_VERSION
from .evidence import (
    create_study,
    get_result_record,
    list_study_executions,
    register_execution,
)
from .intent import interpret_question
from .query import execute_confirmed_plan
from .report import build_report_bundle_zip, generate_study_report
from .storage import _authorize_snapshot, _connect, _run_write_with_lock, init_db


class StaleCandidateError(ValueError):
    """Raised when confirming an outdated, canceled, edited, or superseded candidate."""


def _now_ts() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _new_id(prefix: str) -> str:
    return f'{prefix}_{uuid.uuid4().hex[:12]}'


def compute_candidate_digest(
    *,
    snapshot_id: str,
    dataset_key: str,
    mode: str,
    question: str,
    parent_result_id: str | None,
    revision: int,
    plan: dict | None,
) -> str:
    """Compute a deterministic digest binding a parsed candidate to its exact inputs and revision."""
    payload = {
        'snapshot_id': snapshot_id,
        'dataset_key': dataset_key,
        'mode': mode,
        'question': str(question or '').strip(),
        'parent_result_id': parent_result_id,
        'revision': int(revision),
        'plan': plan,
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()[:16]


def _compute_moved_companies(prev_exec: dict | None, curr_exec: dict) -> list[dict]:
    if prev_exec is None:
        return []
    prev_recs = {r['code']: r for r in ((prev_exec.get('result') or {}).get('records') or [])}
    curr_recs = {r['code']: r for r in ((curr_exec.get('result') or {}).get('records') or [])}
    moved: list[dict] = []
    for code in sorted(set(prev_recs) & set(curr_recs)):
        if bool(prev_recs[code].get('observed')) != bool(curr_recs[code].get('observed')):
            moved.append(
                {
                    'code': code,
                    'name': curr_recs[code].get('name'),
                    'from_observed': bool(prev_recs[code].get('observed')),
                    'to_observed': bool(curr_recs[code].get('observed')),
                }
            )
    return moved


def _hydrate_execution_from_e1_item(item: dict, prev_exec: dict | None) -> dict:
    exec_obj = {
        'plan': deepcopy(item['plan']),
        'parent_plan_id': item.get('parent_plan_id'),
        'diff': deepcopy(item.get('diff') or []),
        'mode': item.get('mode'),
        'model_version': item.get('model_version'),
        'prompt_version': item.get('prompt_version'),
        'confirmed': True,
        'snapshot_id': item['snapshot_id'],
        'result': deepcopy(item['result']),
        'universe_digest': item.get('universe_digest'),
        'moved_companies': [],
        'group_diff_pp': item.get('group_diff_pp'),
        'exclude_codes': list(item.get('exclude_codes') or []),
        'e1': {
            'study_id': item['study_id'],
            'plan_id': item['plan_id'],
            'call_id': item['call_id'],
            'result_id': item['result_id'],
        },
    }
    exec_obj['moved_companies'] = _compute_moved_companies(prev_exec, exec_obj)
    return exec_obj


class StudyStore(Protocol):
    """Storage abstraction enabling both in-memory testing and DuckDB persistence."""

    def get_workspace(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        ...

    def save_draft(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None,
        pending_candidate: dict[str, Any] | None,
        pending_clarification: dict[str, Any] | None,
    ) -> None:
        ...

    def reset_workspace(self, session_id: str, *, dataset_key: str) -> None:
        ...

    def execute_and_commit(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        context: dict[str, Any],
        candidate_digest: str,
        operation_id: str,
        expected_revision: int,
        question: str | None = None,
        mode: str | None = None,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        ...

    def export_study(
        self,
        session_id: str,
        *,
        study_id: str,
        raw_csv_blob: bytes | None = None,
        raw_metadata: dict[str, Any] | None = None,
        research_session: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ...

    def trace_result(self, session_id: str, *, result_id: str) -> dict[str, Any]:
        ...


class InMemoryStudyStore:
    """Fast in-memory StudyStore for deterministic state-transition testing without DuckDB or Streamlit."""

    def __init__(
        self,
        *,
        blobs_by_snapshot: dict[str, bytes] | None = None,
        executor: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._blobs = dict(blobs_by_snapshot or {})
        self._executor = executor
        self._drafts: dict[tuple[str, str], dict[str, Any]] = {}
        self._studies: dict[str, dict[str, Any]] = {}
        self._operations: dict[str, dict[str, Any]] = {}
        self._results: dict[str, dict[str, Any]] = {}
        self._exports: dict[str, dict[str, Any]] = {}

    def register_blob(self, snapshot_id: str, blob: bytes) -> None:
        with self._lock:
            self._blobs[snapshot_id] = blob

    def get_workspace(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            draft = self._drafts.get((session_id, dataset_key))
            if study_id is not None:
                st_rec = self._studies.get(study_id)
                if st_rec is None:
                    raise KeyError(f'研究记录不存在: {study_id}')
                if st_rec['session_id'] != session_id:
                    raise PermissionError(f'跨会话禁止访问研究记录: {study_id}')
                if st_rec['snapshot_id'] != snapshot_id:
                    raise ValueError('研究编号与当前数据样本快照不一致，无法恢复。')
                self._drafts[(session_id, dataset_key)] = {
                    'session_id': session_id,
                    'dataset_key': dataset_key,
                    'snapshot_id': snapshot_id,
                    'active_study_id': study_id,
                    'pending_candidate': deepcopy(st_rec['pending_candidate']),
                    'pending_clarification': deepcopy(st_rec['pending_clarification']),
                }
                return self._build_workspace_view(session_id, dataset_key, snapshot_id, st_rec)

            if draft and draft.get('snapshot_id') == snapshot_id:
                active_sid = draft.get('active_study_id')
                st_rec = self._studies.get(active_sid) if active_sid else None
                return self._build_workspace_view(session_id, dataset_key, snapshot_id, st_rec, draft=draft)

            return {
                'study_id': None,
                'snapshot_id': snapshot_id,
                'dataset_key': dataset_key,
                'revision': 0,
                'last_result_id': None,
                'executions': [],
                'parent_execution': None,
                'pending_candidate': None,
                'pending_clarification': None,
            }

    def _build_workspace_view(
        self,
        session_id: str,
        dataset_key: str,
        snapshot_id: str,
        st_rec: dict[str, Any] | None,
        draft: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if st_rec is None:
            d = draft or self._drafts.get((session_id, dataset_key)) or {}
            return {
                'study_id': None,
                'snapshot_id': snapshot_id,
                'dataset_key': dataset_key,
                'revision': 0,
                'last_result_id': None,
                'executions': [],
                'parent_execution': None,
                'pending_candidate': deepcopy(d.get('pending_candidate')),
                'pending_clarification': deepcopy(d.get('pending_clarification')),
            }
        executions = deepcopy(st_rec['executions'])
        return {
            'study_id': st_rec['study_id'],
            'snapshot_id': snapshot_id,
            'dataset_key': dataset_key,
            'revision': int(st_rec['revision']),
            'last_result_id': st_rec['last_result_id'],
            'executions': executions,
            'parent_execution': executions[-1] if executions else None,
            'pending_candidate': deepcopy(st_rec.get('pending_candidate')),
            'pending_clarification': deepcopy(st_rec.get('pending_clarification')),
        }

    def save_draft(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None,
        pending_candidate: dict[str, Any] | None,
        pending_clarification: dict[str, Any] | None,
    ) -> None:
        with self._lock:
            self._drafts[(session_id, dataset_key)] = {
                'session_id': session_id,
                'dataset_key': dataset_key,
                'snapshot_id': snapshot_id,
                'active_study_id': study_id,
                'pending_candidate': deepcopy(pending_candidate),
                'pending_clarification': deepcopy(pending_clarification),
            }
            if study_id and study_id in self._studies:
                st_rec = self._studies[study_id]
                if st_rec['session_id'] == session_id:
                    st_rec['pending_candidate'] = deepcopy(pending_candidate)
                    st_rec['pending_clarification'] = deepcopy(pending_clarification)

    def reset_workspace(self, session_id: str, *, dataset_key: str) -> None:
        with self._lock:
            self._drafts.pop((session_id, dataset_key), None)

    def execute_and_commit(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        context: dict[str, Any],
        candidate_digest: str,
        operation_id: str,
        expected_revision: int,
        question: str | None = None,
        mode: str | None = None,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            existing_op = self._operations.get(operation_id)
            if existing_op is not None:
                if existing_op['session_id'] != session_id:
                    raise PermissionError(f'跨会话禁止重放操作: {operation_id}')
                if existing_op['candidate_digest'] != candidate_digest:
                    raise StaleCandidateError('操作编号与候选方案摘要不一致，拒绝重复执行')
                st_rec = self._studies[existing_op['study_id']]
                return {
                    'status': 'already_executed',
                    'idempotent_replay': True,
                    'study_id': st_rec['study_id'],
                    'revision': int(st_rec['revision']),
                    'operation_id': operation_id,
                    'execution': deepcopy(existing_op['execution']),
                    'executions': deepcopy(st_rec['executions']),
                    'parent_execution': deepcopy(st_rec['executions'][-1]) if st_rec['executions'] else None,
                }

            ws = self.get_workspace(
                session_id,
                snapshot_id=snapshot_id,
                dataset_key=dataset_key,
                study_id=study_id,
            )
            current_rev = int(ws['revision'])
            pending = ws.get('pending_candidate')
            if not isinstance(pending, dict):
                raise StaleCandidateError('当前没有待确认的候选方案（可能已被取消、执行或过期），请重新解析。')
            if int(expected_revision) != current_rev:
                raise StaleCandidateError(f'研究状态已推进（当前修订 {current_rev} ≠ 提交修订 {expected_revision}），请基于最新结果重新解析。')
            if pending.get('candidate_digest') != candidate_digest:
                raise StaleCandidateError('候选方案已变更或过期，请重新解析后确认。')
            if pending.get('operation_id') != operation_id:
                raise StaleCandidateError('候选操作编号已失效，请重新解析后确认。')
            if question is not None and question.strip() != str(pending.get('question') or '').strip():
                raise StaleCandidateError('研究问题已修改，请重新解析后再确认。')
            if mode is not None and mode != pending.get('mode'):
                raise StaleCandidateError('解析模式已切换，请重新解析后再确认。')

            candidate = deepcopy(pending['candidate'])
            parent_exec = ws.get('parent_execution')
            if (parent_exec or {}).get('e1', {}).get('result_id') != ws.get('last_result_id'):
                raise StaleCandidateError('父结果引用已过期，请刷新后重试。')

            if self._executor is not None:
                execution = self._executor(
                    candidate,
                    confirmed=True,
                    context=context,
                    snapshot_id=snapshot_id,
                    session_id=session_id,
                    parent_execution=parent_exec,
                )
            else:
                blob = self._blobs.get(snapshot_id)
                execution = execute_confirmed_plan(
                    candidate,
                    confirmed=True,
                    context=context,
                    blob=blob,
                    snapshot_id=snapshot_id,
                    session_id=session_id,
                    parent_execution=parent_exec,
                )

            sid = ws['study_id'] or _new_id('ST')
            plan_id = _new_id('PL')
            call_id = _new_id('CL')
            result_id = _new_id('RS')
            reg = {
                'study_id': sid,
                'plan_id': plan_id,
                'call_id': call_id,
                'result_id': result_id,
            }
            execution = deepcopy(execution)
            execution['e1'] = reg
            if not execution.get('moved_companies') and parent_exec is not None:
                execution['moved_companies'] = _compute_moved_companies(parent_exec, execution)

            if sid not in self._studies:
                self._studies[sid] = {
                    'study_id': sid,
                    'session_id': session_id,
                    'snapshot_id': snapshot_id,
                    'dataset_key': dataset_key,
                    'revision': 0,
                    'last_result_id': None,
                    'executions': [],
                    'pending_candidate': None,
                    'pending_clarification': None,
                }
            st_rec = self._studies[sid]
            new_rev = int(st_rec['revision']) + 1
            st_rec['revision'] = new_rev
            st_rec['last_result_id'] = result_id
            st_rec['pending_candidate'] = None
            st_rec['pending_clarification'] = None
            st_rec['executions'].append(deepcopy(execution))

            self._drafts[(session_id, dataset_key)] = {
                'session_id': session_id,
                'dataset_key': dataset_key,
                'snapshot_id': snapshot_id,
                'active_study_id': sid,
                'pending_candidate': None,
                'pending_clarification': None,
            }
            self._operations[operation_id] = {
                'operation_id': operation_id,
                'study_id': sid,
                'session_id': session_id,
                'revision_before': current_rev,
                'revision_after': new_rev,
                'candidate_digest': candidate_digest,
                'result_id': result_id,
                'execution': deepcopy(execution),
            }
            self._results[result_id] = {
                'result_id': result_id,
                'study_id': sid,
                'snapshot_id': snapshot_id,
                'session_id': session_id,
                'params': deepcopy(execution['plan']),
                'summary': {
                    'groups': deepcopy((execution.get('result') or {}).get('groups') or []),
                    'group_diff_pp': execution.get('group_diff_pp'),
                },
                'members': deepcopy((execution.get('result') or {}).get('records') or []),
            }
            return {
                'status': 'executed',
                'idempotent_replay': False,
                'study_id': sid,
                'revision': new_rev,
                'operation_id': operation_id,
                'execution': deepcopy(execution),
                'executions': deepcopy(st_rec['executions']),
                'parent_execution': deepcopy(st_rec['executions'][-1]),
            }

    def export_study(
        self,
        session_id: str,
        *,
        study_id: str,
        raw_csv_blob: bytes | None = None,
        raw_metadata: dict[str, Any] | None = None,
        research_session: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            st_rec = self._studies.get(study_id)
            if st_rec is None:
                raise KeyError(f'研究记录不存在: {study_id}')
            if st_rec['session_id'] != session_id:
                raise PermissionError(f'跨会话禁止导出研究: {study_id}')
            executions = st_rec['executions']
            result_ids = tuple((e.get('e1') or {}).get('result_id') for e in executions)
            cache_key = (int(st_rec['revision']), result_ids)
            cached = self._exports.get(study_id)
            if cached and cached.get('cache_key') == cache_key:
                return deepcopy(cached['bundle'])
            bundle = {
                'study_id': study_id,
                'revision': int(st_rec['revision']),
                'result_ids': result_ids,
                'snapshot_id': st_rec['snapshot_id'],
                'manifest': {
                    'study_id': study_id,
                    'snapshot_id': st_rec['snapshot_id'],
                    'revision': int(st_rec['revision']),
                    'result_ids': list(result_ids),
                    'data_packaging': {'shareable': raw_csv_blob is not None},
                },
                'report_md': f"# 研究导出 {study_id}\n- 修订号: {st_rec['revision']}\n- 执行轮数: {len(executions)}\n",
                'provenance': {'companies': []},
                'zip_bytes': json.dumps(
                    {
                        'study_id': study_id,
                        'snapshot_id': st_rec['snapshot_id'],
                        'revision': int(st_rec['revision']),
                        'result_ids': list(result_ids),
                    },
                    ensure_ascii=False,
                ).encode('utf-8'),
            }
            self._exports[study_id] = {'cache_key': cache_key, 'bundle': deepcopy(bundle)}
            return bundle

    def trace_result(self, session_id: str, *, result_id: str) -> dict[str, Any]:
        with self._lock:
            rec = self._results.get(result_id)
            if rec is None:
                raise KeyError(f'未知结果编号: {result_id}')
            if rec['session_id'] != session_id:
                raise PermissionError(f'跨会话禁止访问结果编号: {result_id}')
            return deepcopy(rec)


class DuckDBStudyStore:
    """Persistent DuckDB-backed StudyStore surviving process restarts and serializing writes."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._export_lock = threading.RLock()
        self._exports: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _loads_opt(text: str | None) -> Any:
        if not text:
            return None
        return json.loads(text)

    @staticmethod
    def _dumps_opt(obj: Any) -> str | None:
        if obj is None:
            return None
        return json.dumps(obj, sort_keys=True, ensure_ascii=False)

    def _load_study_executions_hydrated(self, study_id: str, *, session_id: str) -> list[dict]:
        items = list_study_executions(self.db_path, study_id, session_id=session_id)
        hydrated: list[dict] = []
        for idx, item in enumerate(items):
            prev_exec = hydrated[idx - 1] if idx > 0 else None
            hydrated.append(_hydrate_execution_from_e1_item(item, prev_exec))
        return hydrated

    def get_workspace(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        init_db(self.db_path)
        if study_id is not None:
            with _connect(self.db_path, read_only=True) as con:
                row = con.execute(
                    'SELECT session_id, snapshot_id FROM studies WHERE study_id = ?',
                    [study_id],
                ).fetchone()
                if row is None:
                    raise KeyError(f'研究记录不存在: {study_id}')
                if row[0] != session_id:
                    raise PermissionError(f'跨会话禁止访问研究记录: {study_id}')
                if row[1] != snapshot_id:
                    raise ValueError('URL 中的研究编号与当前数据样本快照不一致，未自动恢复。')
                state_row = con.execute(
                    '''SELECT revision, last_result_id, pending_candidate_json, pending_clarification_json
                       FROM study_state WHERE study_id = ?''',
                    [study_id],
                ).fetchone()

            executions = self._load_study_executions_hydrated(study_id, session_id=session_id)
            revision = int(state_row[0]) if state_row else len(executions)
            last_result_id = (
                state_row[1]
                if state_row and state_row[1] is not None
                else (executions[-1]['e1']['result_id'] if executions else None)
            )
            pending_cand = self._loads_opt(state_row[2]) if state_row else None
            pending_clar = self._loads_opt(state_row[3]) if state_row else None
            # Bind (session_id, dataset_key) -> restored study_id
            self.save_draft(
                session_id,
                snapshot_id=snapshot_id,
                dataset_key=dataset_key,
                study_id=study_id,
                pending_candidate=pending_cand,
                pending_clarification=pending_clar,
            )
            return {
                'study_id': study_id,
                'snapshot_id': snapshot_id,
                'dataset_key': dataset_key,
                'revision': revision,
                'last_result_id': last_result_id,
                'executions': executions,
                'parent_execution': executions[-1] if executions else None,
                'pending_candidate': pending_cand,
                'pending_clarification': pending_clar,
            }

        with _connect(self.db_path, read_only=True) as con:
            draft_row = con.execute(
                '''SELECT snapshot_id, active_study_id, pending_candidate_json, pending_clarification_json
                   FROM study_drafts
                   WHERE session_id = ? AND dataset_key = ?''',
                [session_id, dataset_key],
            ).fetchone()

        if draft_row is None or draft_row[0] != snapshot_id:
            return {
                'study_id': None,
                'snapshot_id': snapshot_id,
                'dataset_key': dataset_key,
                'revision': 0,
                'last_result_id': None,
                'executions': [],
                'parent_execution': None,
                'pending_candidate': None,
                'pending_clarification': None,
            }

        active_study_id = draft_row[1]
        pending_cand = self._loads_opt(draft_row[2])
        pending_clar = self._loads_opt(draft_row[3])
        if not active_study_id:
            return {
                'study_id': None,
                'snapshot_id': snapshot_id,
                'dataset_key': dataset_key,
                'revision': 0,
                'last_result_id': None,
                'executions': [],
                'parent_execution': None,
                'pending_candidate': pending_cand,
                'pending_clarification': pending_clar,
            }

        with _connect(self.db_path, read_only=True) as con:
            state_row = con.execute(
                '''SELECT revision, last_result_id, pending_candidate_json, pending_clarification_json
                   FROM study_state WHERE study_id = ? AND session_id = ?''',
                [active_study_id, session_id],
            ).fetchone()
        executions = self._load_study_executions_hydrated(active_study_id, session_id=session_id)
        revision = int(state_row[0]) if state_row else len(executions)
        last_result_id = (
            state_row[1]
            if state_row and state_row[1] is not None
            else (executions[-1]['e1']['result_id'] if executions else None)
        )
        return {
            'study_id': active_study_id,
            'snapshot_id': snapshot_id,
            'dataset_key': dataset_key,
            'revision': revision,
            'last_result_id': last_result_id,
            'executions': executions,
            'parent_execution': executions[-1] if executions else None,
            'pending_candidate': pending_cand,
            'pending_clarification': pending_clar,
        }

    def save_draft(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None,
        pending_candidate: dict[str, Any] | None,
        pending_clarification: dict[str, Any] | None,
    ) -> None:
        init_db(self.db_path)
        cand_json = self._dumps_opt(pending_candidate)
        clar_json = self._dumps_opt(pending_clarification)
        now = _now_ts()

        def _write() -> None:
            with _connect(self.db_path) as con:
                con.execute(
                    '''INSERT OR REPLACE INTO study_drafts(
                        session_id, dataset_key, snapshot_id, active_study_id,
                        pending_candidate_json, pending_clarification_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    [session_id, dataset_key, snapshot_id, study_id, cand_json, clar_json, now],
                )
                if study_id:
                    con.execute(
                        '''UPDATE study_state
                           SET pending_candidate_json = ?, pending_clarification_json = ?, updated_at = ?
                           WHERE study_id = ? AND session_id = ?''',
                        [cand_json, clar_json, now, study_id, session_id],
                    )

        _run_write_with_lock(self.db_path, _write)

    def reset_workspace(self, session_id: str, *, dataset_key: str) -> None:
        init_db(self.db_path)

        def _clear() -> None:
            with _connect(self.db_path) as con:
                con.execute(
                    'DELETE FROM study_drafts WHERE session_id = ? AND dataset_key = ?',
                    [session_id, dataset_key],
                )

        _run_write_with_lock(self.db_path, _clear)

    def _lookup_operation(self, con, operation_id: str) -> tuple | None:
        return con.execute(
            '''SELECT operation_id, study_id, session_id, revision_before, revision_after,
                      candidate_digest, result_id, execution_json
               FROM study_operations
               WHERE operation_id = ?''',
            [operation_id],
        ).fetchone()

    def execute_and_commit(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        context: dict[str, Any],
        candidate_digest: str,
        operation_id: str,
        expected_revision: int,
        question: str | None = None,
        mode: str | None = None,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        init_db(self.db_path)

        # 1. Fast idempotency check + validation snapshot before running compute
        with _connect(self.db_path, read_only=True) as con:
            _authorize_snapshot(con, snapshot_id, session_id=session_id)
            op_row = self._lookup_operation(con, operation_id)
            if op_row is not None:
                if op_row[2] != session_id:
                    raise PermissionError(f'跨会话禁止重放操作: {operation_id}')
                if op_row[5] != candidate_digest:
                    raise StaleCandidateError('操作编号与候选方案摘要不一致，拒绝重复执行')
                existing_exec = json.loads(op_row[7])
                existing_sid = op_row[1]
                executions = self._load_study_executions_hydrated(existing_sid, session_id=session_id)
                return {
                    'status': 'already_executed',
                    'idempotent_replay': True,
                    'study_id': existing_sid,
                    'revision': int(op_row[4]),
                    'operation_id': operation_id,
                    'execution': existing_exec,
                    'executions': executions,
                    'parent_execution': executions[-1] if executions else existing_exec,
                }

        ws = self.get_workspace(
            session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            study_id=study_id,
        )
        current_rev = int(ws['revision'])
        pending = ws.get('pending_candidate')
        if not isinstance(pending, dict):
            raise StaleCandidateError('当前没有待确认的候选方案（可能已被取消、执行或过期），请重新解析。')
        if int(expected_revision) != current_rev:
            raise StaleCandidateError(f'研究状态已推进（当前修订 {current_rev} ≠ 提交修订 {expected_revision}），请基于最新结果重新解析。')
        if pending.get('candidate_digest') != candidate_digest:
            raise StaleCandidateError('候选方案已变更或过期，请重新解析后确认。')
        if pending.get('operation_id') != operation_id:
            raise StaleCandidateError('候选操作编号已失效，请重新解析后确认。')
        if question is not None and question.strip() != str(pending.get('question') or '').strip():
            raise StaleCandidateError('研究问题已修改，请重新解析后再确认。')
        if mode is not None and mode != pending.get('mode'):
            raise StaleCandidateError('解析模式已切换，请重新解析后再确认。')

        candidate = deepcopy(pending['candidate'])
        parent_exec = ws.get('parent_execution')
        if (parent_exec or {}).get('e1', {}).get('result_id') != ws.get('last_result_id'):
            raise StaleCandidateError('父结果引用已过期，请刷新后重试。')

        # 2. Execute controlled query before touching durable state (exceptions leave prior state intact)
        execution = execute_confirmed_plan(
            candidate,
            confirmed=True,
            context=context,
            db_path=self.db_path,
            snapshot_id=snapshot_id,
            session_id=session_id,
            parent_execution=parent_exec,
        )

        # 3. Serialized write commit under path lock (re-checks idempotency and expected_revision)
        def _commit() -> dict[str, Any]:
            with _connect(self.db_path, read_only=True) as con:
                op_row_inner = self._lookup_operation(con, operation_id)
                if op_row_inner is not None:
                    if op_row_inner[2] != session_id:
                        raise PermissionError(f'跨会话禁止重放操作: {operation_id}')
                    if op_row_inner[5] != candidate_digest:
                        raise StaleCandidateError('操作编号与候选方案摘要不一致，拒绝重复执行')
                    existing_exec = json.loads(op_row_inner[7])
                    existing_sid = op_row_inner[1]
                    executions_inner = self._load_study_executions_hydrated(existing_sid, session_id=session_id)
                    return {
                        'status': 'already_executed',
                        'idempotent_replay': True,
                        'study_id': existing_sid,
                        'revision': int(op_row_inner[4]),
                        'operation_id': operation_id,
                        'execution': existing_exec,
                        'executions': executions_inner,
                        'parent_execution': executions_inner[-1] if executions_inner else existing_exec,
                    }

            ws_inner = self.get_workspace(
                session_id,
                snapshot_id=snapshot_id,
                dataset_key=dataset_key,
                study_id=study_id,
            )
            rev_inner = int(ws_inner['revision'])
            pending_inner = ws_inner.get('pending_candidate')
            if not isinstance(pending_inner, dict):
                raise StaleCandidateError('当前没有待确认的候选方案，请重新解析。')
            if int(expected_revision) != rev_inner:
                raise StaleCandidateError(f'研究状态已被其他操作更新（当前修订 {rev_inner}），请重新解析。')
            if pending_inner.get('candidate_digest') != candidate_digest or pending_inner.get('operation_id') != operation_id:
                raise StaleCandidateError('候选方案已变更或过期，请重新解析后确认。')

            active_sid = ws_inner['study_id']
            if not active_sid:
                active_sid = create_study(
                    self.db_path,
                    session_id=session_id,
                    question=str(pending_inner.get('question') or candidate.get('summary_zh') or '自然语言研究'),
                    snapshot_id=snapshot_id,
                    dict_version=DICT_VERSION,
                    model_version=candidate.get('model_version'),
                    prompt_version=candidate.get('prompt_version'),
                )
            prev_execs = ws_inner['executions']
            parent_reg = prev_execs[-1]['e1'] if prev_execs else None
            real_parent_plan_id = parent_reg['plan_id'] if parent_reg else None

            reg = register_execution(
                self.db_path,
                study_id=active_sid,
                session_id=session_id,
                execution=execution,
                parent_plan_id=real_parent_plan_id,
                round_no=len(prev_execs) + 1,
                tool_name='group_compare',
                is_primary=(real_parent_plan_id is None),
            )
            committed_exec = deepcopy(execution)
            committed_exec['e1'] = reg
            if not committed_exec.get('moved_companies') and prev_execs:
                committed_exec['moved_companies'] = _compute_moved_companies(prev_execs[-1], committed_exec)

            new_rev = rev_inner + 1
            now = _now_ts()
            exec_json = json.dumps(committed_exec, sort_keys=True, ensure_ascii=False)
            with _connect(self.db_path) as con:
                con.execute(
                    '''INSERT INTO study_operations(
                        operation_id, study_id, session_id, revision_before, revision_after,
                        candidate_digest, result_id, execution_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    [
                        operation_id,
                        active_sid,
                        session_id,
                        rev_inner,
                        new_rev,
                        candidate_digest,
                        reg['result_id'],
                        exec_json,
                        now,
                    ],
                )
                con.execute(
                    '''INSERT OR REPLACE INTO study_state(
                        study_id, session_id, snapshot_id, dataset_key, revision,
                        last_result_id, pending_candidate_json, pending_clarification_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    [
                        active_sid,
                        session_id,
                        snapshot_id,
                        dataset_key,
                        new_rev,
                        reg['result_id'],
                        None,
                        None,
                        now,
                    ],
                )
                con.execute(
                    '''INSERT OR REPLACE INTO study_drafts(
                        session_id, dataset_key, snapshot_id, active_study_id,
                        pending_candidate_json, pending_clarification_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)''',
                    [session_id, dataset_key, snapshot_id, active_sid, None, None, now],
                )

            executions_after = self._load_study_executions_hydrated(active_sid, session_id=session_id)
            return {
                'status': 'executed',
                'idempotent_replay': False,
                'study_id': active_sid,
                'revision': new_rev,
                'operation_id': operation_id,
                'execution': committed_exec,
                'executions': executions_after,
                'parent_execution': executions_after[-1] if executions_after else committed_exec,
            }

        return _run_write_with_lock(self.db_path, _commit)

    def export_study(
        self,
        session_id: str,
        *,
        study_id: str,
        raw_csv_blob: bytes | None = None,
        raw_metadata: dict[str, Any] | None = None,
        research_session: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        init_db(self.db_path)
        with _connect(self.db_path, read_only=True) as con:
            row = con.execute(
                'SELECT session_id FROM studies WHERE study_id = ?',
                [study_id],
            ).fetchone()
            if row is None:
                raise KeyError(f'研究记录不存在: {study_id}')
            if row[0] != session_id:
                raise PermissionError(f'跨会话禁止导出研究: {study_id}')
            state_row = con.execute(
                'SELECT revision FROM study_state WHERE study_id = ?',
                [study_id],
            ).fetchone()
        executions = list_study_executions(self.db_path, study_id, session_id=session_id)
        result_ids = tuple(item['result_id'] for item in executions)
        revision = int(state_row[0]) if state_row else len(executions)
        cache_key = (revision, result_ids)

        with self._export_lock:
            cached = self._exports.get(study_id)
            if cached and cached.get('cache_key') == cache_key:
                return deepcopy(cached['bundle'])

        bundle = generate_study_report(
            self.db_path,
            study_id=study_id,
            session_id=session_id,
            raw_csv_blob=raw_csv_blob,
            raw_metadata=raw_metadata,
            research_session=research_session,
        )
        zip_bytes = build_report_bundle_zip(bundle)
        out = {
            'study_id': study_id,
            'revision': revision,
            'result_ids': result_ids,
            'snapshot_id': bundle['manifest']['snapshot_id'],
            'report_md': bundle['report_md'],
            'manifest': bundle['manifest'],
            'provenance': bundle['provenance'],
            'zip_bytes': zip_bytes,
        }
        with self._export_lock:
            self._exports[study_id] = {'cache_key': cache_key, 'bundle': deepcopy(out)}
        return out

    def trace_result(self, session_id: str, *, result_id: str) -> dict[str, Any]:
        return get_result_record(self.db_path, result_id, session_id=session_id)


class StudyService:
    """Framework-agnostic orchestration layer for natural-language research workflows."""

    def __init__(self, store: StudyStore) -> None:
        self.store = store

    def open_workspace(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        if not session_id:
            raise ValueError('必须提供有效的 session_id')
        return self.store.get_workspace(
            session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            study_id=study_id,
        )

    def parse_question(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        context: dict[str, Any],
        question: str,
        mode: str = 'rule',
        backend: Any | None = None,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        ws = self.open_workspace(
            session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            study_id=study_id,
        )
        parent_exec = ws.get('parent_execution')
        parent_plan = parent_exec['plan'] if parent_exec else None
        parent_plan_id = parent_exec['e1']['plan_id'] if (parent_exec and parent_exec.get('e1')) else None
        parent_result_id = ws.get('last_result_id')

        pending_clar = ws.get('pending_clarification')
        expected_clar_sig = (snapshot_id, dataset_key, mode, parent_result_id)
        if not isinstance(pending_clar, dict) or tuple(pending_clar.get('base_sig') or ()) != expected_clar_sig:
            pending_clar = None

        candidate = interpret_question(
            question,
            context,
            parent_plan=parent_plan,
            parent_plan_id=parent_plan_id,
            backend=backend,
            pending_clarification=pending_clar,
        )
        revision = int(ws['revision'])
        digest = compute_candidate_digest(
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            mode=mode,
            question=question,
            parent_result_id=parent_result_id,
            revision=revision,
            plan=candidate.get('plan'),
        )
        operation_id = _new_id('OP')

        next_clarification: dict[str, Any] | None = None
        if candidate.get('status') == 'clarify':
            prior_orig = str((pending_clar or {}).get('original_question') or '').strip()
            next_clarification = {
                **(candidate.get('clarification') or {}),
                'original_question': prior_orig or str(question or '').strip(),
                'base_sig': [snapshot_id, dataset_key, mode, parent_result_id],
            }

        pending_record = {
            'candidate': deepcopy(candidate),
            'candidate_digest': digest,
            'operation_id': operation_id,
            'expected_revision': revision,
            'question': str(question or '').strip(),
            'mode': mode,
            'parent_result_id': parent_result_id,
            'snapshot_id': snapshot_id,
            'dataset_key': dataset_key,
        }
        # Only cache confirmable drafts or pending clarifications cleanly in store
        stored_pending = pending_record if candidate.get('status') in ('executable', 'executable_with_defaults') else None
        self.store.save_draft(
            session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            study_id=ws.get('study_id'),
            pending_candidate=stored_pending,
            pending_clarification=next_clarification,
        )
        return {
            'study_id': ws.get('study_id'),
            'revision': revision,
            'candidate': candidate,
            'candidate_digest': digest,
            'operation_id': operation_id,
            'expected_revision': revision,
            'pending_clarification': next_clarification,
            'parent_result_id': parent_result_id,
        }

    def cancel_candidate(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        ws = self.open_workspace(
            session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            study_id=study_id,
        )
        self.store.save_draft(
            session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            study_id=ws.get('study_id'),
            pending_candidate=None,
            pending_clarification=None,
        )
        return {
            'study_id': ws.get('study_id'),
            'revision': int(ws['revision']),
            'executions': ws['executions'],
        }

    def reset_workspace(self, session_id: str, *, dataset_key: str) -> dict[str, Any]:
        self.store.reset_workspace(session_id, dataset_key=dataset_key)
        return {
            'study_id': None,
            'revision': 0,
            'executions': [],
            'pending_candidate': None,
            'pending_clarification': None,
        }

    def confirm_and_execute(
        self,
        session_id: str,
        *,
        snapshot_id: str,
        dataset_key: str,
        context: dict[str, Any],
        candidate_digest: str,
        operation_id: str,
        expected_revision: int,
        question: str | None = None,
        mode: str | None = None,
        study_id: str | None = None,
    ) -> dict[str, Any]:
        return self.store.execute_and_commit(
            session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_key,
            context=context,
            candidate_digest=candidate_digest,
            operation_id=operation_id,
            expected_revision=expected_revision,
            question=question,
            mode=mode,
            study_id=study_id,
        )

    def export_study(
        self,
        session_id: str,
        *,
        study_id: str,
        raw_csv_blob: bytes | None = None,
        raw_metadata: dict[str, Any] | None = None,
        research_session: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.store.export_study(
            session_id,
            study_id=study_id,
            raw_csv_blob=raw_csv_blob,
            raw_metadata=raw_metadata,
            research_session=research_session,
        )

    def trace_result(self, session_id: str, *, result_id: str) -> dict[str, Any]:
        return self.store.trace_result(session_id, result_id=result_id)
