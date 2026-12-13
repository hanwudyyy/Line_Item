import json
import streamlit as st
from finance_lab.core import DEMO, run

st.set_page_config(page_title='财报研究助手 · 复算实验')
st.title('应收增速与次年盈利能力')
st.caption('离线测试 · 六家虚构制造业企业 · 基准年 2023 · 金额单位为万元')
st.write('应收账款增速高于营收增速的公司，次年总资产收益率更容易下降吗？')
blob = DEMO.read_bytes()
base = run(blob)
cut = st.number_input('新门槛（增速差至少达到多少个百分点）', value=10, step=1)
new = run(blob, op='ge', threshold_pp=cut)
for col, title, r in zip(st.columns(2), ['原条件 · 大于 0', f'新条件 · 至少 {cut}'], [base, new]):
    with col:
        st.subheader(title)
        for label, g in zip(['观察组','对照组'],r['groups']):
            value = f"{g['down']}/{g['n']}（{g['rate']:.1%}）" if g['n'] else '无样本'
            st.write(label+'下降比例　'+value)
        st.caption('结果编号 '+r['id'])
        st.download_button('下载该次计算记录',json.dumps(r,ensure_ascii=False,indent=2),r['id']+'.json',key=title)
moved = [a['name'] for a,b in zip(base['records'],new['records']) if a['observed']!=b['observed']]
st.write('换组企业　'+('、'.join(moved) or '无'))
st.dataframe([{'企业':r['name'],'增速差（百分点）':r['gap_pp'],'2023 ROA (%)':r['roa_pct'],
               '2024 ROA (%)':r['next_roa_pct'],'新分组':'观察组' if r['observed'] else '对照组'}
              for r in new['records']],hide_index=True)
st.caption('ROA = 净利润 ÷ 年初与年末总资产的平均值。样本用于验证算法，不能推断行业规律。')
with st.expander('核对三年原始数据'):
    import pandas as pd
    st.dataframe(pd.read_csv(DEMO,dtype={'code':str}).rename(columns=dict(code='代码',name='企业',industry='行业',year='年度',ar='应收账款',revenue='营业收入',assets='总资产',profit='净利润')),hide_index=True)
