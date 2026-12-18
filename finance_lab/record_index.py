"""以 question_log 为索引，旧研究与快答原表继续持有完整结果。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from datetime import datetime

from . import question_log as log
from .storage import _connect


def records(path, session, *, sample=None, status=None, limit=200, key=None):
    """只解析当前会话的标识。记录编号可以是问题、研究、运行或某一次结果。"""
    items = log.list_questions(path, session, sample=sample, status=status, limit=limit, key=key)
    for item in items:
        item['record_id'] = item['question_id']
        item['kind'] = 'research' if item['run_id'] else 'quick' if item['result_id'] else 'question'
    return items


def _digest(con):
    out = {}
    tables = {row[0] for row in con.execute('SHOW TABLES').fetchall()}
    for table, cols in [('study_operations', 'operation_id, result_id, execution_json'),
                        ('research_runs', 'run_id, record_json'), ('quick_ops', 'result_id, payload')]:
        if table not in tables:
            continue
        h = hashlib.sha256()
        cur = con.execute(f'SELECT {cols} FROM {table} ORDER BY 1')
        n = 0
        while rows := cur.fetchmany(50):
            for row in rows:
                h.update(json.dumps(row).encode())
                n += 1
        out[table] = {'count': n, 'sha256': h.hexdigest()}
    return out


def migrate(path):
    """停服后运行。先保存独立副本，再在同一事务中补齐关联、核对摘要。"""
    path = Path(path).resolve(strict=True)
    backup = path.with_name(f'{path.stem}.before_g36_{datetime.now():%Y%m%d_%H%M%S_%f}.duckdb')
    with _connect(path) as con:
        con.execute('CHECKPOINT')
        before = _digest(con)
        with path.open('rb') as src, backup.open('xb') as dst:
            os.fchmod(dst.fileno(), 0o600)
            shutil.copyfileobj(src, dst)
            dst.flush()
            os.fsync(dst.fileno())
        with _connect(backup, read_only=True) as check:
            if _digest(check) != before:
                raise ValueError('备份核对失败')
        con.execute('BEGIN')
        try:
            con.execute(log._DDL)
            con.execute(log.HIDDEN)
            def count():
                return con.execute('SELECT count(*) FROM question_log').fetchone()[0]

            initial = count()
            if 'study_operations' in before:
                con.execute("""UPDATE question_log AS q SET study_id=o.study_id, result_id=o.result_id,
                    status='done', detail=NULL FROM study_operations o
                    WHERE q.session_id=o.session_id AND q.operation_id=o.operation_id
                    AND q.result_id IS NULL AND q.mode='quick'""")
                con.execute("""INSERT INTO question_log
                    SELECT 'Q_' || sha256(o.operation_id), o.session_id, o.created_at, o.created_at,
                    'quick', NULL, sn.sample_key, CASE WHEN o.revision_before=0 THEN s.question
                    ELSE coalesce(json_extract_string(o.execution_json, '$.summary_zh'), '历史追问 · ' || s.question) END,
                    'done', NULL, s.study_id, o.result_id, NULL, o.operation_id
                    FROM study_operations o JOIN studies s ON s.study_id=o.study_id AND s.session_id=o.session_id
                    JOIN snapshots sn ON s.snapshot_id=sn.snapshot_id
                    WHERE NOT EXISTS (SELECT 1 FROM question_log q WHERE q.session_id=o.session_id AND
                    (q.operation_id=o.operation_id OR (q.result_id=o.result_id AND q.run_id IS NULL)))
                    AND NOT EXISTS (SELECT 1 FROM hidden_questions h WHERE h.session_id=o.session_id AND h.target=o.result_id)""")
            if 'research_runs' in before:
                rows = con.execute("""SELECT session_id,run_id,sample,question,status,created_at,updated_at
                    FROM research_runs r WHERE NOT EXISTS (SELECT 1 FROM question_log q
                    WHERE r.session_id=q.session_id AND r.run_id=q.run_id)
                    AND NOT EXISTS (SELECT 1 FROM hidden_questions h WHERE h.session_id=r.session_id AND h.target=r.run_id)""").fetchall()
                for session, rid, sample, question, status, created, updated in rows:
                    con.execute("""INSERT INTO question_log VALUES ('Q_' || sha256(?), ?, ?, ?, 'research', NULL,
                        ?, ?, ?, NULL, NULL, NULL, ?, NULL)""",
                        [rid, session, created, updated, sample, question, log.research_status({'status': status})[0], rid])
            after = _digest(con)
            if after != before:
                raise ValueError('原始研究摘要变化，已撤销迁移')
            final = count()
            con.execute('COMMIT')
        except Exception:
            con.execute('ROLLBACK')
            raise
    return {'backup': str(backup), 'before': initial, 'after': final, 'unchanged': after}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='停服后备份并迁移研究索引')
    parser.add_argument('database')
    print(json.dumps(migrate(parser.parse_args().database), ensure_ascii=False, indent=2))
