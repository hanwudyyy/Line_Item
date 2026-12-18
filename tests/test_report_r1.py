import json
import subprocess
import sys
import zipfile
from copy import deepcopy
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from finance_lab.agent import run_research_session
from finance_lab.core import ROOT
from finance_lab.evidence import (
    create_study,
    get_execution_by_plan_id,
    make_scoped_claim_id,
    register_execution,
)
from finance_lab.intent import interpret_question
from finance_lab.llm_client import LLMClient, LLMConfig
from finance_lab.query import execute_confirmed_plan
from finance_lab.replay import verify_bundle, verify_single_result
from finance_lab.report import BUNDLE_VERSION, build_report_bundle_zip, generate_study_report
from finance_lab.samples import load_sample
from finance_lab.storage import (
    apply_crosscheck_verification,
    get_snapshot_coverage,
    import_snapshot,
)


def _setup_snapshot(tmp_path, sample_key: str = 'demo', owner_session: str | None = None):
    db = tmp_path / f'{sample_key}_r1.duckdb'
    blob, _, meta = load_sample(sample_key)
    snap = import_snapshot(db, blob, meta, sample_key=sample_key, owner_session=owner_session)
    sid = snap['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id=owner_session)
    return db, sid, blob, meta, ctx


def test_r1_six_company_full_bundle_charts_claims_and_replay(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    intent = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    chart_dir = tmp_path / 'agent_charts'
    out = run_research_session(
        db,
        session_id='sess_demo',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        question='制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？',
        max_extra_rounds=2,
        max_calls=12,
        chart_dir=chart_dir,
    )

    bundle_dir = tmp_path / 'bundle_demo'
    report_bundle = generate_study_report(
        db,
        study_id=out['study_id'],
        session_id='sess_demo',
        output_dir=bundle_dir,
        research_session=out,
    )

    required_files = [
        'report.md',
        'manifest.json',
        'plans.json',
        'calls.jsonl',
        'results.json',
        'members.csv',
        'claims.json',
        'evidence.json',
        'provenance.json',
        'dataset.csv',
        'dataset.json',
    ]
    for fname in required_files:
        assert (bundle_dir / fname).is_file(), f'missing {fname}'

    manifest = report_bundle['manifest']
    assert manifest['bundle_version'] == BUNDLE_VERSION
    assert manifest['study_id'] == out['study_id']
    assert manifest['snapshot_id'] == sid
    assert manifest['data_packaging']['shareable'] is True
    assert manifest['charts'], 'charts must be exported into bundle'
    for ch in manifest['charts']:
        assert (bundle_dir / ch['svg_file']).is_file()
        assert (bundle_dir / ch['table_file']).is_file()
        assert ch['table_file'] in manifest['files_sha256']

    md = report_bundle['report_md']
    assert '2/3' in md and '1/3' in md
    assert '甲' in md and '丙' in md
    assert '缺原文核对记录' in md or '未核验' in md

    # Provenance traces every company to exact values and explicitly flags verification gaps on simulated demo
    prov = report_bundle['provenance']
    assert '001' in prov['companies']
    assert prov['companies']['001']['financials']
    assert prov['companies']['001']['missing_verification_gaps']

    # Verify directory & zip offline without any model or DB access
    dir_verdict = verify_bundle(bundle_dir)
    assert dir_verdict['ok'] is True
    assert dir_verdict['verified_results'] >= 2
    assert dir_verdict['verified_claims'] >= 1

    zip_path = tmp_path / 'bundle_demo.zip'
    zip_path.write_bytes(build_report_bundle_zip(report_bundle))
    zip_verdict = verify_bundle(zip_path)
    assert zip_verdict['ok'] is True

    # CLI test on zip bundle
    proc = subprocess.run(
        [sys.executable, '-m', 'finance_lab.replay', str(zip_path)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert f"复算一致 {out['study_id']}" in proc.stdout


def test_r1_annual_sample_provenance_pages_and_verifications(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'annual')
    crosscheck_path = ROOT / 'docs' / 'annual_crosscheck.json'
    crosscheck_records = json.loads(crosscheck_path.read_text(encoding='utf-8'))
    verif_summary = apply_crosscheck_verification(
        db, sid, crosscheck_records, basis='annual_report_pdf_check'
    )
    assert verif_summary['matched'] > 0

    intent = interpret_question('2023 年白酒样本里，应收账款增速比营业收入增速快的公司，次年盈利能力更容易下降吗？', ctx)
    out = run_research_session(
        db,
        session_id='sess_annual',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        max_extra_rounds=1,
        max_calls=8,
    )

    bundle_dir = tmp_path / 'bundle_annual'
    rep = generate_study_report(
        db,
        study_id=out['study_id'],
        session_id='sess_annual',
        output_dir=bundle_dir,
        research_session=out,
    )
    prov = rep['provenance']
    assert '600519' in prov['companies']
    assert '600809' in prov['companies']

    # Annual report provenance contains PDF URLs, pages, and verification IDs
    moutai_fp = prov['companies']['600519']['field_provenance']
    assert any(row['pages'] == '59–60' and 'moutai.com.cn' in (row['location'] or '') for row in moutai_fp)
    assert any(row['verify_status'] == 'verified' and row['matched_verification_ids'] for row in moutai_fp)

    md = rep['report_md']
    assert '贵州茅台' in md and '山西汾酒' in md
    assert '59–60' in md and '54–55' in md
    assert '只描述这两家企业' in md
    assert verify_bundle(bundle_dir)['ok'] is True


def test_r1_zero_gap_sensitivity_overlap_and_review_zone(tmp_path):
    # Create an 8-company CSV matching Round 4 zero-gap case (base 2/4 vs 2/4, remove 703 -> -16.67pp, >5pp -> only 703 moves -> -26.67pp)
    rows = [
        'code,name,industry,year,ar,revenue,assets,profit',
        # Observed 4 companies (2 down, 2 not down)
        '701,甲一,制造业,2022,100,100,1000,100',
        '701,甲一,制造业,2023,120,110,1000,120',
        '701,甲一,制造业,2024,120,120,1000,90',   # down
        '702,乙二,制造业,2022,100,100,1000,100',
        '702,乙二,制造业,2023,120,110,1000,120',
        '702,乙二,制造业,2024,120,120,1000,80',   # down
        '703,丙三,制造业,2022,100,100,1000,100',
        '703,丙三,制造业,2023,113,110,1000,100',  # gap = 3pp (>0, <=5) -> not down in 2024
        '703,丙三,制造业,2024,113,120,1000,130',  # up (not down)
        '704,丁四,制造业,2022,100,100,1000,100',
        '704,丁四,制造业,2023,120,110,1000,100',
        '704,丁四,制造业,2024,120,120,1000,140',  # up (not down)
        # Control 4 companies (2 down, 2 not down)
        '705,戊五,制造业,2022,100,100,1000,100',
        '705,戊五,制造业,2023,105,110,1000,120',
        '705,戊五,制造业,2024,105,120,1000,85',   # down
        '706,己六,制造业,2022,100,100,1000,100',
        '706,己六,制造业,2023,105,110,1000,120',
        '706,己六,制造业,2024,105,120,1000,90',   # down
        '707,庚七,制造业,2022,100,100,1000,100',
        '707,庚七,制造业,2023,105,110,1000,100',
        '707,庚七,制造业,2024,105,120,1000,120',  # up
        '708,辛八,制造业,2022,100,100,1000,100',
        '708,辛八,制造业,2023,105,110,1000,100',
        '708,辛八,制造业,2024,105,120,1000,130',  # up
    ]
    csv_blob = ('\n'.join(rows) + '\n').encode('utf-8')
    meta = {
        'kind': 'manual',
        'source': '八家零差值测试样本',
        'as_of': '2026-12-13',
        'unit': '万元',
        'scope': '合并',
        'industry_version': '模拟制造业v1',
        'license_scope': 'public',
        'columns': {'ar': '应收账款', 'revenue': '营业收入', 'assets': '总资产', 'profit': '净利润'},
    }
    db = tmp_path / 'zero_gap.duckdb'
    snap = import_snapshot(db, csv_blob, meta)
    sid = snap['snapshot_id']
    ctx = get_snapshot_coverage(db, sid)

    class _MockZeroGapClient(LLMClient):
        def __init__(self) -> None:
            super().__init__(LLMConfig(provider='mock', api_key='mock', base_url='http://mock', model='mock-llm'))
            self._idx = 0

        def complete_json(self, system_prompt, user_payload, *, prompt_version):
            self._idx += 1
            if self._idx == 1:
                payload = {
                    'action': 'run_check',
                    'skill_id': 'robustness_critique',
                    'check_type': 'leave_one_out',
                    'reason': '检查移除边界样本 703 后的变化',
                    'expected_criterion': '观察组差值是否仍为零',
                    'tool_name': 'group_compare',
                    'params': {
                        'plan': {
                            'task': 'compare',
                            'sample': sid,
                            'year': 2023,
                            'industry': '制造业',
                            'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'gt', 'threshold_pp': 0},
                            'outcome': {'metric': 'roa', 'horizon': 1, 'event': 'decrease'},
                            'summary': 'event_rate',
                        },
                        'exclude_codes': ['703'],
                    },
                }
            elif self._idx == 2:
                payload = {
                    'action': 'run_check',
                    'skill_id': 'robustness_critique',
                    'check_type': 'threshold_sensitivity',
                    'reason': '测试严格大于 5 个百分点门槛',
                    'expected_criterion': '是否因边界样本换组而出现差值',
                    'tool_name': 'group_compare',
                    'params': {
                        'plan': {
                            'task': 'compare',
                            'sample': sid,
                            'year': 2023,
                            'industry': '制造业',
                            'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'gt', 'threshold_pp': 5},
                            'outcome': {'metric': 'roa', 'horizon': 1, 'event': 'decrease'},
                            'summary': 'event_rate',
                        },
                        'exclude_codes': [],
                    },
                }
            else:
                payload = {
                    'action': 'stop',
                    'skill_id': 'robustness_critique',
                    'reason': '多项敏感性检查指向样本 703 显著影响结果（疑似导致差值偏移）',
                    'expected_criterion': '',
                }
            return {'parsed': payload, 'raw_text': json.dumps(payload, ensure_ascii=False), 'usage': {}, 'latency_ms': 1}

    intent = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    out = run_research_session(
        db,
        session_id='sess_zero',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        llm_client=_MockZeroGapClient(),
        max_extra_rounds=3,
        max_calls=12,
    )
    assert len(out['contrary_evidence']) == 2
    assert all(e['sensitivity_flag'] == 'gap_emerged_from_zero' for e in out['contrary_evidence'])

    bundle_dir = tmp_path / 'bundle_zero'
    rep = generate_study_report(
        db,
        study_id=out['study_id'],
        session_id='sess_zero',
        output_dir=bundle_dir,
        research_session=out,
        narrative='推测未剔除样本也显著存在同样导致关系。',
        raw_csv_blob=csv_blob,
        raw_metadata=meta,
    )
    md = rep['report_md']
    # Round 4 requirement 1: render gap_emerged_from_zero as sensitivity (NOT "方向反转") + 703 overlap warning
    assert '对样本或门槛敏感（基准无差值，调整后出现非零差值）' in md
    assert '**方向反转**' not in md
    assert '重叠敏感性提示' in md and '703' in md
    assert any(ov['code'] == '703' and ov['check_count'] >= 2 for ov in rep['sensitivity_summary']['overlapping_companies'])

    # Round 4 requirement 2 & 3: unverified narrative & disallowed wording quarantined to review zone + small sample notice
    assert '## 8. 人工审阅区：模型说明与待核实假设（未自动核验）' in md
    assert '措辞告警' in md
    assert '不能外推为长期模型成功率' in md
    assert verify_bundle(bundle_dir)['ok'] is True


def test_r1_claim_tampering_rejected_and_cross_session_blocked(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo', owner_session='sess_a')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, session_id='sess_a')

    q2 = interpret_question('至少快十个百分点呢？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex2 = execute_confirmed_plan(q2, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, session_id='sess_a', parent_execution=ex1)

    study_id = create_study(db, session_id='sess_a', question='tamper check', snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_a', execution=ex1, is_primary=True, round_no=1)
    r2 = register_execution(
        db, study_id=study_id, session_id='sess_a', execution=ex2, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2
    )

    # Cross-session must raise PermissionError
    with pytest.raises(PermissionError, match='跨会话'):
        generate_study_report(db, study_id=study_id, session_id='sess_b')

    bad_claims = [
        # Swap K01 to point to R02 (which is 50% vs 50%) while claiming higher
        {
            'claim_id': make_scoped_claim_id(study_id, 'K_SWAP'),
            'kind': 'group_comparison',
            'result_id': r2['result_id'],
            'left': 'observed.down_rate',
            'right': 'control.down_rate',
            'direction': 'higher',
            'unit': 'percentage_point',
        },
        # Tamper denominator
        {
            'claim_id': make_scoped_claim_id(study_id, 'K_DENOM'),
            'kind': 'group_rate',
            'result_id': r1['result_id'],
            'group': 'observed',
            'event': 'decrease',
            'down': 2,
            'n': 4,
        },
        # Forge causal / significance wording
        {
            'claim_id': make_scoped_claim_id(study_id, 'K_CAUSAL'),
            'kind': 'group_comparison',
            'result_id': r1['result_id'],
            'left': 'observed.down_rate',
            'right': 'control.down_rate',
            'direction': 'higher',
            'unit': 'percentage_point',
            'statement_text': '应收增速快显著导致次年盈利能力下降',
        },
    ]

    rep = generate_study_report(
        db,
        study_id=study_id,
        session_id='sess_a',
        output_dir=tmp_path / 'bundle_claims',
        claims=bad_claims,
    )
    rejected_ids = {c['claim_id']: c['error_code'] for c in rep['claims']['rejected_claims']}
    assert rejected_ids[make_scoped_claim_id(study_id, 'K_SWAP')] == 'direction_mismatch'
    assert rejected_ids[make_scoped_claim_id(study_id, 'K_DENOM')] == 'count_mismatch'
    assert rejected_ids[make_scoped_claim_id(study_id, 'K_CAUSAL')] == 'disallowed_wording'

    # Rejected claims must not enter verified_claims
    verified_ids = {c['claim_id'] for c in rep['claims']['verified_claims']}
    assert not (verified_ids & set(rejected_ids))
    assert '核验未通过（已拦截' in rep['report_md']


def test_r1_shareable_vs_local_only_boundary(tmp_path):
    # Private user-uploaded CSV (non-builtin sample_key=None + owner_session) -> must NOT embed dataset.csv
    blob, _, meta = load_sample('demo')
    local_meta = deepcopy(meta)
    local_meta['license_scope'] = 'local'
    db = tmp_path / 'local_only.duckdb'
    snap = import_snapshot(db, blob, local_meta, sample_key=None, owner_session='sess_priv')
    sid = snap['snapshot_id']
    ctx = get_snapshot_coverage(db, sid, session_id='sess_priv')

    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, session_id='sess_priv')
    study_id = create_study(db, session_id='sess_priv', question='private sample test', snapshot_id=sid)
    register_execution(db, study_id=study_id, session_id='sess_priv', execution=ex1, is_primary=True, round_no=1)

    bundle_dir = tmp_path / 'bundle_private'
    rep = generate_study_report(
        db,
        study_id=study_id,
        session_id='sess_priv',
        output_dir=bundle_dir,
        raw_csv_blob=blob,
        raw_metadata=local_meta,
    )
    assert rep['shareable'] is False
    assert not (bundle_dir / 'dataset.csv').exists()
    assert not (bundle_dir / 'dataset.json').exists()
    assert rep['manifest']['data_packaging']['included_dataset_file'] is None

    # Save external private CSV & wrong CSV to test offline --csv recomputation
    priv_csv = tmp_path / 'private_local.csv'
    priv_csv.write_bytes(blob)
    # G3-5：本地包不随附口径元数据；只给 CSV 时操作程序记录未复算，不算通过，另给元数据后完整复算
    only_csv = verify_bundle(bundle_dir, csv_path=priv_csv)
    assert only_csv['ok'] is False and [m['field'] for m in only_csv['mismatches']] == ['missing_inputs']
    priv_meta = tmp_path / 'private_local.json'
    priv_meta.write_text(json.dumps(local_meta, ensure_ascii=False), encoding='utf-8')
    assert verify_bundle(bundle_dir, csv_path=priv_csv, meta_path=priv_meta)['ok'] is True

    wrong_csv = tmp_path / 'wrong.csv'
    annual_blob, _, _ = load_sample('annual')
    wrong_csv.write_bytes(annual_blob)
    wrong_verdict = verify_bundle(bundle_dir, csv_path=wrong_csv)
    assert wrong_verdict['ok'] is False
    assert wrong_verdict['first_mismatch']['field'] == 'dataset_sha256'


def test_r1_replay_tamper_localization_all_dimensions(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    intent = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    out = run_research_session(
        db,
        session_id='sess_tamper',
        snapshot_id=sid,
        primary_intent=intent,
        confirmed=True,
        max_extra_rounds=1,
        max_calls=10,
        chart_dir=tmp_path / 'charts',
    )
    orig_dir = tmp_path / 'orig_bundle'
    generate_study_report(db, study_id=out['study_id'], session_id='sess_tamper', output_dir=orig_dir, research_session=out)
    assert verify_bundle(orig_dir)['ok'] is True

    def _clone_dir(name: str) -> Path:
        dst = tmp_path / name
        dst.mkdir(parents=True, exist_ok=True)
        for p in orig_dir.rglob('*'):
            rel = p.relative_to(orig_dir)
            if p.is_dir():
                (dst / rel).mkdir(parents=True, exist_ok=True)
            else:
                (dst / rel).write_bytes(p.read_bytes())
        return dst

    # 1. Tamper denominator in results.json -> pinpoints snapshot, plan, tool, denominator
    d1 = _clone_dir('t_denom')
    res_obj = json.loads((d1 / 'results.json').read_text(encoding='utf-8'))
    target_plan = res_obj['results'][0]['plan_id']
    res_obj['results'][0]['result']['groups'][0]['n'] = 99
    (d1 / 'results.json').write_text(json.dumps(res_obj, ensure_ascii=False, indent=2), encoding='utf-8')
    v1 = verify_bundle(d1)
    assert v1['ok'] is False
    assert v1['first_mismatch']['snapshot_id'] == sid
    assert v1['first_mismatch']['plan_id'] == target_plan
    assert v1['first_mismatch']['field'] == 'denominator'

    # 2. Tamper group_diff_pp in results.json
    d2 = _clone_dir('t_diff')
    res_obj = json.loads((d2 / 'results.json').read_text(encoding='utf-8'))
    res_obj['results'][0]['group_diff_pp'] = 12.34
    (d2 / 'results.json').write_text(json.dumps(res_obj, ensure_ascii=False, indent=2), encoding='utf-8')
    v2 = verify_bundle(d2)
    assert v2['ok'] is False
    assert v2['first_mismatch']['field'] == 'group_diff_pp'

    # 3. Tamper claims.json direction
    d3 = _clone_dir('t_claim')
    cl_obj = json.loads((d3 / 'claims.json').read_text(encoding='utf-8'))
    k01 = next(c for c in cl_obj['verified_claims'] if c['kind'] == 'group_comparison')
    k01['claim']['direction'] = 'lower'
    (d3 / 'claims.json').write_text(json.dumps(cl_obj, ensure_ascii=False, indent=2), encoding='utf-8')
    v3 = verify_bundle(d3)
    assert v3['ok'] is False
    assert v3['first_mismatch']['claim_id'] == k01['claim_id']
    assert v3['first_mismatch']['field'] == 'direction'

    # 4. Tamper members.csv
    d4 = _clone_dir('t_members')
    m_txt = (d4 / 'members.csv').read_text(encoding='utf-8').replace(',observed,', ',control,', 1)
    (d4 / 'members.csv').write_text(m_txt, encoding='utf-8')
    v4 = verify_bundle(d4)
    assert v4['ok'] is False
    assert v4['first_mismatch']['field'] == 'members.csv'

    # 5. Tamper chart table JSON
    d5 = _clone_dir('t_chart')
    manifest = json.loads((d5 / 'manifest.json').read_text(encoding='utf-8'))
    tbl_rel = manifest['charts'][0]['table_file']
    tbl_rows = json.loads((d5 / tbl_rel).read_text(encoding='utf-8'))
    tbl_rows[0]['n'] = 999
    (d5 / tbl_rel).write_text(json.dumps(tbl_rows, ensure_ascii=False, indent=2), encoding='utf-8')
    v5 = verify_bundle(d5)
    assert v5['ok'] is False
    assert v5['first_mismatch']['field'] == 'chart_table'

    # 6. Tamper report.md prose -> caught by manifest files_sha256
    d6 = _clone_dir('t_md')
    (d6 / 'report.md').write_text('# 被篡改的报告\n', encoding='utf-8')
    v6 = verify_bundle(d6)
    assert v6['ok'] is False
    assert v6['first_mismatch']['file'] == 'report.md'
    assert v6['first_mismatch']['field'] == 'file_sha256'


def test_r1_extended_dsl_single_file_and_v01_replay_parity(tmp_path):
    from finance_lab.core import DEMO, run as run_v01

    # Generate canonical 0.1 JSON in tmp_path so fresh clones without reports/ still verify
    demo_blob = DEMO.read_bytes()
    v01_obj = run_v01(demo_blob, op='ge', threshold_pp=10)
    assert v01_obj['id'] == 'bd5fbc9266b3ae57'
    v01_path = tmp_path / 'bd5fbc9266b3ae57.json'
    v01_path.write_text(json.dumps(v01_obj, ensure_ascii=False, indent=2), encoding='utf-8')
    v01_verdict = verify_single_result(json.loads(v01_path.read_text(encoding='utf-8')))
    assert v01_verdict['ok'] is True and v01_verdict['mode'] == 'v01'

    # Extended DSL single-file replay (screen + mean_diff + net_margin)
    db, sid, blob, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q_screen = interpret_question('只看制造业里营业收入增速超过百分之十的公司有哪些？', ctx)
    ex_screen = execute_confirmed_plan(q_screen, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    assert verify_single_result(ex_screen['result'], blob=blob)['ok'] is True

    mean_diff_plan = {
        'task': 'compare',
        'sample': 'demo',
        'year': 2023,
        'industry': '制造业',
        'group_by': {'metric': 'ar_minus_revenue_growth_pp', 'op': 'gt', 'threshold_pp': 0},
        'outcome': {'metric': 'net_margin', 'horizon': 1, 'event': 'decrease'},
        'summary': 'mean_diff',
    }
    q_mean = {
        'status': 'executable',
        'validation': {'ok': True},
        'plan': mean_diff_plan,
        'mode': 'rule',
    }
    ex_mean = execute_confirmed_plan(q_mean, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    assert verify_single_result(ex_mean['result'], blob=blob)['ok'] is True

    tampered = deepcopy(ex_mean['result'])
    tampered['groups'][0]['mean_change'] = 99.0
    with pytest.raises(ValueError, match='mean_change'):
        verify_single_result(tampered, blob=blob)


def test_r1_app_ui_generate_report_and_download_zip(tmp_path, monkeypatch):
    db_path = tmp_path / 'app_r1.duckdb'
    monkeypatch.setenv('FINANCE_LAB_DB', str(db_path))

    page = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=20)
    page.run()
    assert not page.exception

    page.text_input(key='nl_question').set_value(
        '制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？'
    ).run()
    page.button(key='nl_parse_btn').click().run()
    page.button(key='nl_confirm_btn').click().run()
    assert not page.exception

    page.button(key='r1_generate_btn').click().run()
    assert not page.exception and not page.error
    cached = page.session_state['r1_report_bundle']
    assert cached is not None
    assert cached['study_id'] == page.session_state['nl_study_id']
    assert '2/3' in cached['report_md']

    zip_file = tmp_path / 'ui_exported.zip'
    zip_file.write_bytes(cached['zip_bytes'])
    with zipfile.ZipFile(zip_file, 'r') as zf:
        names = set(zf.namelist())
        assert {'report.md', 'manifest.json', 'plans.json', 'calls.jsonl', 'results.json', 'members.csv', 'claims.json', 'evidence.json', 'provenance.json', 'dataset.csv'} <= names
    assert verify_bundle(zip_file)['ok'] is True


def test_r1_unverified_session_evidence_recomputed_and_quarantined(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    q2 = interpret_question('至少快十个百分点呢？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex2 = execute_confirmed_plan(q2, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)

    study_id = create_study(db, session_id='sess_ev', question='evidence integrity', snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_ev', execution=ex1, is_primary=True, round_no=1)
    r2 = register_execution(
        db, study_id=study_id, session_id='sess_ev', execution=ex2, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2
    )

    # Unknown result_id must be explicitly rejected
    bad_unknown = {'supporting_evidence': [{'result_id': 'RS_nonexistent', 'classification_note': 'fake'}]}
    with pytest.raises(ValueError, match='未知或不属于本研究的结果编号'):
        generate_study_report(db, study_id=study_id, session_id='sess_ev', research_session=bad_unknown)

    # Forged supporting_evidence numeric diff & causal wording must NEVER appear in Section 4
    tampered_session = {
        'supporting_evidence': [
            {
                'result_id': r2['result_id'],
                'base_group_diff_pp': 33.33333,
                'compare_group_diff_pp': 88.88,
                'classification_note': '已证明显著因果关系',
            }
        ]
    }
    bundle_dir = tmp_path / 'bundle_ev'
    rep = generate_study_report(
        db,
        study_id=study_id,
        session_id='sess_ev',
        output_dir=bundle_dir,
        research_session=tampered_session,
    )
    sec4 = rep['report_md'].split('## 4.')[1].split('\n## ')[0]
    sec8 = rep['report_md'].split('## 8.')[1]
    assert '88.88' not in sec4
    assert '已证明显著因果关系' not in sec4
    assert '组间差值消失（归零）' in sec4
    assert '已证明显著因果关系' in sec8
    assert '措辞告警' in sec8

    ev_items = rep['evidence']['items']
    assert len(ev_items) == 1 and ev_items[0]['bucket'] == 'contrary'
    assert ev_items[0]['compare_group_diff_pp'] == 0.0
    assert verify_bundle(bundle_dir)['ok'] is True

    # Tampering evidence.json directly must be caught by verify_bundle
    ev_obj = json.loads((bundle_dir / 'evidence.json').read_text(encoding='utf-8'))
    ev_obj['items'][0]['bucket'] = 'supporting'
    ev_obj['items'][0]['compare_group_diff_pp'] = 88.88
    (bundle_dir / 'evidence.json').write_text(json.dumps(ev_obj, ensure_ascii=False, indent=2), encoding='utf-8')
    v_ev = verify_bundle(bundle_dir)
    assert v_ev['ok'] is False
    assert v_ev['first_mismatch']['file'] == 'evidence.json'
    assert v_ev['first_mismatch']['field'] in ('evidence_bucket', 'group_diff_pp')


def test_r1_manifest_cross_bindings_tamper_localization(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    q2 = interpret_question('至少快十个百分点呢？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex2 = execute_confirmed_plan(q2, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)

    study_id = create_study(db, session_id='sess_bind', question='binding check', snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_bind', execution=ex1, is_primary=True, round_no=1)
    r2 = register_execution(
        db, study_id=study_id, session_id='sess_bind', execution=ex2, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2
    )

    orig_dir = tmp_path / 'bind_orig'
    rep = generate_study_report(db, study_id=study_id, session_id='sess_bind', output_dir=orig_dir)
    assert verify_bundle(orig_dir)['ok'] is True

    for field, bad_val in (
        ('primary_result_id', r2['result_id']),
        ('primary_plan_id', r2['plan_id']),
        ('snapshot_id', 'S_wrong'),
        ('study_id', 'ST_wrong'),
    ):
        dst = tmp_path / f'bind_{field}'
        dst.mkdir(parents=True, exist_ok=True)
        for p in orig_dir.rglob('*'):
            rel = p.relative_to(orig_dir)
            if p.is_dir():
                (dst / rel).mkdir(parents=True, exist_ok=True)
            else:
                (dst / rel).write_bytes(p.read_bytes())
        m = deepcopy(rep['manifest'])
        m[field] = bad_val
        (dst / 'manifest.json').write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding='utf-8')
        v = verify_bundle(dst)
        assert v['ok'] is False
        assert v['first_mismatch']['file'] == 'manifest.json'
        assert v['first_mismatch']['field'] == field
        assert v['first_mismatch']['actual'] == bad_val


def test_r1_supplemental_table_event_direction_and_units(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    q_up = interpret_question('改看次年ROA更容易上升吗？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex_up = execute_confirmed_plan(q_up, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)
    q_screen = interpret_question('只看制造业里营业收入增速超过百分之十的公司有哪些？', ctx)
    ex_screen = execute_confirmed_plan(q_screen, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)

    study_id = create_study(db, session_id='sess_dir', question=q1['summary_zh'], snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_dir', execution=ex1, is_primary=True, round_no=1)
    r_up = register_execution(
        db, study_id=study_id, session_id='sess_dir', execution=ex_up, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2
    )
    r_scr = register_execution(
        db, study_id=study_id, session_id='sess_dir', execution=ex_screen, parent_plan_id=r1['plan_id'], is_primary=False, round_no=3
    )

    rep = generate_study_report(db, study_id=study_id, session_id='sess_dir', output_dir=tmp_path / 'dir_bundle')
    md = rep['report_md']
    up_row = next(line for line in md.splitlines() if line.startswith('|') and r_up['result_id'] in line)
    scr_row = next(line for line in md.splitlines() if line.startswith('|') and r_scr['result_id'] in line)
    assert '次年 ROA上升' in up_row and '上升 1/3' in up_row
    assert '筛选：营业收入增速 > 10' in scr_row and '不适用（筛选）' in scr_row


def test_r1_app_ui_followup_invalidates_stale_bundle_cache(tmp_path, monkeypatch):
    db_path = tmp_path / 'app_r1_stale.duckdb'
    monkeypatch.setenv('FINANCE_LAB_DB', str(db_path))

    page = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=20).run()
    assert not page.exception

    def _run_q(text: str) -> None:
        page.text_input(key='nl_question').set_value(text).run()
        page.button(key='nl_parse_btn').click().run()
        page.button(key='nl_confirm_btn').click().run()
        assert not page.exception and not page.error

    _run_q('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？')
    page.button(key='r1_generate_btn').click().run()
    old_bundle = page.session_state['r1_report_bundle']
    assert old_bundle is not None
    assert any('完整复算包' in x.label for x in page.get('download_button'))

    # Second confirmed follow-up must immediately invalidate the stale R1 bundle & hide old download buttons
    _run_q('至少快十个百分点呢？')
    assert len(page.session_state['nl_history']) == 2
    assert page.session_state['r1_report_bundle'] is None
    assert not any('完整复算包' in x.label for x in page.get('download_button'))

    # Regenerating produces fresh report & zip containing 2/4 follow-up results
    page.button(key='r1_generate_btn').click().run()
    fresh = page.session_state['r1_report_bundle']
    assert fresh is not None
    assert fresh['zip_bytes'] != old_bundle['zip_bytes']
    assert '2/4' in fresh['report_md']


def test_r1_overlap_members_only_ignores_forged_steps_and_replay_verifies_summary(tmp_path):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    q2 = interpret_question('至少快十个百分点呢？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex2 = execute_confirmed_plan(q2, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)
    q3 = interpret_question('改看次年ROA更容易上升吗？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex3 = execute_confirmed_plan(q3, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)

    study_id = create_study(db, session_id='sess_ov', question='overlap members only', snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_ov', execution=ex1, is_primary=True, round_no=1)
    r2 = register_execution(db, study_id=study_id, session_id='sess_ov', execution=ex2, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2)
    r3 = register_execution(db, study_id=study_id, session_id='sess_ov', execution=ex3, parent_plan_id=r1['plan_id'], is_primary=False, round_no=3)

    d_clean = tmp_path / 'ov_clean'
    clean = generate_study_report(db, study_id=study_id, session_id='sess_ov', output_dir=d_clean)
    assert not clean['sensitivity_summary']['overlapping_companies']
    assert '重叠敏感性提示' not in clean['report_md']

    # Unknown step references must be refused
    with pytest.raises(ValueError, match='未知或不属于本研究的结果编号'):
        generate_study_report(
            db,
            study_id=study_id,
            session_id='sess_ov',
            research_session={
                'steps': [{'tool_name': 'group_compare', 'plan_id': 'missing_plan', 'result_id': 'missing_rid', 'moved_companies': [{'code': '001', 'name': '甲'}]}]
            },
        )

    # Valid IDs with forged moved_companies must NEVER enter sensitivity_summary or Section 4
    forged = generate_study_report(
        db,
        study_id=study_id,
        session_id='sess_ov',
        output_dir=tmp_path / 'ov_forged',
        research_session={
            'steps': [
                {'tool_name': 'group_compare', 'plan_id': r2['plan_id'], 'result_id': r2['result_id'], 'moved_companies': [{'code': '001', 'name': '甲'}]},
                {'tool_name': 'group_compare', 'plan_id': r3['plan_id'], 'result_id': r3['result_id'], 'moved_companies': [{'code': '001', 'name': '甲'}]},
            ]
        },
    )
    assert forged['sensitivity_summary'] == clean['sensitivity_summary']
    assert '重叠敏感性提示' not in forged['report_md']

    # Tampering manifest sensitivity_summary must be caught by verify_bundle
    m = json.loads((d_clean / 'manifest.json').read_text(encoding='utf-8'))
    m['sensitivity_summary'] = {'exploratory_check_count': 2, 'overlapping_companies': [{'code': '001', 'name': '甲', 'check_count': 2, 'checks': ['fake']}]}
    (d_clean / 'manifest.json').write_text(json.dumps(m, ensure_ascii=False), encoding='utf-8')
    v_sum = verify_bundle(d_clean)
    assert v_sum['ok'] is False
    assert v_sum['first_mismatch']['field'] == 'sensitivity_summary'


def test_r1_evidence_internal_consistency_even_with_updated_sha(tmp_path):
    import hashlib

    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    q2 = interpret_question('至少快十个百分点呢？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex2 = execute_confirmed_plan(q2, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)
    q3 = interpret_question('改看次年ROA更容易上升吗？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex3 = execute_confirmed_plan(q3, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)

    study_id = create_study(db, session_id='sess_evc', question='evidence semantic consistency', snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_evc', execution=ex1, is_primary=True, round_no=1)
    r2 = register_execution(db, study_id=study_id, session_id='sess_evc', execution=ex2, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2)
    r3 = register_execution(db, study_id=study_id, session_id='sess_evc', execution=ex3, parent_plan_id=r1['plan_id'], is_primary=False, round_no=3)

    orig = tmp_path / 'evc_orig'
    generate_study_report(db, study_id=study_id, session_id='sess_evc', output_dir=orig)

    for case in ('base_exact_diff_pp', 'plan_id', 'missing', 'duplicate'):
        dst = tmp_path / f'evc_{case}'
        dst.mkdir(parents=True, exist_ok=True)
        for p in orig.rglob('*'):
            rel = p.relative_to(orig)
            if p.is_dir():
                (dst / rel).mkdir(parents=True, exist_ok=True)
            else:
                (dst / rel).write_bytes(p.read_bytes())

        ev_path = dst / 'evidence.json'
        ev_data = json.loads(ev_path.read_text(encoding='utf-8'))
        items = ev_data['items']
        if case == 'missing':
            items.pop()
        elif case == 'duplicate':
            items.append(deepcopy(items[0]))
        elif case == 'base_exact_diff_pp':
            items[0]['base_exact_diff_pp'] = '999/1'
        elif case == 'plan_id':
            items[0]['plan_id'] = items[1]['plan_id']

        ev_path.write_text(json.dumps(ev_data, ensure_ascii=False, indent=2), encoding='utf-8')
        mf = dst / 'manifest.json'
        m = json.loads(mf.read_text(encoding='utf-8'))
        m['files_sha256']['evidence.json'] = hashlib.sha256(ev_path.read_bytes()).hexdigest()
        mf.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding='utf-8')

        v = verify_bundle(dst)
        assert v['ok'] is False
        assert v['first_mismatch']['file'] == 'evidence.json'


@pytest.mark.parametrize('mode', ['drop_file_only', 'drop_file_and_manifest_entry', 'drop_manifest_entry_only'])
def test_r1_missing_required_evidence_file_even_without_manifest_entry(tmp_path, mode):
    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    q2 = interpret_question('至少快十个百分点呢？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex2 = execute_confirmed_plan(q2, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)

    study_id = create_study(db, session_id='sess_req', question='required file check', snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_req', execution=ex1, is_primary=True, round_no=1)
    register_execution(
        db, study_id=study_id, session_id='sess_req', execution=ex2, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2
    )

    bundle = generate_study_report(db, study_id=study_id, session_id='sess_req')
    files = dict(bundle['files'])
    assert 'evidence.json' in files

    if mode in ('drop_file_only', 'drop_file_and_manifest_entry'):
        del files['evidence.json']
    if mode in ('drop_file_and_manifest_entry', 'drop_manifest_entry_only'):
        manifest = json.loads(files['manifest.json'])
        del manifest['files_sha256']['evidence.json']
        files['manifest.json'] = json.dumps(manifest, ensure_ascii=False).encode('utf-8')

    zpath = tmp_path / f'{mode}.zip'
    zpath.write_bytes(build_report_bundle_zip({'files': files}))
    v = verify_bundle(zpath)
    assert v['ok'] is False
    assert v['first_mismatch']['file'] == 'evidence.json'


@pytest.mark.parametrize('payload_text', ['null', '[]', '{"items": null}'])
def test_r1_evidence_json_non_object_or_null_rejected_even_with_updated_sha(tmp_path, payload_text):
    import hashlib

    db, sid, _, _, ctx = _setup_snapshot(tmp_path, 'demo')
    q1 = interpret_question('制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？', ctx)
    ex1 = execute_confirmed_plan(q1, confirmed=True, context=ctx, db_path=db, snapshot_id=sid)
    q2 = interpret_question('至少快十个百分点呢？', ctx, parent_plan=ex1['plan'], parent_plan_id=ex1['result']['id'])
    ex2 = execute_confirmed_plan(q2, confirmed=True, context=ctx, db_path=db, snapshot_id=sid, parent_execution=ex1)

    study_id = create_study(db, session_id='sess_null', question='evidence type check', snapshot_id=sid)
    r1 = register_execution(db, study_id=study_id, session_id='sess_null', execution=ex1, is_primary=True, round_no=1)
    register_execution(
        db, study_id=study_id, session_id='sess_null', execution=ex2, parent_plan_id=r1['plan_id'], is_primary=False, round_no=2
    )

    bundle_dir = tmp_path / f'type_case_{hashlib.md5(payload_text.encode()).hexdigest()[:6]}'
    generate_study_report(db, study_id=study_id, session_id='sess_null', output_dir=bundle_dir)

    ev_path = bundle_dir / 'evidence.json'
    ev_path.write_text(payload_text, encoding='utf-8')
    mf = bundle_dir / 'manifest.json'
    manifest = json.loads(mf.read_text(encoding='utf-8'))
    manifest['files_sha256']['evidence.json'] = hashlib.sha256(ev_path.read_bytes()).hexdigest()
    mf.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')

    v = verify_bundle(bundle_dir)
    assert v['ok'] is False
    assert v['first_mismatch']['file'] == 'evidence.json'
