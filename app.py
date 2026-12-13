import io
import json
from decimal import InvalidOperation

import pandas as pd
import streamlit as st

from finance_lab.core import FIELDS, run
from finance_lab.import_csv import validate_metadata
from finance_lab.samples import SAMPLES, load_sample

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
            st.write('上传 UTF-8 CSV 和配套 JSON。列名与格式可参照 README 中的样例。')
            st.stop()
        blob = csv_file.getvalue()
        metadata = validate_metadata(json.loads(metadata_file.getvalue()))
        raw = pd.read_csv(io.BytesIO(blob), dtype=str, keep_default_na=False)
        if list(raw.columns) != FIELDS or raw.empty:
            raise ValueError('CSV 为空或列名与样例不一致')
        years = sorted({int(value) for value in raw['year']})
        adjacent = [value for value in years if value - 1 in years and value + 1 in years]
        if not adjacent:
            raise ValueError('至少需要连续三个年度的数据')
        year = st.selectbox('基准年', adjacent, index=len(adjacent) - 1)
        industries = sorted(set(raw.loc[raw['year'].astype(int).eq(year), 'industry'].str.strip()) - {''})
        if not industries:
            raise ValueError('基准年缺行业标签')
        industry = st.selectbox('行业或样本标签', industries)
    else:
        blob, industry, metadata = load_sample(sample)
        raw = pd.read_csv(io.BytesIO(blob), dtype=str, keep_default_na=False)
    base = run(blob, year=year, industry=industry)
except (ValueError, TypeError, KeyError, InvalidOperation, pd.errors.ParserError) as exc:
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
if new['excluded']:
    with st.expander(f"查看排除的 {len(new['excluded'])} 家公司"):
        st.write(new['excluded'])
with st.expander('核对三年原始数据'):
    labels = dict(code='代码', name='企业', industry='行业', year='年度',
                  ar='应收账款', revenue='营业收入', assets='总资产', profit='净利润')
    st.dataframe(raw.rename(columns=labels), hide_index=True)
    for report in metadata['reports'] if sample == 'annual' else []:
        st.write(f"{report['name']} · {report['annual_report']} 年报 · "
                 f"资产负债表第 {report['balance_pages']} 页 · 利润表第 {report['income_pages']} 页")
        st.link_button(f"查看 {report['name']} {report['annual_report']} 年报", report['url'])
