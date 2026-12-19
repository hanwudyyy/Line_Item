/**
 * G5-2R3：视图适配器。从各操作的真实结果组装新视图输入，不重新计算任何统计量。
 * 结构不符或数据不足时返回 null（回退既有视图，不静默丢结果）。
 */
import React from 'react';
import type { Dict } from '../../types';
import {
  BoxPlot, DivergingBar, DumbbellChart, FactorTreeView, Histogram, IndexedTrend,
  PeriodHeatmap, QuantileBand, RankPath, SlopeChart, SmallMultiples, StackedBar,
  type FactorNode,
  type DumbbellRow,
} from './g5Views';

const n = (v: unknown): number | null => {
  if (v == null) return null;
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v === 'string') {
    // 支持 Fraction 字符串（'a/b'）与小数/整数字符串
    if (v.includes('/')) {
      const [a, b] = v.split('/').map(Number);
      return Number.isFinite(a) && Number.isFinite(b) && b !== 0 ? a / b : null;
    }
    const x = Number(v);
    return Number.isFinite(x) ? x : null;
  }
  if (typeof v === 'object' && 'fraction' in (v as Dict)) {
    const f = (v as Dict).fraction as string;
    return n(f);
  }
  return null;
};
const num = (v: unknown, digits = 2) => {
  const x = n(v);
  return x == null ? null : Number(x.toFixed(digits));
};

/* ---------- 1. Factor Tree（decompose 全系方法） ---------- */
export function FactorTreeOp({ out }: { out: Dict }) {
  if (!out?.available) return null;
  const unit = out.unit === 'percentage_point' ? 'pp' : out.unit || '';
  let root: FactorNode | null = null;
  if (out.kind === 'dupont') {
    const labels: Dict = { net_profit_margin_parent: '归母净利率', asset_turnover: '总资产周转率', equity_multiplier: '权益乘数' };
    const bf = out.base_factors_fraction || {};
    const cf = out.curr_factors_fraction || {};
    const c = out.contributions_fraction || {};
    root = {
      id: 'roe', label: 'ROE（归母）', op: 'mul',
      base: num(out.roe_base), curr: num(out.roe_curr), contribution: num(out.delta_roe),
      children: Object.keys(labels).map((k) => ({
        id: k, label: labels[k], op: 'mul' as const,
        base: n(bf[k]) != null ? Number(n(bf[k])!.toFixed(4)) : null,
        curr: n(cf[k]) != null ? Number(n(cf[k])!.toFixed(4)) : null,
        contribution: n(c[k]),
      })),
    };
  } else {
    const labels: Dict = out.labels || {};
    const c = out.contributions || {};
    const cf = out.contributions_fraction || {};
    root = {
      id: out.kind, label: `${out.zh_name || out.kind}（${out.method || '分解'}）`, op: 'add',
      base: num(out.start ?? out.ccc_base), curr: num(out.end ?? out.ccc_curr),
      contribution: num(out.delta),
      children: Object.keys(c).map((k) => ({
        id: k, label: labels[k] || k, op: 'add' as const,
        base: null, curr: null, contribution: num(c[k] ?? cf[k]),
      })),
    };
  }
  if (!root) return null;
  return <FactorTreeView root={root} unit={unit} title={`${out.name} · 因子分解树`} />;
}

/* ---------- 2. Dumbbell（company_compare：两公司多指标最新年） ---------- */
export function DumbbellOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const companies = out?.companies || [];
  if (companies.length !== 2) return null;
  const rows: DumbbellRow[] = [];
  for (const m of metrics) {
    const by = (m.by_year || [])[0];
    const last = (m.by_year || [])[m.by_year.length - 1];
    if (!last) continue;
    const va = num((last.rows || []).find((r: Dict) => r.code === companies[0].code)?.value);
    const vb = num((last.rows || []).find((r: Dict) => r.code === companies[1].code)?.value);
    if (va == null || vb == null) continue;
    rows.push({ label: `${m.zh_name}（${m.unit}）`, from: va, to: vb });
    void by;
  }
  if (!rows.length) return null;
  return <DumbbellChart rows={rows} title={`${companies[0].name} vs ${companies[1].name} · 最新年对比`}
                        fromLabel={companies[0].name} toLabel={companies[1].name} />;
}

/* ---------- 3. Period Heatmap（quarter_series / period 逐季值） ---------- */
export function PeriodHeatmapOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const pts: Dict[] = metrics[0]?.points || out?.points || [];
  const cells = pts
    .filter((p) => p.quarter != null || p.year != null)
    .map((p) => ({
      year: Number(p.year ?? p.fiscal_year), quarter: Number(p.quarter ?? p.fiscal_quarter),
      value: num(p.value), reason: p.reason,
    }))
    .filter((c) => Number.isInteger(c.year) && Number.isInteger(c.quarter) && c.quarter >= 1 && c.quarter <= 4);
  if (!cells.length) return null;
  return <PeriodHeatmap cells={cells} title={`${out.name || ''} · 季度热力图`} unit={metrics[0]?.unit || out.unit || ''} />;
}

/* ---------- 4. Quantile Band（company_compare 逐年分位带 + 目标公司） ---------- */
export function QuantileBandOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics[0];
  if (!m) return null;
  const target = (out.companies || [])[0];
  const points = (m.by_year || []).map((y: Dict) => ({
    period: String(y.year), median: num(y.median), q25: num(y.q25), q75: num(y.q75),
    target: num((y.rows || []).find((r: Dict) => r.code === target?.code)?.value),
    n: y.n ?? 0, sampleNote: (y.missing || []).length ? `${(y.missing || []).length} 家缺失` : undefined,
  })).filter((p: Dict) => p.median != null && p.q25 != null && p.q75 != null);
  if (points.length < 2) return null;
  return <QuantileBand points={points} unit={m.unit} title={`${target?.name || '目标公司'} · 相对同业的${m.zh_name}分位带`} />;
}

/* ---------- 5. Rank Path（company_compare 逐年排名） ---------- */
export function RankPathOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics[0];
  if (!m) return null;
  const series = (out.companies || []).map((c: Dict) => ({
    label: c.name,
    points: (m.by_year || []).map((y: Dict) => {
      const r = (y.rows || []).find((r: Dict) => r.code === c.code);
      return { period: String(y.year), rank: r?.rank ?? null, n: y.n ?? 0, tied: (r?.tie_count ?? 1) > 1 };
    }),
  }));
  if (!series.length || (m.by_year || []).length < 2) return null;
  return <RankPath series={series} title={`${m.zh_name} · 同业排名轨迹`} />;
}

/* ---------- 6. Small Multiples（company_compare 多公司同指标走势） ---------- */
export function SmallMultiplesOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics[0];
  if (!m) return null;
  const series = (out.companies || []).map((c: Dict) => ({
    label: c.name,
    points: (m.by_year || []).map((y: Dict) => ({
      period: String(y.year), value: num((y.rows || []).find((r: Dict) => r.code === c.code)?.value),
    })),
  }));
  if (series.length < 2) return null;
  return <SmallMultiples series={series} unit={m.unit} title={`${m.zh_name} · 分公司小图`} />;
}

/* ---------- 7. Box Plot（cross_section 五数概括） ---------- */
export function BoxPlotOp({ out }: { out: Dict }) {
  const s = out?.stats;
  if (!s || s.q1 == null || s.median == null || s.q3 == null) return null;
  const row = { label: `${out.year} 年 ${out.zh_name}`, min: num(s.min)!, q25: num(s.q1)!,
                median: num(s.median)!, q75: num(s.q3)!, max: num(s.max)!, n: out.n ?? 0 };
  if ([row.min, row.q25, row.median, row.q75, row.max].some((v) => v == null)) return null;
  return <BoxPlot rows={[row]} unit={out.unit} title={`${out.year} 年 ${out.zh_name} · 同业箱线分布`} />;
}

/* ---------- 8. Diverging Bar（decompose 正负贡献） ---------- */
export function DivergingBarOp({ out }: { out: Dict }) {
  if (!out?.available) return null;
  const labels: Dict = out.labels || {};
  const c = out.contributions || out.contributions_fraction || {};
  const rows = Object.keys(c).map((k) => ({ label: labels[k] || k, value: n(c[k]) ?? 0 }))
    .filter((r) => r.value !== 0);
  if (!rows.length) return null;
  return <DivergingBar rows={rows} unit={out.unit === 'percentage_point' ? 'pp' : out.unit || ''}
                       title={`${out.name} · 各项贡献（正负）`} />;
}

/* ---------- 9. Stacked Bar（expense_structure 费用构成） ---------- */
export function StackedBarOp({ out }: { out: Dict }) {
  if (out?.kind !== 'expense_structure' || !out.available) return null;
  const items = (out.items || []).filter((i: Dict) => i.share_of_revenue_pct != null);
  if (!items.length) return null;
  const rows = [{ label: `${out.year} 年`, parts: items.map((i: Dict) => ({ name: i.zh_name, value: num(i.share_of_revenue_pct) })) }];
  return <StackedBar rows={rows} unit="%" title={`${out.name} · 成本费用构成`} />;
}

/* ---------- 10. Indexed Trend（company_compare 基期标准化） ---------- */
export function IndexedTrendOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics[0];
  if (!m) return null;
  const series = (out.companies || []).map((c: Dict) => ({
    label: c.name,
    points: (m.by_year || []).map((y: Dict) => ({
      period: String(y.year), value: num((y.rows || []).find((r: Dict) => r.code === c.code)?.value),
    })),
  }));
  if (series.length < 2) return null;
  return <IndexedTrend series={series} title={`${m.zh_name} · 基期标准化走势（基期=100）`} />;
}

/* ---------- 11. Histogram（cross_section 分箱频数，后端计算） ---------- */
export function HistogramOp({ out }: { out: Dict }) {
  const bins = out?.stats?.histogram || [];
  if (!bins.length) return null;
  return <Histogram bins={bins} unit={out.unit} n={out.n ?? 0} title={`${out.year} 年 ${out.zh_name} · 同业分布`} />;
}

/* ---------- 12. Slope Chart（company_compare 首末两年变化） ---------- */
export function SlopeChartOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics[0];
  const by = m?.by_year || [];
  if (by.length < 2) return null;
  const first = by[0], last = by[by.length - 1];
  const rows = (out.companies || []).map((c: Dict) => ({
    label: c.name,
    from: num((first.rows || []).find((r: Dict) => r.code === c.code)?.value) ?? 0,
    to: num((last.rows || []).find((r: Dict) => r.code === c.code)?.value) ?? 0,
  })).filter((r: Dict) => r.from !== 0 || r.to !== 0);
  if (!rows.length) return null;
  return <SlopeChart rows={rows} unit={m.unit} title={`${m.zh_name} · ${first.year}→${last.year} 变化`}
                     fromLabel={String(first.year)} toLabel={String(last.year)} />;
}

/* ---------- 快答变体：结果形状为 ex.result（groups/records 或 dupont 输出） ---------- */

/** 快答同业排名的箱线图：五数来自 groups[0]（后端已算），极值取排名明细的首末位（读取而非统计）。 */
export function BoxPlotQuickOp({ ex }: { ex: Dict }) {
  const g = (ex?.result?.groups || [])[0] || {};
  const records: Dict[] = ex?.result?.records || [];
  if (g.q1 == null || g.median == null || g.q3 == null || !records.length) return null;
  const vals = records.map((r) => num(r.value ?? r.value_frac ?? r.metric_value)).filter((v): v is number => v != null);
  if (!vals.length) return null;
  const row = {
    label: `${g.zh_name || ''}`, min: Math.min(...vals), q25: num(g.q1)!, median: num(g.median)!,
    q75: num(g.q3)!, max: Math.max(...vals), n: g.n ?? records.length,
  };
  return <BoxPlot rows={[row]} unit={g.unit} title={`同业箱线分布（${g.zh_name || ''}）`} />;
}

/** 快答杜邦的因子树与正负贡献：ex.result 与 Ops decompose 输出同构。 */
export function FactorTreeQuickOp({ ex }: { ex: Dict }) {
  const out = ex?.result || {};
  return <FactorTreeOp out={out} />;
}

export function DivergingBarQuickOp({ ex }: { ex: Dict }) {
  const out = ex?.result || {};
  return <DivergingBarOp out={out} />;
}
