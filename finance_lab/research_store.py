"""研究记录的持久化、导出包与离线核验（G1-D）。

研究记录按会话隔离保存在 DuckDB 的 research_runs 表；导出包包含研究记录、
所用样本（panel.csv/panel.json）与清单（逐文件 SHA-256）。核验时用样本重新执行
操作程序，逐个比对结果摘要、输出和信号，并重新生成局限说明比对。
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from typing import Any

from .ops import replay_program
from .research import RESEARCH_VERSION, build_limitations, record_digest
from .storage import _connect

_DDL = """
CREATE TABLE IF NOT EXISTS research_runs (
    run_id VARCHAR PRIMARY KEY,
    session_id VARCHAR NOT NULL,
    sample VARCHAR NOT NULL,
    question VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    revision INT NOT NULL,
    record_json VARCHAR NOT NULL,
    created_at VARCHAR NOT NULL,
    updated_at VARCHAR NOT NULL
)
"""


class ResearchConflict(ValueError):
    pass


class ResearchStore:
    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        with _connect(self.db_path) as con:
            con.execute(_DDL)

    def save(self, session_id: str, record: dict, *, expected_revision: int | None = None) -> dict:
        with _connect(self.db_path) as con:
            row = con.execute('SELECT session_id, revision FROM research_runs WHERE run_id = ?', [record['run_id']]).fetchone()
            if row is not None:
                if row[0] != session_id:
                    raise PermissionError('无权修改该研究记录')
                if expected_revision is not None and int(row[1]) != expected_revision:
                    raise ResearchConflict('研究记录已被更新，请刷新后再操作')
            record['revision'] = (int(row[1]) + 1) if row is not None else 0
            payload = json.dumps(record, ensure_ascii=False)
            if row is None:
                con.execute('INSERT INTO research_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                            [record['run_id'], session_id, record['sample'], record['question'], record['status'],
                             record['revision'], payload, record['created_at'], record['updated_at']])
            else:
                con.execute('UPDATE research_runs SET status = ?, revision = ?, record_json = ?, updated_at = ? WHERE run_id = ?',
                            [record['status'], record['revision'], payload, record['updated_at'], record['run_id']])
        return record

    def load(self, session_id: str, run_id: str) -> dict:
        with _connect(self.db_path, read_only=True) as con:
            row = con.execute('SELECT session_id, record_json FROM research_runs WHERE run_id = ?', [run_id]).fetchone()
        if row is None:
            raise KeyError(f'研究记录不存在：{run_id}')
        if row[0] != session_id:
            raise PermissionError('无权访问该研究记录')
        return json.loads(row[1])

    def list(self, session_id: str, sample: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        sql = 'SELECT run_id, sample, question, status, updated_at FROM research_runs WHERE session_id = ?'
        args: list[Any] = [session_id]
        if sample:
            sql += ' AND sample = ?'
            args.append(sample)
        sql += ' ORDER BY updated_at DESC LIMIT ?'
        args.append(limit)
        with _connect(self.db_path, read_only=True) as con:
            rows = con.execute(sql, args).fetchall()
        return [{'run_id': r[0], 'sample': r[1], 'question': r[2], 'status': r[3], 'updated_at': r[4]} for r in rows]


# ---------------------------------------------------------------- 导出与核验

def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _public_record(record: dict) -> dict:
    """导出时去掉模型原始输出以外的会话信息（研究记录本身不含会话 ID）。"""
    return json.loads(json.dumps(record, ensure_ascii=False))


def build_research_bundle(record: dict, blob: bytes, metadata: dict | None) -> bytes:
    if record.get('dataset') != _sha(blob):
        raise ValueError('样本文件与研究记录的数据集摘要不一致，无法导出')
    files: dict[str, bytes] = {
        'research.json': json.dumps(_public_record(record), ensure_ascii=False, indent=1, sort_keys=True).encode('utf-8'),
        'data/panel.csv': blob,
        'data/panel.json': json.dumps(metadata or {}, ensure_ascii=False, indent=1, sort_keys=True).encode('utf-8'),
    }
    manifest = {
        'mode': 'g1_research',
        'research_version': record.get('version') or RESEARCH_VERSION,
        'ops_version': record.get('ops_version'),
        'run_id': record['run_id'],
        'sample': record['sample'],
        'dataset_sha256': record['dataset'],
        'record_digest': record_digest(record),
        'files_sha256': {k: _sha(v) for k, v in sorted(files.items())},
    }
    files['manifest.json'] = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True).encode('utf-8')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for name in sorted(files):
            zi = zipfile.ZipInfo(filename=name, date_time=(2026, 12, 15, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi, files[name])
    return buf.getvalue()


def verify_research_bundle(path_or_bytes: Path | str | bytes) -> dict[str, Any]:
    data = path_or_bytes if isinstance(path_or_bytes, bytes) else Path(path_or_bytes).read_bytes()
    mismatches: list[dict[str, Any]] = []
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        need = {'manifest.json', 'research.json', 'data/panel.csv', 'data/panel.json'}
        if not need <= names:
            return {'ok': False, 'mode': 'g1_research', 'mismatches': [{'field': 'files', 'message': f'缺少文件：{sorted(need - names)}'}]}
        files = {n: zf.read(n) for n in names}
    manifest = json.loads(files['manifest.json'])
    for name, sha in (manifest.get('files_sha256') or {}).items():
        if name not in files or _sha(files[name]) != sha:
            mismatches.append({'file': name, 'field': 'sha256', 'message': f'{name} 内容与清单记录的哈希不一致'})
    record = json.loads(files['research.json'])
    if record_digest(record) != manifest.get('record_digest'):
        mismatches.append({'file': 'research.json', 'field': 'record_digest', 'message': '研究记录摘要与清单不一致'})
    blob = files['data/panel.csv']
    if _sha(blob) != record.get('dataset'):
        mismatches.append({'file': 'data/panel.csv', 'field': 'dataset', 'message': '样本与研究记录的数据集摘要不一致'})
    results_checked = 0
    if record.get('results'):
        recorded = {**record.get('program_run', {}), 'results': record['results']}
        rep = replay_program(recorded, blob)
        results_checked = rep.get('results_checked', 0)
        for m in rep['mismatches']:
            mismatches.append({'file': 'research.json', **m})
        # 程序结果中的摘要文字也须与重算一致
        if rep['ok']:
            from .research import summarize_result

            for r in record['results']:
                if r.get('summary') != summarize_result(r, record.get('currency') or 'CNY'):
                    mismatches.append({'file': 'research.json', 'result_id': r['result_id'], 'field': 'summary',
                                       'message': '结果摘要文字与重算不一致'})
        if record.get('status') in ('done', 'budget_exhausted') and build_limitations(record) != record.get('limitations'):
            mismatches.append({'file': 'research.json', 'field': 'limitations', 'message': '局限说明与按信号重新生成的不一致'})
        if record.get('conclusion'):
            from .conclusion import reverify_conclusion
            from .ops import Panel
            from .research import company_names

            for e in reverify_conclusion(record['conclusion'], record, company_names(Panel.from_blob(blob))):
                mismatches.append({'file': 'research.json', 'field': 'conclusion', 'claim_id': e['id'],
                                   'message': '结论声明未通过重新核对：' + '；'.join(e['errors'])})
    return {'ok': not mismatches, 'mode': 'g1_research', 'run_id': record.get('run_id'),
            'results_checked': results_checked, 'mismatches': mismatches}
