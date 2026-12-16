import type { ReactNode } from 'react';
import { useCatalog } from '../../lib/catalog';
import { EVENT_ZH, OP_ZH, fmtPct, fmtSigned, isMoneyUnit, isNum, unitSuffix } from '../../lib/format';
import type { ViewId, ViewSpec } from '../../lib/views';
import type { Dict, ResearchConclusion, ResearchResult } from '../../types';
import { GroupBars, LineChart, MultiLine, PairedBars, RankStrip, Waterfall } from '../charts';
import { Disclosure } from '../ui';
import { moneyScale, unitLabel } from './LookupResult';

/*
 * 阶段 1：研究步骤的图表。
 * 组件按“操作结果的形状”选择，不按任务类型；每个组件只读取 ResearchResult.output
 * （程序算好的精确结果），展示方案里没有任何数值。
 */

type OpProps = { out: Dict; spec: ViewSpec };

/** 精确值对象 {value, fraction} → 数字；缺失为 null。 */
function n(x: unknown): number | null {
  if (x == null) return null;
  if (typeof x === 'number') return Number.isFinite(x) ? x : null;
  if (typeof x === 'object' && 'value' in (x as Dict)) return n((x as Dict).value);
  if (typeof x === 'string') {
    const [a, b] = x.split('/');
    const v = b === undefined ? Number(a) : Number(a) / Number(b);
    return Number.isFinite(v) ? v : null;
  }
  return null;
}

/** 金额换算到亿/万；其余单位原样。 */
function scaleFor(values: number[], unit?: string) {
  if (isMoneyUnit(unit)) {
    const sc = moneyScale(values, unit || '元');
    return { div: sc.div, suffix: '', label: `单位：${sc.label}` };
  }
  return { div: 1, suffix: unitSuffix(unit), label: unitLabel(unit) };
}

function Titled({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <div className="rs-chart">
      <div className="rs-chart-title">
        <b>{title}</b>
        {note && <span className="muted small">{note}</span>}
      </div>
      {children}
    </div>
  );
}

/** 图上用的短名：去掉美股公司名后的英文括注（“福特汽车（Ford Motor）”→“福特汽车”），避免末端标签被截断。 */
export const shortName = (name: unknown): string => String(name ?? '').replace(/（[^（）]*）$/, '') || String(name ?? '');

const DIR_NOTE: Record<string, string> = { lower_better: '越低越好', higher_better: '越高越好' };

/* ---------- 单公司逐年：series（按 metric）与 trend ---------- */

function SeriesLine({ out, spec }: OpProps) {
  const m: Dict | undefined = (out.metrics || []).find((x: Dict) => x.metric_id === spec.metric);
  if (!m) return null;
  const pts = (m.points || []).map((p: Dict) => ({ year: p.year, value: n(p.value) }));
  const sc = scaleFor(pts.map((p: Dict) => p.value).filter(isNum), m.unit);
  return (
    <Titled title={`${out.name} · ${m.zh_name}`} note={sc.label}>
      <LineChart
        label={`${out.name}${m.zh_name}逐年走势`}
        width={spec.size === 'half' ? 440 : undefined}
        unit={sc.suffix}
        points={pts.map((p: Dict) => ({ year: p.year, value: isNum(p.value) ? p.value / sc.div : null }))}
      />
    </Titled>
  );
}

function TrendLine({ out }: OpProps) {
  const pts = (out.points || []).map((p: Dict) => ({ year: p.year, value: n(p.value) }));
  const sc = scaleFor(pts.map((p: Dict) => p.value).filter(isNum), out.unit);
  const rate = n(out.change_rate_pct);
  return (
    <Titled title={`${out.name} · ${out.zh_name}`} note={`${sc.label}${isNum(rate) ? ` · 区间变化 ${fmtSigned(rate)}%` : ''}`}>
      <LineChart
        label={`${out.name}${out.zh_name}${out.start_year}–${out.end_year}年走势`}
        unit={sc.suffix}
        points={pts.map((p: Dict) => ({ year: p.year, value: isNum(p.value) ? p.value / sc.div : null }))}
      />
    </Titled>
  );
}

/* ---------- 同业位置：cross_section ---------- */

function CrossSectionStrip({ out }: OpProps) {
  const st: Dict = out.stats || {};
  const t: Dict = out.target || {};
  const pts = (out.members || [])
    .map((m: Dict) => ({ code: m.code, name: shortName(m.name), value: n(m.value), highlight: m.code === t.code }))
    .filter((p: Dict) => isNum(p.value));
  if (!pts.length) return null;
  const note = [
    `${out.year} 年 · ${out.n} 家`,
    t.available ? `${t.name}第 ${t.rank} 名` : '',
    out.order === 'asc' ? '从低到高排名' : '',
  ]
    .filter(Boolean)
    .join(' · ');
  return (
    <Titled title={`${out.zh_name}同业分布`} note={note}>
      <RankStrip
        label={`${out.year}年${out.zh_name}同业分布`}
        unit={unitSuffix(out.unit)}
        q1={n(st.q1) as number}
        median={n(st.median) as number}
        q3={n(st.q3) as number}
        points={pts as Array<{ code: string; name: string; value: number; highlight: boolean }>}
      />
    </Titled>
  );
}

/* ---------- 拆解：decompose ---------- */

function DecomposeWaterfall({ out }: OpProps) {
  const cat = useCatalog();
  if (!out.available) return null;
  if (out.kind === 'dupont') {
    const order: string[] = out.chain_order || [];
    const c: Dict = out.contributions_fraction || {};
    return (
      <Titled title={`${out.name} · ROE 变化分解`} note={`${out.base_year}→${out.year} 年 · 单位：个百分点`}>
        <Waterfall
          label="ROE 变化分解瀑布图"
          steps={[
            { label: `${out.base_year} ROE`, value: n(out.roe_base) ?? 0, kind: 'total' },
            ...order.map((f) => ({ label: cat.metricName(f), value: n(c[f]) ?? 0, kind: 'delta' as const })),
            { label: `${out.year} ROE`, value: n(out.roe_curr) ?? 0, kind: 'total' },
          ]}
        />
      </Titled>
    );
  }
  if (out.kind === 'profit') {
    const vals = [out.profit_base, out.revenue_effect, out.margin_effect, out.profit_curr].map(n);
    if (vals.some((v) => !isNum(v))) return null;
    const sc = scaleFor(vals as number[], '元');
    const [b, re, me, c] = (vals as number[]).map((v) => v / sc.div);
    return (
      <Titled title={`${out.name} · 净利润变化分解`} note={`${out.base_year}→${out.year} 年 · ${sc.label}`}>
        <Waterfall
          label="净利润变化分解瀑布图"
          unit=""
          steps={[
            { label: `${out.base_year} 净利润`, value: b, kind: 'total' },
            { label: '营收变化', value: re, kind: 'delta' },
            { label: '净利率变化', value: me, kind: 'delta' },
            { label: `${out.year} 净利润`, value: c, kind: 'total' },
          ]}
        />
      </Titled>
    );
  }
  return null;
}

function ExpenseShares({ out }: OpProps) {
  if (!out.available) return null;
  const items: Dict[] = (out.items || []).filter((it: Dict) => it.applicable && isNum(n(it.share_of_revenue_pct)));
  if (!items.length) return null;
  const max = Math.max(...items.map((it) => n(it.share_of_revenue_pct) as number), 1);
  return (
    <Titled title={`${out.name} · 成本费用占营收比例`} note={`${out.year} 年`}>
      <GroupBars
        max={max}
        format={(v) => `${v.toFixed(1)}%`}
        rows={items.map((it) => ({ label: it.zh_name, sub: '', value: n(it.share_of_revenue_pct), tone: 'muted' as const }))}
      />
    </Titled>
  );
}

/* ---------- 筛选与分组 ---------- */

function ScreenFunnelBars({ out }: OpProps) {
  const cat = useCatalog();
  const steps: Dict[] = out.funnel || [];
  const total = Number(out.eligible_n ?? steps[0]?.input_count ?? 0);
  if (!total) return null;
  return (
    <Titled title="筛选漏斗" note={`${out.year} 年 · 最终 ${out.matched_n} 家`}>
      <GroupBars
        max={total}
        format={(v) => `${v} 家`}
        rows={[
          { label: '全部样本', sub: '', value: total, tone: 'muted' as const },
          ...steps.map((s) => ({
            label: `条件 ${s.step}`,
            sub: `${s.zh_name || cat.metricName(s.metric)} ${OP_ZH[s.op] || s.op} ${n(s.threshold)}${unitSuffix(cat.metric(s.metric).unit)}`,
            value: Number(s.passed_count),
            tone: 'accent' as const,
          })),
        ]}
      />
    </Titled>
  );
}

function GroupCompareBars({ out }: OpProps) {
  const cat = useCatalog();
  const gs: Dict[] = out.groups || [];
  const g0 = gs.find((g) => g.in_group) || gs[0] || {};
  const g1 = gs.find((g) => !g.in_group) || gs[1] || {};
  const mean = out.summary === 'mean_diff';
  const gb: Dict = out.group_by || {};
  const oc: Dict = out.outcome || {};
  const cond = `${cat.metricName(gb.metric)}${OP_ZH[gb.op] || gb.op} ${n(gb.threshold)}${unitSuffix(cat.metric(gb.metric).unit)}`;
  const v0 = mean ? n(g0.mean_change) : n(g0.rate);
  const v1 = mean ? n(g1.mean_change) : n(g1.rate);
  return (
    <Titled
      title={mean ? `${cat.metricName(oc.metric)}平均变化` : `次年${cat.metricName(oc.metric)}${EVENT_ZH[oc.event] || '变化'}的比例`}
      note={`${out.year} 年分组`}
    >
      <GroupBars
        max={mean ? Math.max(Math.abs(v0 ?? 0), Math.abs(v1 ?? 0), 0.01) : 1}
        format={(v) => (mean ? fmtSigned(v) : fmtPct(v))}
        rows={[
          { label: `观察组（${g0.n ?? 0} 家）`, sub: cond, value: g0.n ? v0 : null, tone: 'accent' },
          { label: `对照组（${g1.n ?? 0} 家）`, sub: '其余公司', value: g1.n ? v1 : null, tone: 'muted' },
        ]}
      />
    </Titled>
  );
}

/* ---------- 多家公司：company_compare ---------- */

function useCompanyMetric(out: Dict, metric?: string) {
  const m: Dict | undefined = (out.metrics || []).find((x: Dict) => x.metric_id === metric);
  const companies: Dict[] = out.companies || [];
  const years: number[] = out.years || [];
  const value = (code: string, year: number) => {
    const by = (m?.by_year || []).find((b: Dict) => b.year === year);
    const row = (by?.rows || []).find((r: Dict) => r.code === code);
    return n(row?.value);
  };
  return { m, companies, years, value };
}

export function CompanyMultiLine({ out, spec }: OpProps) {
  const { m, companies, years, value } = useCompanyMetric(out, spec.metric);
  if (!m) return null;
  const raw = companies.map((c) => years.map((y) => value(c.code, y)));
  const sc = scaleFor(raw.flat().filter(isNum), m.unit);
  return (
    <Titled title={`${m.zh_name}逐年对比`} note={[sc.label, DIR_NOTE[m.direction]].filter(Boolean).join(' · ')}>
      <MultiLine
        label={`${companies.map((c) => c.name).join('、')}${m.zh_name}逐年对比`}
        unit={sc.suffix}
        years={years}
        series={companies.map((c, i) => ({
          key: c.code,
          name: shortName(c.name),
          points: years.map((y, k) => ({ year: y, value: isNum(raw[i][k]) ? (raw[i][k] as number) / sc.div : null })),
        }))}
      />
    </Titled>
  );
}

export function CompanyBars({ out, spec }: OpProps) {
  const { m, companies, years, value } = useCompanyMetric(out, spec.metric);
  if (!m) return null;
  const y = years[years.length - 1];
  const raw = companies.map((c) => value(c.code, y));
  const sc = scaleFor(raw.filter(isNum), m.unit);
  const order = companies
    .map((c, i) => ({ c, v: raw[i] }))
    .sort((a, b) => (isNum(b.v) ? (b.v as number) : -Infinity) - (isNum(a.v) ? (a.v as number) : -Infinity));
  return (
    <Titled title={`${y} 年${m.zh_name}`} note={[sc.label, DIR_NOTE[m.direction]].filter(Boolean).join(' · ')}>
      <PairedBars
        label={`${y}年${m.zh_name}对比`}
        unit={sc.suffix}
        categories={order.map((o) => shortName(o.c.name))}
        series={[{ name: m.zh_name, values: order.map((o) => (isNum(o.v) ? (o.v as number) / sc.div : null)) }]}
      />
    </Titled>
  );
}

/* ---------- 利润与现金流：cash_quality ---------- */

function CashVsProfit({ out }: OpProps) {
  const rows: Dict[] = out.rows || [];
  if (!rows.length) return null;
  const p = rows.map((r) => n(r.profit));
  const o = rows.map((r) => n(r.operating_cash_flow));
  const sc = scaleFor([...p, ...o].filter(isNum), '元');
  const div = (v: number | null) => (isNum(v) ? v / sc.div : null);
  const dv: number[] = out.divergence_years || [];
  return (
    <Titled
      title={`${out.name} · 净利润与经营现金流`}
      note={`${sc.label}${dv.length ? ` · 灰底：现金流与利润背离的年份` : ''}`}
    >
      <PairedBars
        label="净利润与经营现金流逐年对照"
        categories={rows.map((r) => String(r.year))}
        series={[
          { name: '净利润', values: p.map(div) },
          { name: '经营现金流', values: o.map(div) },
        ]}
        mark={new Set(dv.map(String))}
        markLabel="背离"
      />
    </Titled>
  );
}

/* ---------- 相对同行的差距：peer_persistence ---------- */

function PeerGap({ out }: OpProps) {
  const rows: Dict[] = out.rows || [];
  const years = rows.map((r) => r.year);
  const t = rows.map((r) => n(r.target));
  const med = rows.map((r) => n(r.median_rolling));
  if (!t.some(isNum)) return null;
  const sc = scaleFor([...t, ...med].filter(isNum), out.unit);
  const div = (v: number | null) => (isNum(v) ? v / sc.div : null);
  return (
    <Titled title={`${out.name}与同行中位数 · ${out.zh_name}`} note={[sc.label, DIR_NOTE[out.direction], '同行不含目标公司'].filter(Boolean).join(' · ')}>
      <MultiLine
        label={`${out.name}${out.zh_name}与同行中位数逐年对比`}
        unit={sc.suffix}
        years={years}
        band={{ from: 'target', to: 'median' }}
        series={[
          { key: 'target', name: shortName(out.name), highlight: true, points: years.map((y, i) => ({ year: y, value: div(t[i]) })) },
          { key: 'median', name: '同行中位数', points: years.map((y, i) => ({ year: y, value: div(med[i]) })) },
        ]}
      />
    </Titled>
  );
}

/* ---------- 登记表与默认方案 ---------- */

const OP_COMPONENTS: Partial<Record<ViewId, (p: OpProps) => ReactNode>> = {
  grid: ({ out, spec }) => (
    <div className={`lookup-grid ${(spec.children?.length || 0) > 1 ? 'two' : ''}`}>
      {(spec.children || []).map((c, i) => {
        const C = OP_COMPONENTS[c.component];
        return C ? (
          <div key={`${c.component}-${c.metric || ''}-${i}`} className="mini-card">
            <C out={out} spec={c} />
          </div>
        ) : null;
      })}
    </div>
  ),
  line: (p) => (p.spec.metric ? <SeriesLine {...p} /> : <TrendLine {...p} />),
  rank_strip: (p) => <CrossSectionStrip {...p} />,
  waterfall: (p) => <DecomposeWaterfall {...p} />,
  share_bars: (p) => <ExpenseShares {...p} />,
  funnel: (p) => <ScreenFunnelBars {...p} />,
  group_bars: (p) => <GroupCompareBars {...p} />,
  multi_line: (p) => <CompanyMultiLine {...p} />,
  multi_bar: (p) => <CompanyBars {...p} />,
  cash_vs_profit: (p) => <CashVsProfit {...p} />,
  peer_gap: (p) => <PeerGap {...p} />,
};

/** 每种操作结果的默认图（研究步骤用）。没有合适图的操作返回空列表。 */
export function defaultOpViews(r: ResearchResult): ViewSpec[] {
  const out = (r.output || {}) as Dict;
  const v = (component: ViewId, extra: Partial<ViewSpec> = {}): ViewSpec => ({ component, data: r.result_id, ...extra });
  switch (r.op) {
    case 'series': {
      const ms: Dict[] = (out.metrics || []).filter((m: Dict) => Number(m.available_n) > 1);
      if (ms.length <= 1) return ms.map((m) => v('line', { metric: m.metric_id }));
      return [v('grid', { children: ms.map((m) => v('line', { metric: m.metric_id, size: 'half' })) })];
    }
    case 'trend':
      return [v('line')];
    case 'cross_section':
      return [v('rank_strip')];
    case 'decompose':
      return out.kind === 'expense_structure' ? [v('share_bars')] : [v('waterfall')];
    case 'screen':
      return [v('funnel')];
    case 'group_compare':
      return [v('group_bars')];
    case 'company_compare': {
      const multiYear = (out.years || []).length > 1;
      return (out.metrics || []).map((m: Dict) => v(multiYear ? 'multi_line' : 'multi_bar', { metric: m.metric_id }));
    }
    case 'cash_quality':
      return [v('cash_vs_profit')];
    case 'peer_persistence':
      return [v('peer_gap')];
    default:
      return []; // peer_set、derive、diff_results：文字摘要已足够
  }
}

/** 展开 grid，得到一个结果能画的每一张图（用于挑选单张关键图）。 */
function flatViews(views: ViewSpec[]): ViewSpec[] {
  return views.flatMap((v) => (v.component === 'grid' ? (v.children || []).map((c) => ({ ...c, size: undefined })) : [v]));
}

export function chartCount(r: ResearchResult): number {
  return flatViews(defaultOpViews(r)).length;
}

/* ---------- 关键图的选择 ---------- */

/** 模型（或以后的规则模板）给出的关键图声明：只有结果编号与结构参数，没有数值。 */
export interface FeaturedSpec {
  data: string;
  component?: ViewId;
  metric?: string;
  sub_question?: string;
}

export interface Featured {
  /** 结论中第几组答案（从 0 开始）。 */
  group: number;
  result: ResearchResult;
  view: ViewSpec;
}

/** 关键图总数上限（G2-12 第三节：每个回答最多 4 张图）；每组答案最多一张。 */
export const MAX_FEATURED = 4;

/** 校验一条关键图声明：结果存在、组件是该结果能画的、指标存在。不通过返回 null。 */
function resolveSpec(spec: FeaturedSpec, byId: Map<string, ResearchResult>): ViewSpec | null {
  const r = byId.get(spec.data);
  if (!r) return null;
  const options = flatViews(defaultOpViews(r));
  const hit = options.find(
    (v) => (!spec.component || v.component === spec.component) && (!spec.metric || v.metric === spec.metric),
  );
  return hit || null;
}

/**
 * 为结论的每组答案挑一张关键图。
 * 1. 研究记录带有模型给出的 featured 声明时，逐条校验后采用；
 * 2. 否则按该组事实引用最多的步骤选一张（同一步骤不重复选），总数不超过 MAX_FEATURED。
 */
export function pickFeatured(
  groups: Array<{ id: string; refs: string[] }>,
  results: ResearchResult[],
  declared?: FeaturedSpec[] | null,
): Featured[] {
  const byId = new Map(results.map((r) => [r.result_id, r]));
  const out: Featured[] = [];
  const usedResults = new Set<string>();
  if (declared && declared.length) {
    for (const d of declared) {
      if (out.length >= MAX_FEATURED) break;
      const view = resolveSpec(d, byId);
      if (!view) continue;
      const gi = groups.findIndex((g) => g.id && g.id === d.sub_question);
      const group = gi >= 0 ? gi : 0;
      out.push({ group, result: byId.get(d.data)!, view });
      usedResults.add(d.data);
    }
    if (out.length) return out;
  }
  for (const [gi, g] of groups.entries()) {
    if (out.length >= MAX_FEATURED) break;
    const counts = new Map<string, number>();
    g.refs.forEach((ref) => {
      const rid = ref.split(':')[0];
      counts.set(rid, (counts.get(rid) || 0) + 1);
    });
    const ranked = [...counts.entries()].sort((a, b) => b[1] - a[1]).map(([rid]) => rid);
    for (const rid of ranked) {
      const r = byId.get(rid);
      if (!r || usedResults.has(rid)) continue;
      const view = flatViews(defaultOpViews(r))[0];
      if (!view) continue;
      out.push({ group: gi, result: r, view });
      usedResults.add(rid);
      break;
    }
  }
  return out;
}

/** 结论里的一张关键图，注明来自第几步。 */
export function FeaturedChart({ f, onSource }: { f: Featured; onSource?: () => void }) {
  return (
    <figure className="rs-figure">
      <OpCharts result={f.result} views={[f.view]} />
      <figcaption className="rs-figure-src">
        图：来自第 {f.result.result_id.replace(/^R/, '')} 步分析
        {chartCount(f.result) > 1 ? `（该步还有 ${chartCount(f.result) - 1} 张图，在“研究过程与依据”中）` : ''}
        {onSource && (
          <button type="button" className="rs-ref" onClick={onSource}>
            依据
          </button>
        )}
      </figcaption>
    </figure>
  );
}

/** 研究步骤里的图：默认折叠，用户需要时展开。 */
export function StepCharts({ result }: { result: ResearchResult }) {
  const n = chartCount(result);
  if (!n) return null;
  return (
    <Disclosure summary={`查看图表（${n}）`}>
      <OpCharts result={result} />
    </Disclosure>
  );
}

/** 渲染一个研究步骤的图。 */
export function OpCharts({ result, views }: { result: ResearchResult; views?: ViewSpec[] }) {
  const list = views ?? defaultOpViews(result);
  if (!list.length) return null;
  const out = (result.output || {}) as Dict;
  return (
    <div className="rs-charts">
      {list.map((spec, i) => {
        const C = OP_COMPONENTS[spec.component];
        return C ? <C key={`${spec.component}-${spec.metric || ''}-${i}`} out={out} spec={spec} /> : null;
      })}
    </div>
  );
}
