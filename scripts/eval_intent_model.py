"""Evaluate real ModelIntentBackend (A1b) against benchmark-20 and special-4 without rule fallback."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from finance_lab.intent import ModelIntentBackend, interpret_question, score_intent_case
from finance_lab.llm_client import LLMClient, LLMConfig, LLMServiceError
from finance_lab.samples import load_sample
from finance_lab.storage import get_snapshot_coverage, import_snapshot

P01_PLAN = {
    'task': 'compare',
    'sample': 'demo',
    'year': 2023,
    'industry': '制造业',
    'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'gt', 'threshold_pp': 0},
    'outcome': {'metric': 'roa', 'horizon': 1, 'event': 'decrease'},
    'summary': 'event_rate',
}

_S04_PAIR_QUESTION = '只看制造业里营业收入增速超过10%的公司有哪些？'


def _match_case(case: dict, result: dict) -> tuple[bool, list[str]]:
    """Delegate strictly to the shared field-by-field scorer in finance_lab.intent."""
    ok, reasons, _ = score_intent_case(case, result)
    return ok, reasons


def run_evaluation(
    backend,
    client: LLMClient,
    out_path: Path,
    *,
    model_name: str,
    provider: str,
) -> dict:
    """Run benchmark-20 and special-4 against a model backend and enforce live-call evidence."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / 'eval.duckdb'
        contexts = {}
        for key in ('demo', 'annual'):
            blob, _, meta = load_sample(key)
            snap = import_snapshot(db, blob, meta, sample_key=key)
            contexts[key] = get_snapshot_coverage(db, snap['snapshot_id'])

    bench_20 = json.loads((ROOT / 'tests/fixtures/intent_benchmark_20.json').read_text(encoding='utf-8'))
    special_4 = json.loads((ROOT / 'tests/fixtures/intent_special_4.json').read_text(encoding='utf-8'))

    def _run_suite(items: list[dict], *, check_s04_pair: bool = False) -> dict:
        records = []
        passed_count = 0
        s04_pair_matched = not check_s04_pair

        for case in items:
            ctx = contexts[case['context_key']]
            parent = P01_PLAN if case.get('parent_plan_id') == 'P01' else None
            before_logs = len(client.call_logs)
            res = interpret_question(
                case['question'],
                ctx,
                parent_plan=parent,
                parent_plan_id=case.get('parent_plan_id'),
                backend=backend,
            )
            after_logs = len(client.call_logs)
            live_invoked = any(entry.get('live_call') for entry in client.call_logs[before_logs:after_logs])

            ok, reasons, field_details = score_intent_case(case, res)

            pair_check = None
            if check_s04_pair and case['id'] == 'S04':
                p_before = len(client.call_logs)
                pair_res = interpret_question(_S04_PAIR_QUESTION, ctx, backend=backend)
                p_after = len(client.call_logs)
                pair_live = any(entry.get('live_call') for entry in client.call_logs[p_before:p_after])
                pair_plan_match = (pair_res.get('plan') is not None) and (pair_res.get('plan') == res.get('plan'))
                s04_pair_matched = pair_plan_match and pair_live
                pair_check = {
                    'pair_question': _S04_PAIR_QUESTION,
                    'pair_status': pair_res.get('status'),
                    'pair_plan': pair_res.get('plan'),
                    'pair_live_invoked': pair_live,
                    'matched': s04_pair_matched,
                    'raw_response': pair_res.get('raw_response'),
                }
                if not pair_plan_match:
                    ok = False
                    reasons.append('S04 pair plan mismatch against 10%')
                if not pair_live:
                    ok = False
                    reasons.append('S04 pair missing live call')

            if ok:
                passed_count += 1

            records.append(
                {
                    'id': case['id'],
                    'category': case['category'],
                    'question': case['question'],
                    'snapshot_id': ctx['snapshot_id'],
                    'live_invoked': live_invoked,
                    'passed': ok,
                    'reasons': reasons,
                    'expected_vs_actual': field_details,
                    'status': res['status'],
                    'plan': res.get('plan'),
                    'diff': res.get('diff'),
                    'raw_response': res.get('raw_response'),
                    'pair_check': pair_check,
                }
            )

        out = {'passed': passed_count, 'total': len(items), 'records': records}
        if check_s04_pair:
            out['s04_pair_matched'] = s04_pair_matched
        return out

    res_20 = _run_suite(bench_20)
    res_4 = _run_suite(special_4, check_s04_pair=True)

    oob_records = [r for r in res_20['records'] if r['category'] == 'out_of_bounds']
    model_16_records = [r for r in res_20['records'] if r['category'] != 'out_of_bounds']

    program_oob_4 = {
        'passed': sum(1 for r in oob_records if r['passed']),
        'total': len(oob_records),
    }
    model_16 = {
        'passed': sum(1 for r in model_16_records if r['passed']),
        'total': len(model_16_records),
        'live_invoked_count': sum(1 for r in model_16_records if r['live_invoked']),
        'all_live_invoked': all(r['live_invoked'] for r in model_16_records),
    }
    special_4_summary = {
        **res_4,
        'live_invoked_count': sum(1 for r in res_4['records'] if r['live_invoked']),
        'all_live_invoked': all(r['live_invoked'] for r in res_4['records']) and res_4['s04_pair_matched'],
    }

    has_all_live_calls = model_16['all_live_invoked'] and all(r['live_invoked'] for r in res_4['records'])
    completion_status = 'complete' if has_all_live_calls else 'incomplete'
    overall_pass = (
        completion_status == 'complete'
        and res_20['passed'] >= 18
        and program_oob_4['passed'] == 4
        and res_4['passed'] == 4
        and res_4['s04_pair_matched']
    )

    report = {
        'model': model_name,
        'provider': provider,
        'prompt_version': getattr(backend, 'prompt_version', None),
        'completion_status': completion_status,
        'live_calls_recorded': sum(1 for entry in client.call_logs if entry.get('live_call')),
        'benchmark_20': res_20,
        'program_oob_4': program_oob_4,
        'model_16': model_16,
        'special_4': special_4_summary,
        'oob_all_intercepted': program_oob_4['passed'] == 4,
        'overall_passed': overall_pass,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return report


def evaluate(out_path: Path) -> int:
    try:
        config = LLMConfig.from_env()
    except LLMServiceError as exc:
        print(f'无法运行 A1b 真实模型评测：{exc}', file=sys.stderr)
        return 2

    client = LLMClient(config)
    backend = ModelIntentBackend(client)
    report = run_evaluation(
        backend,
        client,
        out_path,
        model_name=config.model,
        provider=config.provider,
    )
    print(
        f"A1b 模型评测[{report['completion_status']}]: "
        f"benchmark_20={report['benchmark_20']['passed']}/20, "
        f"program_oob_4={report['program_oob_4']['passed']}/4, "
        f"model_16={report['model_16']['passed']}/16, "
        f"special_4={report['special_4']['passed']}/4, "
        f"overall={report['overall_passed']}"
    )
    return 0 if report['overall_passed'] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description='A1b 真实模型专项与 20 题评测脚本')
    ts = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    parser.add_argument('--out', type=Path, default=ROOT / 'reports' / f'a1b_model_eval_{ts}.json')
    args = parser.parse_args()
    return evaluate(args.out)


if __name__ == '__main__':
    raise SystemExit(main())
