"""G6：研究目录的薄索引。原始快答、研究和快照仍是唯一内容来源。"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .storage import _connect

PROJECT_DDL = """
CREATE TABLE IF NOT EXISTS research_projects (
    project_id VARCHAR PRIMARY KEY,
    session_id VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    title_source VARCHAR NOT NULL,
    head_entry_id VARCHAR,
    sample VARCHAR,
    subtitle VARCHAR,
    status VARCHAR NOT NULL,
    archived_at VARCHAR,
    created_at VARCHAR NOT NULL,
    activity_at VARCHAR NOT NULL,
    revision INTEGER NOT NULL
)
"""
ENTRY_DDL = """
CREATE TABLE IF NOT EXISTS research_entries (
    entry_id VARCHAR PRIMARY KEY,
    project_id VARCHAR NOT NULL,
    parent_entry_id VARCHAR,
    source_entry_id VARCHAR,
    kind VARCHAR NOT NULL,
    question_id VARCHAR,
    study_id VARCHAR,
    result_id VARCHAR,
    run_id VARCHAR,
    request_id VARCHAR,
    question VARCHAR,
    summary VARCHAR,
    status VARCHAR NOT NULL,
    created_at VARCHAR NOT NULL,
    UNIQUE(project_id, request_id)
)
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:16]


class ResearchDirectory:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        with _connect(self.db_path) as con:
            con.execute(PROJECT_DDL)
            con.execute(ENTRY_DDL)

    def _project(self, con, session_id: str, project_id: str) -> dict:
        row = con.execute('SELECT * FROM research_projects WHERE project_id = ?', [project_id]).fetchone()
        if not row:
            raise KeyError('研究不存在')
        if row[1] != session_id:
            raise PermissionError('无权访问该研究')
        return self._project_dict(row)

    @staticmethod
    def _project_dict(row) -> dict:
        keys = ('project_id', 'session_id', 'title', 'title_source', 'head_entry_id', 'sample', 'subtitle', 'status',
                'archived_at', 'created_at', 'activity_at', 'revision')
        out = dict(zip(keys, row))
        out.pop('session_id')
        out['archived'] = out.pop('archived_at') is not None
        return out

    def create_project(self, session_id: str, *, title: str, sample: str | None, subtitle: str = '',
                       status: str = 'submitted') -> dict:
        now = _now()
        project_id = _id('RP_')
        with _connect(self.db_path) as con:
            con.execute('INSERT INTO research_projects VALUES (?, ?, ?, ?, NULL, ?, ?, ?, NULL, ?, ?, 0)',
                        [project_id, session_id, title[:120] or '新研究', 'auto', sample, subtitle, status, now, now])
        return self._project_read(session_id, project_id)

    def add_entry(self, session_id: str, project_id: str, *, kind: str, question: str = '', summary: str = '',
                  status: str = 'done', question_id: str | None = None, study_id: str | None = None,
                  result_id: str | None = None, run_id: str | None = None, request_id: str | None = None,
                  parent_entry_id: str | None = None, source_entry_id: str | None = None,
                  created_at: str | None = None, activity_at: str | None = None) -> dict:
        if request_id:
            with _connect(self.db_path, read_only=True) as check:
                existing = check.execute('SELECT entry_id FROM research_entries WHERE project_id = ? AND request_id = ?',
                                         [project_id, request_id]).fetchone()
            if existing:
                return self.get(session_id, project_id)
        with _connect(self.db_path) as con:
            con.execute('BEGIN')
            try:
                project = self._project(con, session_id, project_id)
                if parent_entry_id:
                    parent = con.execute('SELECT parent_entry_id, project_id FROM research_entries WHERE entry_id = ?',
                                         [parent_entry_id]).fetchone()
                    if not parent or parent[1] != project_id:
                        raise ValueError('父成果必须属于同一研究')
                    seen = {parent_entry_id}
                    while parent and parent[0]:
                        next_id = parent[0]
                        if next_id in seen:
                            raise ValueError('研究历程不能形成环')
                        seen.add(next_id)
                        parent = con.execute('SELECT parent_entry_id, project_id FROM research_entries WHERE entry_id = ?',
                                             [next_id]).fetchone()
                entry_id = _id('RE_')
                created = created_at or _now()
                con.execute('INSERT INTO research_entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                            [entry_id, project_id, parent_entry_id, source_entry_id, kind, question_id, study_id, result_id,
                             run_id, request_id, question[:2000], summary[:2000], status, created])
                is_result = status == 'done' and bool(result_id or run_id)
                head = entry_id if is_result else project['head_entry_id']
                activity = activity_at or (created if is_result or status in ('awaiting_confirmation', 'needs_clarification')
                                           else project['activity_at'])
                con.execute('UPDATE research_projects SET head_entry_id = ?, status = ?, activity_at = ? WHERE project_id = ?',
                            [head, status, activity, project_id])
                con.execute('COMMIT')
            except Exception:
                con.execute('ROLLBACK')
                raise
        return self.get(session_id, project_id)

    def record(self, session_id: str, *, kind: str, question: str, title: str, sample: str, status: str,
               project_id: str | None = None, subtitle: str = '', **refs) -> dict:
        """写入一个提问或成果；已有明确研究归属时复用，否则建立独立研究。"""
        if not project_id:
            found = self.find_by_reference(session_id, study_id=refs.get('study_id'), run_id=refs.get('run_id'))
            project_id = found['project_id'] if found else None
        if not project_id:
            project_id = self.create_project(session_id, title=title or question[:40], sample=sample,
                                             subtitle=subtitle, status=status)['project_id']
        elif title:
            with _connect(self.db_path) as con:
                con.execute("""UPDATE research_projects SET title = ?, sample = ?, subtitle = ? WHERE project_id = ?
                               AND title_source = 'auto' AND head_entry_id IS NULL""",
                            [title[:120], sample, subtitle, project_id])
        parent = refs.pop('parent_entry_id', None)
        if not parent:
            project = self._project_read(session_id, project_id)
            parent = project.get('head_entry_id')
        return self.add_entry(session_id, project_id, kind=kind, question=question, status=status,
                              parent_entry_id=parent, **refs)

    def _project_read(self, session_id: str, project_id: str) -> dict:
        with _connect(self.db_path, read_only=True) as con:
            return self._project(con, session_id, project_id)

    def find_by_reference(self, session_id: str, *, study_id: str | None = None, run_id: str | None = None,
                          result_id: str | None = None, question_id: str | None = None) -> dict | None:
        refs = [('study_id', study_id), ('run_id', run_id), ('result_id', result_id), ('question_id', question_id)]
        with _connect(self.db_path, read_only=True) as con:
            for field, value in refs:
                if not value:
                    continue
                row = con.execute(f'''SELECT p.* FROM research_projects p JOIN research_entries e ON p.project_id=e.project_id
                                      WHERE p.session_id=? AND e.{field}=? ORDER BY p.activity_at DESC LIMIT 1''',
                                  [session_id, value]).fetchone()
                if row:
                    return self._project_dict(row)
        return None

    def find_entry(self, session_id: str, *, run_id: str | None = None, result_id: str | None = None,
                   study_id: str | None = None, question_id: str | None = None) -> dict | None:
        refs = [('run_id', run_id), ('result_id', result_id), ('study_id', study_id), ('question_id', question_id)]
        with _connect(self.db_path, read_only=True) as con:
            for field, value in refs:
                if not value:
                    continue
                row = con.execute(f'''SELECT e.* FROM research_entries e JOIN research_projects p ON p.project_id=e.project_id
                                      WHERE p.session_id=? AND e.{field}=? ORDER BY e.created_at DESC LIMIT 1''',
                                  [session_id, value]).fetchone()
                if row:
                    return self._entry_dict(row)
        return None

    @staticmethod
    def _entry_dict(row) -> dict:
        keys = ('entry_id', 'project_id', 'parent_entry_id', 'source_entry_id', 'kind', 'question_id', 'study_id',
                'result_id', 'run_id', 'request_id', 'question', 'summary', 'status', 'created_at')
        return dict(zip(keys, row))

    def list(self, session_id: str, *, query: str = '', archived: bool = False, limit: int = 30,
             offset: int = 0) -> dict[str, Any]:
        limit = max(1, min(int(limit), 100))
        offset = max(0, int(offset))
        where = ['session_id = ?', 'archived_at IS ' + ('NOT ' if archived else '') + 'NULL']
        values: list[Any] = [session_id]
        if query.strip():
            where.append('''(title ILIKE ? OR subtitle ILIKE ? OR EXISTS
                (SELECT 1 FROM research_entries e WHERE e.project_id=research_projects.project_id
                 AND (e.question ILIKE ? OR e.result_id ILIKE ? OR e.run_id ILIKE ?)))''')
            term = '%' + query.strip() + '%'
            values += [term] * 5
        with _connect(self.db_path, read_only=True) as con:
            total = con.execute(f'SELECT count(*) FROM research_projects WHERE {" AND ".join(where)}', values).fetchone()[0]
            rows = con.execute(f'''SELECT * FROM research_projects WHERE {" AND ".join(where)}
                                   ORDER BY activity_at DESC, project_id DESC LIMIT ? OFFSET ?''',
                               [*values, limit, offset]).fetchall()
            items = []
            for row in rows:
                item = self._project_dict(row)
                if item['head_entry_id']:
                    head = con.execute('SELECT kind, result_id, run_id, study_id FROM research_entries WHERE entry_id = ?',
                                       [item['head_entry_id']]).fetchone()
                    item['head'] = dict(zip(('kind', 'result_id', 'run_id', 'study_id'), head)) if head else None
                else:
                    item['head'] = None
                items.append(item)
        return {'items': items, 'total': total, 'limit': limit, 'offset': offset}

    def get(self, session_id: str, project_id: str, *, entry_id: str | None = None,
            history_limit: int = 50, history_offset: int = 0) -> dict:
        with _connect(self.db_path, read_only=True) as con:
            project = self._project(con, session_id, project_id)
            total = con.execute('SELECT count(*) FROM research_entries WHERE project_id = ?', [project_id]).fetchone()[0]
            rows = con.execute('''SELECT * FROM research_entries WHERE project_id=? ORDER BY created_at DESC, entry_id DESC
                                  LIMIT ? OFFSET ?''', [project_id, history_limit, history_offset]).fetchall()
            if entry_id and not con.execute('SELECT 1 FROM research_entries WHERE project_id=? AND entry_id=?',
                                            [project_id, entry_id]).fetchone():
                raise KeyError('成果不属于该研究')
        return {'project': project, 'entries': [self._entry_dict(r) for r in rows],
                'history_total': total, 'history_limit': history_limit, 'history_offset': history_offset,
                'selected_entry_id': entry_id or project['head_entry_id']}

    def rename(self, session_id: str, project_id: str, title: str, *, expected_revision: int) -> dict:
        if not title.strip():
            raise ValueError('研究名称不能为空')
        with _connect(self.db_path) as con:
            project = self._project(con, session_id, project_id)
            if project['revision'] != expected_revision:
                raise ValueError('研究目录已更新，请刷新后重试')
            con.execute("UPDATE research_projects SET title=?, title_source='user', revision=revision+1 WHERE project_id=?",
                        [title.strip()[:120], project_id])
        return self.get(session_id, project_id)

    def archive(self, session_id: str, project_id: str, archived: bool, *, expected_revision: int) -> dict:
        with _connect(self.db_path) as con:
            project = self._project(con, session_id, project_id)
            if project['revision'] != expected_revision:
                raise ValueError('研究目录已更新，请刷新后重试')
            con.execute('UPDATE research_projects SET archived_at=?, revision=revision+1 WHERE project_id=?',
                        [_now() if archived else None, project_id])
        return self.get(session_id, project_id)

    def update_run_status(self, session_id: str, run_id: str, status: str) -> dict | None:
        entry = self.find_entry(session_id, run_id=run_id)
        if not entry:
            return None
        with _connect(self.db_path) as con:
            con.execute('BEGIN')
            con.execute('UPDATE research_entries SET status=? WHERE entry_id=?', [status, entry['entry_id']])
            project = self._project(con, session_id, entry['project_id'])
            is_current = not project['head_entry_id'] or project['head_entry_id'] == entry['entry_id']
            head = entry['entry_id'] if status == 'done' and not project['head_entry_id'] else project['head_entry_id']
            con.execute('UPDATE research_projects SET status=?, head_entry_id=?, activity_at=? WHERE project_id=?',
                        [status if is_current else project['status'], head,
                         _now() if is_current and status == 'done' else project['activity_at'], project['project_id']])
            con.execute('COMMIT')
        return self.get(session_id, entry['project_id'])

    def save_as(self, session_id: str, entry_id: str) -> dict:
        with _connect(self.db_path, read_only=True) as con:
            row = con.execute('''SELECT e.* FROM research_entries e JOIN research_projects p ON p.project_id=e.project_id
                                 WHERE e.entry_id=? AND p.session_id=?''', [entry_id, session_id]).fetchone()
            if not row:
                raise KeyError('成果不存在')
            entry = self._entry_dict(row)
            project = self._project(con, session_id, entry['project_id'])
        created = self.create_project(session_id, title=project['title'] + ' · 副本', sample=project['sample'],
                                      subtitle=project['subtitle'] or '', status=entry['status'])
        return self.add_entry(session_id, created['project_id'], kind=entry['kind'], question=entry['question'] or '',
                              summary=entry['summary'] or '', status=entry['status'], question_id=entry.get('question_id'),
                              study_id=entry.get('study_id'), result_id=entry.get('result_id'), run_id=entry.get('run_id'),
                              request_id='save-as:' + entry_id, source_entry_id=entry_id)


def research_index_metadata(record: dict) -> dict[str, str]:
    """从已确认方案生成目录标题与期间副标题，不调用模型，也不读取其他快照。"""
    steps = record.get('steps') or []
    results = record.get('results') or []
    args = (steps[0].get('args') or {}) if steps else {}
    name = ''
    if results:
        out = results[0].get('output') or {}
        name = out.get('name') or ''
        if not name and out.get('companies'):
            name = '与'.join(x.get('name') or x.get('code') or '' for x in out['companies'][:2])
        if not name and out.get('members'):
            name = out['members'][0].get('name') or out['members'][0].get('code') or ''
    name = name or args.get('company') or args.get('target') or ''
    metric_ids = []
    for step in steps:
        a = step.get('args') or {}
        for mid in ([a.get('metric')] if a.get('metric') else []) + list(a.get('metrics') or []):
            if mid and mid not in metric_ids:
                metric_ids.append(mid)
    from .dictionary import get_metric
    labels = []
    for mid in metric_ids[:2]:
        try:
            labels.append(get_metric(mid)['zh_name'])
        except KeyError:
            labels.append(str(mid))
    theme = '与'.join(labels) or (record.get('understanding') or {}).get('topic') or '财务研究'
    if any(s.get('op') == 'cross_section' for s in steps):
        theme += '与同行'
    title = f'{name} · {theme}' if name else (record.get('question') or '')[:40]
    years = sorted({p.get('year') or p.get('fiscal_year') for r in results for m in (r.get('output') or {}).get('metrics') or []
                    for p in m.get('points') or [] if p.get('year') or p.get('fiscal_year')})
    subtitle = ''
    if years:
        subtitle = str(years[0]) if len(years) == 1 else f'{years[0]}–{years[-1]} 年'
    return {'title': title or '新研究', 'subtitle': subtitle}
