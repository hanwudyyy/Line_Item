import { useEffect, useMemo, useState } from 'react';
import { useCatalog } from '../lib/catalog';
import type { ModelConfigStatus } from '../types';
import { Badge, Tabs } from './ui';

type HelpTab = 'guide' | 'metrics' | 'data';

export function HelpDrawer({
  open,
  onClose,
  initialTab = 'guide',
  modelConfig,
}: {
  open: boolean;
  onClose: () => void;
  initialTab?: HelpTab;
  modelConfig?: ModelConfigStatus | null;
}) {
  const cat = useCatalog();
  const [tab, setTab] = useState<HelpTab>(initialTab);
  const [q, setQ] = useState('');
  useEffect(() => {
    if (open) setTab(initialTab);
  }, [open, initialTab]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    if (open) window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  const groups = useMemo(() => {
    const list = (cat.catalog?.metrics || []).filter(
      (m) => !q.trim() || m.zh_name.includes(q.trim()) || m.metric_id.includes(q.trim().toLowerCase()),
    );
    const by = new Map<string, typeof list>();
    for (const m of list) by.set(m.category || '其他', [...(by.get(m.category || '其他') || []), m]);
    return [...by.entries()];
  }, [cat.catalog, q]);

  if (!open) return null;
  const c = cat.catalog;
  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" role="dialog" aria-modal="true" aria-label="帮助" onClick={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <h2>帮助</h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="关闭">
            ×
          </button>
        </header>
        <Tabs<HelpTab>
          value={tab}
          onChange={setTab}
          tabs={[
            { id: 'guide', label: '怎么用' },
            { id: 'metrics', label: '指标词典' },
            { id: 'data', label: '数据与边界' },
          ]}
        />
        <div className="drawer-body">
          {tab === 'guide' && (
            <div className="prose">
              <h3>它解决什么问题</h3>
              <p>
                研究财报时，常见的问题是“我想看的东西要手工整理很多表”“算出来的数别人没法核对”。这个工具把常见的财报分析（同业排名、条件筛选、杜邦分解、分组比较、单公司趋势、利润与费用拆解）做成标准方法，你只需用中文提问；也可以让它像研究员一样拆解问题、补齐参照，再给出逐条核对过的结论。
              </p>
              <h3>一次研究怎么走</h3>
              <ol>
                <li>
                  <b>提问</b>：写清年份、公司、指标会更准确，例如“2025 年特斯拉的毛利率在同业中排第几”。美股公司可以用中文名、英文名或股票代码。
                </li>
                <li>
                  <b>核对方案</b>：系统把问题翻译成方案。标为<Badge tone="amber">系统默认</Badge>的项是你没说、系统替你补的，务必看一眼。
                </li>
                <li>
                  <b>确认后计算</b>：所有数字由程序按精确分数计算，模型不参与算数。
                </li>
                <li>
                  <b>追问</b>：直接说要改的地方（“换成2022年”“把阈值改成10个百分点”），系统会只改这一处，并告诉你哪些公司因此换了组。
                </li>
                <li>
                  <b>稳健性检查</b>：一键换几种口径重算，判断结论是否依赖某个特定选择。
                </li>
                <li>
                  <b>导出</b>：报告和复算包可以分享，对方能离线重算并逐项核对。
                </li>
              </ol>
              <h3>快速回答和深入研究</h3>
              <ul>
                <li>
                  <b>快速回答</b>：把问题解析成一个计算方案，确认后直接给出结果，适合目标明确的问题。
                </li>
                <li>
                  <b>深入研究</b>：先把问题拆成几个子问题并列出要做的分析（每步写明理由），确认后执行；结果只有一个年份时会自动补往年和同业参照，模型还会审视结果、提议追加分析。最后给出结论：
                  <b>事实</b>的每个数字都与计算结果逐项核对，<Badge tone="blue">解读</Badge>只能基于已核对的事实，再附一段“大白话”和一句话总结。勾选“自动研究”则在预算内不再逐步确认。
                </li>
              </ul>
              <h3>如何核对年报原文</h3>
              <p>
                选择美股汽车整车行业，在深入研究中问“特斯拉和福特汽车2025年毛利率谁更高”。展开年报原文，核对报告期、合并指标和分部解释，再点击链接查看 SEC 原文。
                目前收录两家公司 2024、2025 财年的精选短摘，未覆盖的公司和年份不会引用其他报告。
              </p>
              <h3>数据从哪里来</h3>
              <ul>
                <li>美股：SEC EDGAR 的 10-K 年报原始披露值，按行业（SIC）导入，每个数字都能查到科目和申报编号。</li>
                <li>A 股：可以输入股票代码组成“自选组合”，数据来自东方财富数据中心的年报三大表；另有内置的 A 股对照样本。</li>
                <li>在数据集下拉框选“导入或管理数据集”，可以导入新数据、查看每个数据集占用的空间（样本和原始缓存），也可以删除不用的数据集。</li>
              </ul>
              <h3>内置规则和 AI 模型</h3>
              <p>
                内置规则离线运行、速度快，适合常见问法；AI 模型能理解更自由的表达，需要配置模型（当前：
                {(modelConfig?.configured ? `${modelConfig.source === 'custom' ? '自定义模型' : '环境变量'} · ${modelConfig.model}` : c?.model.configured ? c.model.model : '未配置')}
                ）。两种方式产生的方案都要经过同一套程序校验，并由你确认。
              </p>
              <h3>读结果时注意</h3>
              <ul>
                <li>分组比较说明的是“相关”，不是“因果”。</li>
                <li>p 值只作参考：样本是一个行业的全部上市公司，不是随机抽样。</li>
                <li>样本很少时（少于 5 家或 10 家）页面会提示，结论要更谨慎。</li>
              </ul>
            </div>
          )}
          {tab === 'metrics' && (
            <div>
              <input
                className="text-input"
                placeholder="搜索指标，例如 毛利率、ROE"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                aria-label="搜索指标"
              />
              <p className="muted small">
                共 {c?.metrics.length || 0} 个计算指标，当前数据集可用 {c?.metrics.filter((m) => m.available).length || 0} 个。
              </p>
              {groups.map(([g, list]) => (
                <div key={g} className="glossary-group">
                  <h3>{g}</h3>
                  {list.map((m) => (
                    <div key={m.metric_id} className={`glossary-item ${m.available ? '' : 'na'}`}>
                      <div className="gi-head">
                        <b>{m.zh_name}</b>
                        {m.applicable === false ? (
                          <Badge tone="gray">不适用于本行业</Badge>
                        ) : (
                          !m.available && <Badge tone="gray">当前数据集不可用</Badge>
                        )}
                        {m.direction === 'lower_better' && <span className="muted small">越低越好</span>}
                        {m.direction === 'higher_better' && <span className="muted small">越高越好</span>}
                      </div>
                      <div className="gi-formula">{cat.prettyFormula(m.formula)}</div>
                      {m.applicable === false && m.not_applicable_reason && (
                        <div className="muted small">{m.not_applicable_reason}</div>
                      )}
                      {m.applicable !== false && !m.available && m.missing_fields.length > 0 && (
                        <div className="muted small">缺少：{m.missing_fields.map((f) => c?.fields?.[f] || f).join('、')}</div>
                      )}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          )}
          {tab === 'data' && c && (
            <div className="prose">
              <h3>{c.title}</h3>
              <p>{c.description}</p>
              <dl className="id-grid">
                <dt>公司</dt>
                <dd>{c.coverage.company_count} 家</dd>
                <dt>年度</dt>
                <dd>{c.coverage.years.join('、')}</dd>
                <dt>行业</dt>
                <dd>{c.coverage.industries.join('、')}</dd>
                <dt>分类标准</dt>
                <dd>{c.coverage.industry_standard === 'user_selection' ? '自选组合（不按行业分类）' : c.coverage.industry_standard || '—'}</dd>
                <dt>报表口径</dt>
                <dd>
                  {c.coverage.scope}报表，单位{c.coverage.unit}
                </dd>
                <dt>数据来源</dt>
                <dd>{c.coverage.source_summary}</dd>
              </dl>
              {c.selection && (
                <>
                  <h3>选样过程</h3>
                  {c.selection.available ? (
                    <>
                      <table className="funnel-table">
                        <tbody>
                          <tr>
                            <td>初始</td>
                            <td>{c.selection.initial_zh}</td>
                            <td className="num">{c.selection.initial}</td>
                          </tr>
                          {(c.selection.stages || []).map((st) => (
                            <tr key={st.code}>
                              <td>排除</td>
                              <td>{st.zh}</td>
                              <td className="num">−{st.excluded}（余 {st.count_out}）</td>
                            </tr>
                          ))}
                          <tr className="funnel-final">
                            <td>入选</td>
                            <td>最终进入样本</td>
                            <td className="num">{c.selection.final}</td>
                          </tr>
                        </tbody>
                      </table>
                      <p className="muted small">{c.selection.reconciled ? '各层人数已对账：初始 − 各层排除 = 入选。' : '注意：各层人数未能对账。'}</p>
                    </>
                  ) : null}
                  <ul className="small">
                    {c.selection.notes.map((n) => (
                      <li key={n}>{n}</li>
                    ))}
                  </ul>
                </>
              )}
              <h3>公司名单</h3>
              <p className="small">
                {c.companies.map((co) => `${co.name}${co.sub_industry ? `（${co.sub_industry}）` : ''}`).join('、')}
              </p>
              <h3>能力边界</h3>
              <ul>
                {c.boundaries.map((b) => (
                  <li key={b}>{b}</li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
