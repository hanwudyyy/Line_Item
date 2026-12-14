import hashlib
import io
import json
import os
import uuid
from decimal import InvalidOperation
from pathlib import Path

import pandas as pd
import duckdb
import streamlit as st

from finance_lab.core import (
    DEMO,
    EXPECTED_HEADER,
    FIELDS,
    decode_csv_bytes,
    detect_industry_inconsistencies,
    run,
)
from finance_lab.import_csv import validate_metadata
from finance_lab.intent import ModelIntentBackend
from finance_lab.llm_client import LLMClient, LLMConfig, LLMServiceError
from finance_lab.samples import SAMPLES, load_sample
from finance_lab.schema import STANDARD_FIELDS
from finance_lab.storage import DEFAULT_DB, get_snapshot_coverage, import_snapshot
from finance_lab.study_service import DuckDBStudyStore, StaleCandidateError, StudyService

st.set_page_config(page_title='财报研究助手 · 复算实验')
st.title('应收增速与次年盈利能力')
labels = {key: value[0] for key, value in SAMPLES.items()}
labels['upload'] = '导入 CSV 与口径说明'
sample = st.radio('数据样本', list(labels), format_func=labels.__getitem__, horizontal=True)
year = 2023
try:
    if sample == 'upload':
        csv_file = st.file_uploader('公司年度财务表', type='csv')
        metadata_file = st.file_uploader('数据口径说明', type='json')
        if csv_file is None or metadata_file is None:
            st.write('上传 UTF-8 CSV 和配套 JSON。列名与格式可参照 README 中的样例，或直接下载下方模板文件。')
            tpl_col1, tpl_col2 = st.columns(2)
            tpl_col1.download_button(
                '下载示例 CSV 模板',
                DEMO.read_bytes(),
                file_name='demo.csv',
                mime='text/csv',
                key='tpl_dl_csv',
            )
            tpl_col2.download_button(
                '下载示例口径 JSON 模板',
                DEMO.with_suffix('.json').read_bytes(),
                file_name='demo.json',
                mime='application/json',
                key='tpl_dl_json',
            )
            st.stop()
        blob = csv_file.getvalue()
        try:
            metadata = validate_metadata(json.loads(metadata_file.getvalue()))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f'口径说明 JSON 格式或编码有误：{exc}') from exc
        text = decode_csv_bytes(blob)
        raw = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False)
        if list(raw.columns) != FIELDS or raw.empty:
            raise ValueError(f"CSV 为空或表头与预期不一致，需包含列：{','.join(EXPECTED_HEADER)}")
        try:
            years = sorted({int(str(value).strip()) for value in raw['year']})
        except ValueError as exc:
            raise ValueError('year 列包含非整数年份，请检查数据格式') from exc
        adjacent = [value for value in years if value - 1 in years and value + 1 in years]
        if not adjacent:
            raise ValueError('至少需要连续三个年度的数据')
        year = st.selectbox('基准年', adjacent, index=len(adjacent) - 1)
        base_industries = raw.loc[raw['year'].astype(str).str.strip().eq(str(year)), 'industry'].str.strip()
        ind_counts: dict[str, int] = {}
        for val in base_industries:
            if val:
                ind_counts[val] = ind_counts.get(val, 0) + 1
        industries = sorted(ind_counts, key=lambda name: (-ind_counts[name], name))
        if not industries:
            raise ValueError('基准年缺行业标签')
        industry = st.selectbox('行业或样本标签', industries)
        inconsistencies = detect_industry_inconsistencies(blob)
        if inconsistencies:
            details = '；'.join(
                f"{item['code']} {item['name']}（" + '、'.join(f'{yr}:{lbl}' for yr, lbl in sorted(item['by_year'].items())) + '）'
                for item in inconsistencies
            )
            st.warning(f'检测到同家公司跨年度行业标签不一致：{details}。基准年行业不符的公司将被自动排除并计入排除列表。')
    else:
        blob, industry, metadata = load_sample(sample)
        raw = pd.read_csv(io.BytesIO(blob), dtype=str, keep_default_na=False)
    base = run(blob, year=year, industry=industry)
except (ValueError, TypeError, KeyError, InvalidOperation, pd.errors.ParserError, UnicodeDecodeError, json.JSONDecodeError) as exc:
    st.error(f'无法读取样本。{exc}')
    st.stop()

st.caption(f"{metadata['source']} · 基准年 {year} · 金额单位为{metadata['unit']}")
if sample == 'annual':
    st.info('这两家公司用于核验财报口径与计算。样本中的差异只描述这两家公司。')
st.write('应收账款增速高于营收增速的公司，次年总资产收益率更容易下降吗？')
cut = st.number_input('新门槛（增速差至少达到多少个百分点）', value=10, step=1)
new = run(blob, year=year, industry=industry, op='ge', threshold_pp=cut)
titles = ['原条件 · 大于 0', f'新条件 · 至少 {cut}']
for col, title, result in zip(st.columns(2), titles, [base, new]):
    with col:
        st.subheader(title)
        for label, group in zip(['观察组', '对照组'], result['groups']):
            value = f"{group['down']}/{group['n']}（{group['rate']:.1%}）" if group['n'] else '无样本'
            st.write(label + '下降比例　' + value)
        st.caption('结果编号 ' + result['id'])
        st.download_button('下载该次计算记录', json.dumps(result, ensure_ascii=False, indent=2),
                           result['id'] + '.json', key=title)

previous = {row['code']: row['observed'] for row in base['records']}
moved = [row['name'] for row in new['records'] if previous[row['code']] != row['observed']]
st.write('换组企业　' + ('、'.join(moved) or '无'))
st.dataframe([{'企业': row['name'], '增速差（百分点）': row['gap_pp'], '2023 ROA (%)': row['roa_pct'],
               '2024 ROA (%)': row['next_roa_pct'], '新分组': '观察组' if row['observed'] else '对照组'}
              for row in new['records']], hide_index=True)
st.caption('ROA = 合并净利润 ÷ 年初与年末总资产的平均值。')
st.caption('说明：上方为固定门槛演示区，与下方自然语言研究相互独立。')
if new['excluded']:
    with st.expander(f"查看排除的 {len(new['excluded'])} 家公司"):
        st.write(new['excluded'])
with st.expander('核对三年原始数据'):
    labels_map = dict(code='代码', name='企业', industry='行业', year='年度',
                      ar='应收账款', revenue='营业收入', assets='总资产', profit='净利润')
    st.dataframe(raw.rename(columns=labels_map), hide_index=True)
    for report in metadata['reports'] if sample == 'annual' else []:
        st.write(f"{report['name']} · {report['annual_report']} 年报 · "
                 f"资产负债表第 {report['balance_pages']} 页 · 利润表第 {report['income_pages']} 页")
        st.link_button(f"查看 {report['name']} {report['annual_report']} 年报", report['url'])

# --- A1 / A2 自然语言首问、追问与方案确认区 ---
st.divider()
st.subheader('自然语言研究问法与方案确认（A1 / A2）')

db_path = Path(os.getenv('FINANCE_LAB_DB') or DEFAULT_DB)
study_service = StudyService(DuckDBStudyStore(db_path))
qp_session_id = str(st.query_params.get('session_id') or '').strip()
if 'nl_session_id' not in st.session_state:
    st.session_state['nl_session_id'] = qp_session_id or f'web_{uuid.uuid4().hex[:12]}'
elif qp_session_id and st.session_state['nl_session_id'] != qp_session_id:
    st.session_state['nl_session_id'] = qp_session_id
nl_session_id = st.session_state['nl_session_id']

all_years = sorted({int(str(v).strip()) for v in raw['year']})
adjacent_years = [v for v in all_years if (v - 1) in all_years and (v + 1) in all_years]
industries_by_year = {
    yr: sorted(set(raw.loc[raw['year'].astype(str).str.strip().eq(str(yr)), 'industry'].str.strip()) - {''})
    for yr in all_years
}
raw_nl_context = {
    'sample': sample,
    'years': all_years,
    'adjacent_years': adjacent_years,
    'industries_by_year': industries_by_year,
    'available_fields': list(STANDARD_FIELDS),
    'session_id': nl_session_id,
}

dataset_fp = f"{hashlib.sha256(blob).hexdigest()}|{year}|{industry}"
snap_cache_key = (str(db_path), sample, dataset_fp, '' if sample != 'upload' else nl_session_id)


def _ensure_authorized_snapshot() -> tuple[str, dict]:
    cached = st.session_state.get('nl_snapshot_cache') or {}
    if cached.get('key') == snap_cache_key:
        return cached['snapshot_id'], cached['context']
    owner = None if sample != 'upload' else nl_session_id
    s_key = sample if sample != 'upload' else None
    snap_info = import_snapshot(db_path, blob, metadata, sample_key=s_key, owner_session=owner)
    sid = snap_info['snapshot_id']
    cov = get_snapshot_coverage(db_path, sid, session_id=nl_session_id)
    ctx = {
        **raw_nl_context,
        **cov,
        'sample': cov.get('sample') or sample,
        'session_id': nl_session_id,
    }
    st.session_state['nl_snapshot_cache'] = {'key': snap_cache_key, 'snapshot_id': sid, 'context': ctx}
    return sid, ctx


snapshot_id: str | None = None
nl_context = raw_nl_context
if sample != 'upload':
    try:
        snapshot_id, nl_context = _ensure_authorized_snapshot()
    except duckdb.Error:
        st.error('系统繁忙，数据库写入冲突，请稍后重试。')
        st.stop()
elif (st.session_state.get('nl_snapshot_cache') or {}).get('key') == snap_cache_key:
    cached_snap = st.session_state['nl_snapshot_cache']
    snapshot_id = cached_snap['snapshot_id']
    nl_context = cached_snap['context']

_NL_STATE_KEYS = (
    'nl_candidate',
    'nl_candidate_sig',
    'nl_candidate_meta',
    'nl_parent_exec',
    'nl_parent_reg',
    'nl_study_id',
    'nl_history',
    'r1_report_bundle',
)
prev_fp = st.session_state.get('nl_fingerprint')
prev_study_id = st.session_state.get('nl_study_id')
prev_has_history = bool(st.session_state.get('nl_history'))
qp_study_id = str(st.query_params.get('study_id') or '').strip()
explicit_restore_sid = qp_study_id if (prev_fp is None and qp_study_id) else None

if explicit_restore_sid and snapshot_id is None:
    try:
        snapshot_id, nl_context = _ensure_authorized_snapshot()
    except duckdb.Error:
        st.error('系统繁忙，数据库写入冲突，请稍后重试。')
        st.stop()


def _sync_workspace_from_service(ws: dict) -> None:
    executions = ws.get('executions') or []
    parent_exec_ws = ws.get('parent_execution')
    st.session_state['nl_study_id'] = ws.get('study_id')
    st.session_state['nl_history'] = executions
    st.session_state['nl_parent_exec'] = parent_exec_ws
    st.session_state['nl_parent_reg'] = (parent_exec_ws or {}).get('e1')
    restored_sid = ws.get('study_id')
    if restored_sid:
        st.query_params['study_id'] = restored_sid
    elif 'study_id' in st.query_params:
        del st.query_params['study_id']


if prev_fp != dataset_fp:
    if prev_fp is not None and prev_study_id and prev_has_history:
        st.info(f'已切换数据集，已暂存研究 {prev_study_id} 的分析记录，切回原数据集可继续。')
    st.session_state['nl_fingerprint'] = dataset_fp
    for k in _NL_STATE_KEYS:
        st.session_state[k] = [] if k == 'nl_history' else None
    if snapshot_id is not None:
        try:
            ws_loaded = study_service.open_workspace(
                nl_session_id,
                snapshot_id=snapshot_id,
                dataset_key=dataset_fp,
                study_id=explicit_restore_sid,
            )
            _sync_workspace_from_service(ws_loaded)
        except (KeyError, PermissionError, ValueError) as exc:
            if explicit_restore_sid:
                st.warning(f'未能恢复研究记录：{exc}')
                if 'study_id' in st.query_params:
                    del st.query_params['study_id']
                ws_loaded = study_service.open_workspace(
                    nl_session_id,
                    snapshot_id=snapshot_id,
                    dataset_key=dataset_fp,
                )
                _sync_workspace_from_service(ws_loaded)
            else:
                st.warning(f'加载研究工作区失败：{exc}')
    elif prev_fp is not None and 'study_id' in st.query_params:
        del st.query_params['study_id']

nl_mode_choice = st.radio(
    '自然语言解析模式',
    ['离线规则预填（需确认）', '真实模型（环境变量配置）'],
    horizontal=True,
    key='nl_mode_choice',
)
nl_question = st.text_input(
    '输入研究问题或追问（先解析并确认差异后再执行）',
    placeholder='例如：制造业里，应收账款比营收涨得快的公司，第二年盈利能力更容易下降吗？',
    key='nl_question',
)

parent_exec = st.session_state.get('nl_parent_exec')
parent_reg = st.session_state.get('nl_parent_reg')
parent_plan_id = parent_reg['plan_id'] if parent_reg else (parent_exec['result']['id'] if parent_exec else None)
parent_result_id = parent_reg['result_id'] if parent_reg else (parent_exec['result']['id'] if parent_exec else None)
current_input_sig = (dataset_fp, nl_mode_choice, nl_question.strip(), parent_result_id)

col_parse, col_confirm, col_cancel, col_reset = st.columns(4)
parse_clicked = col_parse.button('解析问题', key='nl_parse_btn')
cancel_clicked = col_cancel.button('取消方案', key='nl_cancel_btn')
reset_clicked = col_reset.button('重置对话', key='nl_reset_btn')

def _parse_via_service(question_text: str) -> None:
    nonlocal_sid = snapshot_id
    nonlocal_ctx = nl_context
    if nonlocal_sid is None:
        nonlocal_sid, nonlocal_ctx = _ensure_authorized_snapshot()
    is_real_model = nl_mode_choice.startswith('真实模型')
    mode_code = 'model' if is_real_model else 'rule'
    backend = None
    if is_real_model:
        try:
            backend = ModelIntentBackend(LLMClient(LLMConfig.from_env()))
        except LLMServiceError as exc:
            st.session_state['nl_candidate'] = {
                'status': 'backend_error',
                'mode': 'model',
                'summary_zh': str(exc),
                'plan': None,
                'requires_confirmation': False,
                'validation': {'ok': False, 'status': 'backend_error'},
            }
            st.session_state['nl_candidate_sig'] = current_input_sig
            st.session_state['nl_candidate_meta'] = None
            return

    if is_real_model:
        with st.spinner('正在请模型解析问题，通常需要 10–30 秒…'):
            parsed_out = study_service.parse_question(
                nl_session_id,
                snapshot_id=nonlocal_sid,
                dataset_key=dataset_fp,
                context=nonlocal_ctx,
                question=question_text,
                mode=mode_code,
                backend=backend,
                study_id=st.session_state.get('nl_study_id'),
            )
    else:
        parsed_out = study_service.parse_question(
            nl_session_id,
            snapshot_id=nonlocal_sid,
            dataset_key=dataset_fp,
            context=nonlocal_ctx,
            question=question_text,
            mode=mode_code,
            backend=backend,
            study_id=st.session_state.get('nl_study_id'),
        )
    st.session_state['nl_candidate'] = parsed_out['candidate']
    st.session_state['nl_candidate_sig'] = current_input_sig
    st.session_state['nl_candidate_meta'] = {
        'operation_id': parsed_out['operation_id'],
        'candidate_digest': parsed_out['candidate_digest'],
        'expected_revision': parsed_out['expected_revision'],
        'question': str(question_text or '').strip(),
        'mode': mode_code,
    }


if reset_clicked:
    study_service.reset_workspace(nl_session_id, dataset_key=dataset_fp)
    for k in _NL_STATE_KEYS:
        st.session_state[k] = [] if k == 'nl_history' else None
    if 'study_id' in st.query_params:
        del st.query_params['study_id']
    parent_exec = None
    parent_reg = None
    parent_plan_id = None
    parent_result_id = None
elif cancel_clicked:
    if snapshot_id is not None:
        study_service.cancel_candidate(
            nl_session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_fp,
            study_id=st.session_state.get('nl_study_id'),
        )
    st.session_state['nl_candidate'] = None
    st.session_state['nl_candidate_sig'] = None
    st.session_state['nl_candidate_meta'] = None
elif parse_clicked:
    try:
        _parse_via_service(nl_question)
    except duckdb.Error:
        st.error('系统繁忙，数据库写入冲突，请稍后重试。')
elif st.session_state.get('nl_candidate') is not None and st.session_state.get('nl_candidate_sig') != current_input_sig:
    # Any edit to question, mode, dataset, or parent invalidates the stale UI candidate immediately.
    st.session_state['nl_candidate'] = None
    st.session_state['nl_candidate_sig'] = None
    st.session_state['nl_candidate_meta'] = None

candidate = st.session_state.get('nl_candidate')
cand_meta = st.session_state.get('nl_candidate_meta')
can_confirm = bool(
    isinstance(candidate, dict)
    and isinstance(cand_meta, dict)
    and st.session_state.get('nl_candidate_sig') == current_input_sig
    and candidate.get('status') in ('executable', 'executable_with_defaults')
    and (candidate.get('validation') or {}).get('ok') is True
)
confirm_clicked = col_confirm.button('确认并执行', disabled=not can_confirm, key='nl_confirm_btn')

if confirm_clicked and can_confirm and isinstance(cand_meta, dict):
    try:
        if snapshot_id is None:
            snapshot_id, nl_context = _ensure_authorized_snapshot()
        exec_res = study_service.confirm_and_execute(
            nl_session_id,
            snapshot_id=snapshot_id,
            dataset_key=dataset_fp,
            context=nl_context,
            candidate_digest=cand_meta['candidate_digest'],
            operation_id=cand_meta['operation_id'],
            expected_revision=cand_meta['expected_revision'],
            question=cand_meta['question'],
            mode=cand_meta['mode'],
            study_id=st.session_state.get('nl_study_id'),
        )
        st.session_state['nl_history'] = exec_res['executions']
        st.session_state['nl_study_id'] = exec_res['study_id']
        st.session_state['nl_parent_exec'] = exec_res['parent_execution']
        st.session_state['nl_parent_reg'] = (exec_res['parent_execution'] or {}).get('e1')
        st.session_state['nl_candidate'] = None
        st.session_state['nl_candidate_sig'] = None
        st.session_state['nl_candidate_meta'] = None
        st.session_state['r1_report_bundle'] = None
        st.query_params['session_id'] = nl_session_id
        st.query_params['study_id'] = exec_res['study_id']
        candidate = None
    except duckdb.Error:
        st.error('系统繁忙，数据库写入冲突，请稍后重试。')
    except (StaleCandidateError, ValueError, KeyError, PermissionError) as exc:
        st.error(f'无法执行方案：{exc}')

if isinstance(candidate, dict):
    c_status = candidate.get('status')
    c_mode = '真实模型' if candidate.get('mode') == 'model' else '离线规则预填'
    if c_status in ('executable', 'executable_with_defaults'):
        st.info(f"[{c_mode} · 待确认] {candidate['summary_zh']}")
        expl = candidate.get('explanation') or {}
        if expl.get('defaults_used'):
            st.write('默认口径说明：' + '；'.join(expl['defaults_used']))
        if candidate.get('diff'):
            st.write('追问条件变化（母样本保持不变：' + ('是' if candidate.get('same_universe') else '否，需重建样本') + '）')
            st.dataframe(
                [{'字段': d['field'], '原值': str(d['old']), '新值': str(d['new'])} for d in candidate['diff']],
                hide_index=True,
            )
        st.json(candidate['plan'])
    elif c_status == 'clarify':
        clar = candidate.get('clarification') or {}
        st.warning(f"[{c_mode} · 需澄清] {clar.get('question') or candidate.get('summary_zh')}")
        opts = clar.get('options') or []
        if opts:
            st.write('请直接点击下方可选方向继续，或在输入框补充说明后再次点击“解析问题”：')
            opt_cols = st.columns(len(opts))
            for opt_idx, (opt_col, opt_text) in enumerate(zip(opt_cols, opts)):
                if opt_col.button(opt_text, key=f'nl_clarify_opt_{opt_idx}'):
                    try:
                        _parse_via_service(opt_text)
                        st.rerun()
                    except duckdb.Error:
                        st.error('系统繁忙，数据库写入冲突，请稍后重试。')
    elif c_status == 'missing_data':
        st.warning(f"[{c_mode} · 数据覆盖不足] {candidate.get('summary_zh')}")
    elif c_status == 'rejected':
        st.error(f"[{c_mode} · 未执行] {candidate.get('summary_zh')}")
    elif c_status in ('invalid_plan', 'backend_error'):
        st.error(f"[{c_mode} · 解析暂不可用] 模型返回格式有误或服务暂不可用，请重试，或切换到『离线规则预填』继续。")
        with st.expander('查看技术详情'):
            st.write(candidate.get('summary_zh') or '')
            if candidate.get('error_detail'):
                st.write(candidate['error_detail'])
            errs = (candidate.get('validation') or {}).get('errors')
            if errs:
                st.json(errs)

nl_history = st.session_state.get('nl_history') or []
if nl_history:
    st.markdown('#### 已确认执行的自然语言分析结果')
    display_runs = nl_history[-2:] if len(nl_history) >= 2 else [nl_history[-1]]
    cols = st.columns(len(display_runs))
    for idx, (col, exec_item) in enumerate(zip(cols, display_runs)):
        res_obj = exec_item['result']
        plan_obj = exec_item['plan']
        task_name = str(plan_obj.get('task') or 'compare')
        run_mode_label = '真实模型' if exec_item.get('mode') == 'model' else '离线规则'
        exec_no = len(nl_history) - len(display_runs) + idx + 1
        with col:
            if task_name == 'compare':
                gb = plan_obj['group_by']
                st.write(f"**第 {exec_no} 次执行**（{run_mode_label} · {gb['op']} {gb['threshold_pp']}）")
                if plan_obj.get('summary') == 'mean_diff':
                    for label, grp in zip(['观察组', '对照组'], res_obj['groups']):
                        if grp['n'] and grp.get('mean_change') is not None:
                            st.write(f"{label}平均变化：{grp['mean_change']:+.2f} 个百分点（{grp['n']} 家）")
                        else:
                            st.write(f"{label}：无样本")
                    if exec_item.get('group_diff_pp') is not None:
                        st.write(f"组间均值差：{exec_item['group_diff_pp']:+.2f} 个百分点")
                else:
                    ev_zh = '上升' if (plan_obj.get('outcome') or {}).get('event') == 'increase' else '下降'
                    for label, grp in zip(['观察组', '对照组'], res_obj['groups']):
                        cnt = grp.get('event_count', grp.get('down', 0))
                        val_text = f"{cnt}/{grp['n']}（{grp['rate']:.1%}）" if grp['n'] else '无样本'
                        st.write(f"{label}{ev_zh}：{val_text}")
                    if exec_item.get('group_diff_pp') is not None:
                        st.write(f"组间差：{exec_item['group_diff_pp']:.2f} 个百分点")
            elif task_name == 'screen':
                conds = plan_obj.get('conditions') or []
                if conds:
                    cond_desc = ' 且 '.join(f"{c['metric']} {c['op']} {c['threshold']}" for c in conds)
                else:
                    gb = plan_obj.get('group_by') or {}
                    cond_desc = f"{gb.get('metric')} {gb.get('op')} {gb.get('threshold_pp')}"
                st.write(f"**第 {exec_no} 次执行**（{run_mode_label} · 条件筛选：{cond_desc}）")
                matched_n = (res_obj.get('groups') or [{}])[0].get('n', 0)
                st.write(f"命中企业数：{matched_n}/{len(res_obj.get('records') or [])}")
            elif task_name == 'company_lookup':
                comp_code = plan_obj.get('company_code')
                yrs_disp = plan_obj.get('years') or [plan_obj.get('year')]
                st.write(f"**第 {exec_no} 次执行**（{run_mode_label} · 单公司查询 `{comp_code}` · {yrs_disp}）")
                recs_cl = res_obj.get('records') or []
                metrics_map = recs_cl[0].get('metrics') if recs_cl and isinstance(recs_cl[0], dict) else {}
                if isinstance(metrics_map, dict):
                    for m_id, m_obj in metrics_map.items():
                        pts = [
                            f"{pt['year']}年={pt['value']}" if pt.get('available') else f"{pt['year']}年=缺失({pt.get('reason')})"
                            for pt in (m_obj.get('series') or [])
                        ]
                        st.write(f"- {m_obj.get('zh_name') or m_id}：" + ('；'.join(pts) or '无数据'))
            elif task_name == 'peer_compare':
                g0 = (res_obj.get('groups') or [{}])[0]
                st.write(f"**第 {exec_no} 次执行**（{run_mode_label} · 同业对比 `{plan_obj.get('company_code')}` · `{plan_obj.get('metric')}`）")
                if g0.get('target_available'):
                    st.write(f"排名：第 {g0.get('rank')}/{g0.get('n')} 名 · 分位：{g0.get('percentile'):.2f}% · 行业中位数：{g0.get('median')}")
                else:
                    st.write(f"目标企业缺失，有效同业样本 {g0.get('n', 0)} 家")
                if int(g0.get('n') or 0) < 10:
                    st.caption('提示：同业有效样本少于 10 家，分位结果稳定性有限。')
            elif task_name == 'dupont':
                r0 = (res_obj.get('records') or [{}])[0]
                st.write(f"**第 {exec_no} 次执行**（{run_mode_label} · 杜邦分解 `{plan_obj.get('company_code')}` · {plan_obj.get('base_year')}→{plan_obj.get('year')}）")
                if (res_obj.get('groups') or [{}])[0].get('available'):
                    st.write(f"ΔROE：{r0.get('delta_roe_pp')} pp · 主导因素：{', '.join(r0.get('dominant_factors') or [])} · 恒等式：{'精确成立' if r0.get('identity_exact') else '未通过'}")
                else:
                    st.write('杜邦分解数据不可用。')
            else:
                st.write(f"**第 {exec_no} 次执行**（{run_mode_label} · {task_name}）")

            st.caption(f"自然语言结果编号 {res_obj['id']} · 母样本摘要 {exec_item['universe_digest']}")
            e1_info = exec_item.get('e1') or {}
            if e1_info.get('result_id'):
                st.caption(
                    f"E1 持久化编号 {e1_info['result_id']} · 研究 {e1_info['study_id']} · "
                    f"方案 {e1_info['plan_id']} · 快照 {exec_item.get('snapshot_id') or snapshot_id}"
                )
            st.download_button(
                '下载自然语言计算记录',
                json.dumps(res_obj, ensure_ascii=False, indent=2),
                f"nl_{res_obj['id']}.json",
                key=f"nl_dl_{len(nl_history)}_{idx}_{res_obj['id']}",
            )
            if task_name != 'compare' or plan_obj.get('summary') != 'event_rate':
                st.caption('0.1 离线 replay 适用于标准分组比较；扩展 DSL 及完整导出包复算请使用 python -m finance_lab.replay。')
            if task_name == 'compare' and any(
                int(grp.get('n') or 0) <= 2 for grp in (res_obj.get('groups') or [])
            ):
                st.warning('提示：任一组样本量 <= 2，比例差异不具统计意义。')
            global_idx = len(nl_history) - len(display_runs) + idx
            prev_obs_map = {}
            if global_idx > 0 and task_name == 'compare':
                prev_recs = nl_history[global_idx - 1]['result'].get('records') or []
                prev_obs_map = {r['code']: bool(r.get('observed')) for r in prev_recs}
            records = res_obj.get('records') or []
            if records and task_name in ('compare', 'screen', 'peer_compare'):
                with st.expander(f'查看逐家公司明细（{len(records)} 家）', expanded=(idx == len(display_runs) - 1)):
                    table_rows = []
                    for rec in records:
                        code = rec.get('code')
                        obs_flag = bool(rec.get('observed'))
                        if task_name == 'peer_compare':
                            table_rows.append(
                                {
                                    '排名': rec.get('rank'),
                                    '代码': code,
                                    '企业': rec.get('name'),
                                    '指标值': rec.get('metric_value'),
                                    '目标企业': '是' if rec.get('is_target') else '否',
                                }
                            )
                            continue
                        if not prev_obs_map:
                            move_status = '首轮'
                        elif code in prev_obs_map and prev_obs_map[code] != obs_flag:
                            move_status = '换组'
                        else:
                            move_status = '维持'
                        metric_val = rec['gap_pp'] if 'gap_pp' in rec else rec.get('metric_value')
                        now_val = rec['roa_pct'] if 'roa_pct' in rec else rec.get('outcome_pct')
                        next_val = rec['next_roa_pct'] if 'next_roa_pct' in rec else rec.get('next_outcome_pct')
                        hit_val = rec['down'] if 'down' in rec else rec.get('event_hit')
                        table_rows.append(
                            {
                                '代码': code,
                                '企业': rec.get('name'),
                                '分组指标': metric_val,
                                '基准年指标 (%)': now_val,
                                '次年指标 (%)': next_val,
                                '事件命中': '是' if hit_val else '否',
                                '分组': '观察组' if obs_flag else '对照组',
                                '状态': move_status,
                            }
                        )
                    st.dataframe(table_rows, hide_index=True)
    latest_exec = nl_history[-1]
    if latest_exec.get('moved_companies'):
        moved_names = [m['name'] for m in latest_exec['moved_companies']]
        st.write('自然语言追问换组企业：' + '、'.join(moved_names))
    elif len(nl_history) >= 2:
        st.write('自然语言追问换组企业：无')

# --- A4 自动稳健性检查与研究助手（与用户追问严格隔离） ---
st.divider()
st.subheader('自动稳健性检查与研究助手（A4）')
active_study_id = st.session_state.get('nl_study_id')
if active_study_id and nl_history and snapshot_id is not None:
    col_mc, col_ag = st.columns(2)
    with col_mc:
        if st.button('运行必跑稳健性检查', key='a4_run_mandatory_btn'):
            try:
                mc_res = study_service.run_mandatory_checks(
                    nl_session_id,
                    study_id=active_study_id,
                    snapshot_id=snapshot_id,
                    dataset_key=dataset_fp,
                    context=nl_context,
                )
                st.session_state['a4_last_mandatory'] = mc_res
                st.session_state['r1_report_bundle'] = None
                st.rerun()
            except (ValueError, KeyError, PermissionError, duckdb.Error) as exc:
                st.error(f'运行必跑检查失败：{exc}')
    with col_ag:
        enable_model_exp = st.checkbox('启用模型受控探索（需配置模型密钥，否则自动降级）', value=False, key='a4_enable_model_exp')
        max_exp_rounds = st.slider('最多探索轮次', min_value=1, max_value=3, value=2, key='a4_max_extra_rounds')
        if st.button('启动研究助手（必跑检查 + 受控探索）', key='a4_run_agent_btn'):
            try:
                with st.status('正在运行研究助手...', expanded=True) as status_box:
                    def _on_agent_step(msg: str) -> None:
                        status_box.write(msg)

                    agent_res = study_service.run_research_agent(
                        nl_session_id,
                        study_id=active_study_id,
                        snapshot_id=snapshot_id,
                        dataset_key=dataset_fp,
                        context=nl_context,
                        max_extra_rounds=max_exp_rounds,
                        enable_model_exploration=enable_model_exp,
                        on_step=_on_agent_step,
                    )
                    status_box.update(label='研究助手执行完成', state='complete', expanded=False)
                st.session_state['a4_last_agent_run'] = agent_res
                st.session_state['r1_report_bundle'] = None
                st.rerun()
            except (ValueError, KeyError, PermissionError, duckdb.Error) as exc:
                st.error(f'研究助手执行失败：{exc}')

    try:
        persisted_mc_runs = study_service.list_mandatory_checks(nl_session_id, study_id=active_study_id)
    except (KeyError, PermissionError, duckdb.Error):
        persisted_mc_runs = []
    if persisted_mc_runs:
        st.markdown('**必跑稳健性检查清单（按规则自动执行）**')
        for mrun in persisted_mc_runs:
            st.caption(
                f"批次 {mrun.get('batch_no', 1)} · 对应结果 `{mrun.get('primary_result_id')}` · "
                f"完成 {mrun.get('completed_count', 0)} · 跳过 {mrun.get('skipped_count', 0)} · 失败 {mrun.get('failed_count', 0)}"
            )
            for chk in mrun.get('checks') or []:
                out_txt = f" -> `{chk['result_id']}`" if chk.get('result_id') else ''
                st.write(f"- `{chk.get('check_id')}` [{chk.get('status')}{out_txt}]：{chk.get('summary_zh') or chk.get('reason')}")

    try:
        latest_agent = study_service.get_latest_agent_run(nl_session_id, study_id=active_study_id)
    except (KeyError, PermissionError, duckdb.Error):
        latest_agent = None
    if latest_agent:
        st.markdown('**研究助手探索与证据分类**')
        if latest_agent.get('degraded_mode'):
            st.warning(latest_agent.get('stop_explanation') or '模型不可用，已降级保留必跑检查结果。')
        else:
            st.info(
                f"运行模式：`{latest_agent.get('run_mode')}` · 停止原因：`{latest_agent.get('stop_reason')}` · "
                f"{latest_agent.get('stop_explanation') or ''}"
            )
        b_info = latest_agent.get('budget') or {}
        if b_info:
            st.caption(f"工具预算消耗：{b_info.get('used_calls', 0)} / {b_info.get('max_calls', 0)}")
        for b_key, b_title in (
            ('supporting_evidence', '支持性一致性检查'),
            ('contrary_evidence', '敏感性或反证检查'),
            ('alternative_perspective_evidence', '替代视角检查'),
            ('inconclusive_evidence', '结论未定 / 不可估计检查'),
        ):
            ev_list = latest_agent.get(b_key) or []
            if ev_list:
                st.write(f"**{b_title}**（{len(ev_list)} 项）")
                for ev in ev_list:
                    st.write(f"- {ev.get('summary_zh') or ev.get('conclusion_zh') or ev.get('result_id')}")
else:
    st.caption('确认并执行一次自然语言分析后，可在此运行必跑稳健性检查或启动受控研究助手。')

with st.expander('按 E1 结果编号追溯（授权范围内）'):
    study_caption = f" · 当前研究：{st.session_state['nl_study_id']}" if st.session_state.get('nl_study_id') else ''
    st.caption(f'当前会话：{nl_session_id}{study_caption}')
    trace_rid = st.text_input('输入 E1 结果编号（如 RS_...）', key='e1_trace_result_id').strip()
    if st.button('追溯结果记录', key='e1_trace_btn') and trace_rid:
        try:
            traced = study_service.trace_result(nl_session_id, result_id=trace_rid)
            st.session_state['e1_trace_payload'] = traced
            st.session_state['e1_trace_error'] = None
        except (KeyError, PermissionError, ValueError) as exc:
            st.session_state['e1_trace_payload'] = None
            st.session_state['e1_trace_error'] = str(exc)
    if st.session_state.get('e1_trace_error'):
        st.error(f"追溯失败：{st.session_state['e1_trace_error']}")
    elif st.session_state.get('e1_trace_payload'):
        tr = st.session_state['e1_trace_payload']
        st.write(f"结果 {tr['result_id']} · 研究 {tr['study_id']} · 快照 {tr['snapshot_id']}")
        tr_summary = tr.get('summary') or {}
        tr_groups = tr_summary.get('groups') or []
        if tr_groups:
            grp_parts = []
            for lbl, grp in zip(['观察组', '对照组'], tr_groups):
                cnt = grp.get('event_count', grp.get('down', 0))
                if grp.get('n'):
                    rate = grp.get('rate')
                    grp_parts.append(f"{lbl} {cnt}/{grp['n']}（{rate:.1%}）" if rate is not None else f"{lbl} {grp['n']} 家")
                else:
                    grp_parts.append(f"{lbl} 无样本")
            diff_pp = tr_summary.get('group_diff_pp')
            if diff_pp is not None:
                grp_parts.append(f"组间差 {diff_pp:+.2f} 个百分点")
            st.write(' · '.join(grp_parts))
        st.json(tr['params'])
        st.dataframe(tr['members'], hide_index=True)
        if st.button('重新生成该研究的复算包', key='e1_trace_regen_btn'):
            try:
                regen_bundle = study_service.export_study(
                    nl_session_id,
                    study_id=tr['study_id'],
                )
                st.session_state['e1_trace_bundle'] = {
                    'result_id': tr['result_id'],
                    'study_id': tr['study_id'],
                    'report_md': regen_bundle['report_md'],
                    'zip_bytes': regen_bundle['zip_bytes'],
                }
            except (ValueError, KeyError, PermissionError, duckdb.Error) as exc:
                st.error(f'重新生成复算包失败：{exc}')
        regen_cached = st.session_state.get('e1_trace_bundle')
        if isinstance(regen_cached, dict) and regen_cached.get('study_id') == tr['study_id']:
            c_md, c_zip = st.columns(2)
            c_md.download_button(
                '下载追溯研究报告 (report.md)',
                regen_cached['report_md'],
                file_name=f"report_{tr['study_id']}.md",
                key='e1_trace_dl_md',
            )
            c_zip.download_button(
                '下载追溯复算包 (.zip)',
                regen_cached['zip_bytes'],
                file_name=f"bundle_{tr['study_id']}.zip",
                mime='application/zip',
                key='e1_trace_dl_zip',
            )

# --- R1 可复算研究报告与导出包区 ---
st.divider()
st.subheader('可复算研究报告与导出包（R1）')
active_study_id = st.session_state.get('nl_study_id')
if active_study_id and nl_history:
    try:
        current_export_sig = study_service.get_export_signature(nl_session_id, study_id=active_study_id)
    except (KeyError, PermissionError, duckdb.Error):
        current_export_sig = ()
    if st.button('生成可复算研究报告与导出包', key='r1_generate_btn'):
        try:
            bundle = study_service.export_study(
                nl_session_id,
                study_id=active_study_id,
                raw_csv_blob=blob if sample != 'upload' else None,
                raw_metadata=metadata if sample != 'upload' else None,
            )
            st.session_state['r1_report_bundle'] = {
                'study_id': active_study_id,
                'result_ids': bundle['result_ids'],
                'export_sig': bundle.get('export_sig', current_export_sig),
                'report_md': bundle['report_md'],
                'manifest': bundle['manifest'],
                'provenance': bundle['provenance'],
                'zip_bytes': bundle['zip_bytes'],
            }
        except (ValueError, KeyError, PermissionError, duckdb.Error) as exc:
            st.error(f'生成报告失败：{exc}')
    r1_cached = st.session_state.get('r1_report_bundle')
    is_fresh_bundle = (
        isinstance(r1_cached, dict)
        and r1_cached.get('study_id') == active_study_id
        and r1_cached.get('export_sig') == current_export_sig
    )
    if not is_fresh_bundle and r1_cached is not None:
        st.session_state['r1_report_bundle'] = None
        r1_cached = None
    if is_fresh_bundle:
        shareable_flag = bool((r1_cached.get('manifest') or {}).get('data_packaging', {}).get('shareable'))
        st.caption(
            f"研究 {active_study_id} · 快照 {r1_cached['manifest']['snapshot_id']} · "
            + (
                '可分享复算包（含 dataset.csv）'
                if shareable_flag
                else '仅本地复算包（不含私有 CSV，但第 6 节与 provenance.json 含逐企业原值，仅供本地使用；离线复算需附 --csv）'
            )
        )
        col_md, col_zip = st.columns(2)
        col_md.download_button(
            '下载研究报告 (report.md)',
            r1_cached['report_md'],
            file_name=f'report_{active_study_id}.md',
            key='r1_dl_md',
        )
        col_zip.download_button(
            '下载完整复算包 (.zip)',
            r1_cached['zip_bytes'],
            file_name=f'bundle_{active_study_id}.zip',
            mime='application/zip',
            key='r1_dl_zip',
        )
        with st.expander('预览核验报告与逐企业原文页码溯源'):
            st.markdown(r1_cached['report_md'])
            st.json(r1_cached['provenance'])
    elif len(nl_history) >= 2:
        st.info('研究结果已更新，请重新点击“生成可复算研究报告与导出包”获取包含最新结果的报告与 ZIP。')
else:
    st.caption('确认并执行一次自然语言分析后，可在此生成并下载完整的可复算研究报告与导出包。')

st.divider()
st.caption('本工具仅用于财报指标筛选与描述性对比，不构成投资建议。')
