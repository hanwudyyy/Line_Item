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
                研究财报时，常见的问题是“我想看的东西要手工整理很多表”“算出来的数别人没法核对”。这个工具把常见的财报分析（同业排名、条件筛选、杜邦分解、分组比较、单公司趋势）做成标准方法，你只需用中文提问。
              </p>
              <h3>一次研究怎么走</h3>
              <ol>
                <li>
                  <b>提问</b>：写清年份、公司、指标会更准确，例如“2024 年贵州茅台的毛利率在同业中排第几”。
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
              <h3>规则解析和模型解析</h3>
              <p>
                规则解析离线运行、速度快，适合常见问法；模型解析能理解更自由的表达，需要配置模型（当前：
                {(modelConfig?.configured ? `${modelConfig.source === 'custom' ? '会话自定义' : '环境变量'} · ${modelConfig.model}` : c?.model.configured ? c.model.model : '未配置')}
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
                        {!m.available && <Badge tone="gray">当前数据集不可用</Badge>}
                      </div>
                      <div className="gi-formula">{cat.prettyFormula(m.formula)}</div>
                      {!m.available && m.missing_fields.length > 0 && (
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
                <dd>{c.coverage.industry_standard}</dd>
                <dt>报表口径</dt>
                <dd>
                  {c.coverage.scope}报表，单位{c.coverage.unit}
                </dd>
                <dt>数据来源</dt>
                <dd>{c.coverage.source_summary}</dd>
              </dl>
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
