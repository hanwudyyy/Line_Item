"""G5-2R16：只读清点本机两类 v6 历史记录的复算状态。"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from finance_lab.ops import replay_program
from finance_lab.ops.engine import V6_LATE, _v6_replay_contract
from finance_lab.research_store import load_snapshot
from finance_lab.storage import DEFAULT_DB, _connect

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports' / 'g5' / 'history_audit_r16.json'


def replay_one(source: str, rid: str, record: dict, snapshot_id: str | None) -> dict:
    if not record.get('program') and (record.get('program_run') or {}).get('program'):
        record = {**record, **record['program_run']}
    contract = _v6_replay_contract(record)
    item = {'source': source, 'id': rid, 'contract': 'late' if contract == V6_LATE else 'early',
            'program_digest': record.get('program_digest')}
    if not record.get('program'):
        item.update(status='missing_inputs', reason='缺操作程序')
        return item
    if not snapshot_id:
        item.update(status='missing_inputs', reason='记录没有快照 ID')
        return item
    try:
        blob, meta = load_snapshot(snapshot_id)
        verdict = replay_program(record, blob, meta)
        item.update(status='ok' if verdict['ok'] else 'failed', results_checked=verdict.get('results_checked'),
                    mismatches=[m.get('field') or m.get('message') for m in verdict.get('mismatches') or []])
    except KeyError as exc:
        item.update(status='missing_inputs', reason=f'缺本地快照：{exc}')
    except Exception as exc:
        item.update(status='failed', reason=f'{type(exc).__name__}: {exc}')
    return item


def main() -> None:
    items = []
    with _connect(DEFAULT_DB, read_only=True) as con:
        research = con.execute("SELECT run_id, record_json FROM research_runs WHERE json_extract_string(record_json, '$.ops_version') = 'g3-ops-v6'").fetchall()
        quick = con.execute('SELECT study_id, result_id, payload FROM quick_ops').fetchall()
    for rid, raw in research:
        record = json.loads(raw)
        items.append(replay_one('research', rid, record, (record.get('snapshot') or {}).get('id')))
    for study_id, result_id, raw in quick:
        payload = json.loads(raw)
        record = (payload.get('entry') or {}).get('record')
        if not isinstance(record, dict) or record.get('ops_version') != 'g3-ops-v6':
            continue
        snapshot_id = None
        if payload.get('dataset') and payload.get('meta'):
            snapshot_id = f"{payload['dataset']}-{payload['meta'][:16]}"
        items.append(replay_one('quick', f'{study_id}/{result_id}', record, snapshot_id))
    summary = {'total_v6': len(items), 'early_v6': sum(i['contract'] == 'early' for i in items),
               'late_v6': sum(i['contract'] == 'late' for i in items)}
    summary.update(dict(Counter(i['status'] for i in items)))
    summary['unique_programs'] = len({i['program_digest'] for i in items})
    out = {'database': str(DEFAULT_DB), 'summary': summary, 'items': items}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f'written {OUT}')
    for item in items:
        if item['status'] != 'ok':
            print(item)


if __name__ == '__main__':
    main()
