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
  if (!out?.available || !out.factor_tree) return null;
  const adapt = (node: Dict): FactorNode => ({
    id: node.id, label: node.label, op: node.op,
    base: n(node.base), curr: n(node.curr), contribution: n(node.contribution),
    valueUnit: node.value_unit === 'percentage_point' ? 'pp' : node.value_unit || '',
    contributionUnit: node.contribution_unit === 'percentage_point' ? 'pp' : node.contribution_unit || '',
    children: (node.children || []).map(adapt),
  });
  return <FactorTreeView root={adapt(out.factor_tree)} title={`${out.name} · 因子分解树`} />;
}

/* ---------- 2. Dumbbell（company_compare：两公司多指标最新年） ---------- */
export function DumbbellOp({ out }: { out: Dict }) {
  const metrics = out?.metrics || [];
  const companies = out?.companies || [];
  if (companies.length !== 2) return null;
  const groups = new Map<string, DumbbellRow[]>();
  for (const m of metrics) {
    const comparison = m.latest_comparison;
    if (!comparison?.available) continue;
    const from = n(comparison.from), to = n(comparison.to), difference = n(comparison.difference);
    if (from == null || to == null || difference == null) continue;
    const unit = m.unit || '';
    groups.set(unit, [...(groups.get(unit) || []), {
      label: m.zh_name, from, to, difference,
      unit, differenceUnit: comparison.difference_unit === 'pp' ? '个百分点' : comparison.difference_unit || unit,
    }]);
  }
  if (!groups.size) return null;
  return <>{[...groups.entries()].map(([unit, rows]) => (
    <DumbbellChart key={unit} rows={rows} unit={unit} title={`${companies[0].name} vs ${companies[1].name} · 最新年对比`}
                   fromLabel={companies[0].name} toLabel={companies[1].name} />
  ))}</>;
}

/* ---------- 3. Period Heatmap（quarter_series / period 逐季值） ---------- */
export function PeriodHeatmapOp({ out, spec }: { out: Dict; spec?: Dict }) {
  const metrics = out?.metrics || [];
  const metric = metrics.find((m: Dict) => m.metric_id === spec?.metric) || metrics[0];
  const pts: Dict[] = metric?.points || out?.points || [];
  const cells = pts
    .filter((p) => p.quarter != null || p.year != null || p.fiscal_year != null)
    .map((p) => ({
      year: Number(p.year ?? p.fiscal_year), quarter: Number(p.quarter ?? p.fiscal_quarter),
      value: n(p.value), reason: p.reason,
    }))
    .filter((c) => Number.isInteger(c.year) && Number.isInteger(c.quarter) && c.quarter >= 1 && c.quarter <= 4);
  if (!cells.length) return null;
  return <PeriodHeatmap cells={cells} title={`${out.name || ''} · ${metric?.zh_name || ''}季度热力图`}
                        unit={metric?.unit || out.unit || ''} fiscal={out.period?.alignment !== 'calendar'} />;
}

/* ---------- 4. Quantile Band（company_compare 逐年分位带 + 目标公司） ---------- */
export function QuantileBandOp({ out, spec }: { out: Dict; spec?: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics.find((x: Dict) => x.metric_id === spec?.metric) || metrics[0];
  if (!m) return null;
  const target = (out.companies || [])[0];
  const points = (m.by_year || []).map((y: Dict) => {
    const ref = y.reference || {};
    return {
      period: String(y.year), median: n(ref.median), q25: n(ref.q25), q75: n(ref.q75),
      target: n((y.rows || []).find((r: Dict) => r.code === target?.code)?.value),
      n: ref.n ?? 0, sampleNote: `${ref.label || '行业全体'}；排除 ${ref.excluded_n ?? 0} 家`,
    };
  }).filter((p: Dict) => p.median != null && p.q25 != null && p.q75 != null);
  if (points.length < 2) return null;
  const scope = m.by_year?.[0]?.reference?.label || '行业全体';
  return <QuantileBand points={points} unit={m.unit} title={`${target?.name || '目标公司'} · ${m.zh_name}分位带（${scope}）`} />;
}

/* ---------- 5. Rank Path（company_compare 逐年排名） ---------- */
export function RankPathOp({ out, spec }: { out: Dict; spec?: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics.find((x: Dict) => x.metric_id === spec?.metric) || metrics[0];
  if (!m) return null;
  const series = (out.companies || []).map((c: Dict) => ({
    label: c.name,
    points: (m.by_year || []).map((y: Dict) => {
      const r = (y.rows || []).find((r: Dict) => r.code === c.code);
      return { period: String(y.year), rank: r?.industry_rank ?? null, n: r?.industry_n ?? 0,
               tied: (r?.industry_tie_count ?? 1) > 1 };
    }),
  }));
  if (!series.length || (m.by_year || []).length < 2) return null;
  return <RankPath series={series} title={`${m.zh_name} · 同业排名轨迹`} />;
}

/* ---------- 6. Small Multiples（company_compare 多公司同指标走势） ---------- */
export function SmallMultiplesOp({ out, spec }: { out: Dict; spec?: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics.find((x: Dict) => x.metric_id === spec?.metric) || metrics[0];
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
  const items = (out.items || []).filter((i: Dict) => i.field !== 'cost_of_revenue' && i.applicable);
  if (!items.some((i: Dict) => i.share_of_disclosed_expenses_pct != null)) return null;
  const rows = [{ label: `${out.year} 年`, parts: items.map((i: Dict) => ({
    name: i.zh_name, value: n(i.share_of_disclosed_expenses_pct),
  })) }];
  return <StackedBar rows={rows} unit="%" title={`${out.name} · 已披露期间费用内部构成`} />;
}

/* ---------- 10. Indexed Trend（company_compare 基期标准化） ---------- */
export function IndexedTrendOp({ out, spec }: { out: Dict; spec?: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics.find((x: Dict) => x.metric_id === spec?.metric) || metrics[0];
  if (!m) return null;
  const series = (m.indexed_series || []).filter((s: Dict) => s.available).map((s: Dict) => ({
    label: (out.companies || []).find((c: Dict) => c.code === s.code)?.name || s.code,
    points: (s.points || []).map((p: Dict) => ({ period: String(p.year), value: n(p.value) })),
  }));
  if (series.length < 2) return null;
  const baseYear = m.indexed_series[0]?.base_year;
  return <IndexedTrend series={series} title={`${m.zh_name} · 基期标准化走势（${baseYear}=100）`} />;
}

/* ---------- 11. Histogram（cross_section 分箱频数，后端计算） ---------- */
export function HistogramOp({ out }: { out: Dict }) {
  const bins = out?.stats?.histogram || [];
  if (!bins.length) return null;
  return <Histogram bins={bins} unit={out.unit} n={out.n ?? 0} title={`${out.year} 年 ${out.zh_name} · 同业分布`} />;
}

/* ---------- 12. Slope Chart（company_compare 首末两年变化） ---------- */
export function SlopeChartOp({ out, spec }: { out: Dict; spec?: Dict }) {
  const metrics = out?.metrics || [];
  const m = metrics.find((x: Dict) => x.metric_id === spec?.metric) || metrics[0];
  const changes = (m?.slope_changes || []).filter((s: Dict) => s.available && n(s.change) != null);
  if (!changes.length) return null;
  const firstYear = changes[0].from_year, lastYear = changes[0].to_year;
  const rows = changes.map((s: Dict) => ({
    label: (out.companies || []).find((c: Dict) => c.code === s.code)?.name || s.code,
    from: n(s.from)!, to: n(s.to)!, change: n(s.change)!,
    changeUnit: s.change_unit === 'pp' ? '个百分点' : s.change_unit || m.unit,
  }));
  return <SlopeChart rows={rows} unit={m.unit} title={`${m.zh_name} · ${firstYear}→${lastYear} 变化`}
                     fromLabel={String(firstYear)} toLabel={String(lastYear)} />;
}

/* ---------- 快答变体：结果形状为 ex.result（groups/records 或 dupont 输出） ---------- */

/** 快答同业排名的箱线图：五数来自 groups[0]（后端已算），极值取排名明细的首末位（读取而非统计）。 */
export function BoxPlotQuickOp({ ex }: { ex: Dict }) {
  const g = (ex?.result?.groups || [])[0] || {};
  const records: Dict[] = ex?.result?.records || [];
  const stats = ex?.result?.view_stats || {};
  if (g.q1 == null || g.median == null || g.q3 == null || stats.min == null || stats.max == null || !records.length) return null;
  const row = {
    label: `${g.zh_name || ''}`, min: n(stats.min)!, q25: n(g.q1)!, median: n(g.median)!,
    q75: n(g.q3)!, max: n(stats.max)!, n: g.n ?? records.length,
  };
  return <BoxPlot rows={[row]} unit={g.unit} title={`同业箱线分布（${g.zh_name || ''}）`} />;
}

export function FactorTreeQuickOp({ ex }: { ex: Dict }) {
  const group = ex?.result?.groups?.[0] || {};
  return <FactorTreeOp out={{ ...group, kind: 'dupont', available: group.available }} />;
}

export function DivergingBarQuickOp({ ex }: { ex: Dict }) {
  const group = ex?.result?.groups?.[0] || {};
  return <DivergingBarOp out={{ ...group, kind: 'dupont', available: group.available, unit: 'percentage_point',
    labels: { net_profit_margin_parent: '归母净利率', asset_turnover: '总资产周转率', equity_multiplier: '权益乘数' } }} />;
}
