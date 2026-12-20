import { MAX_VIEW_DEPTH, MAX_VIEW_NODES, type ViewSet, type ViewSpec } from '../../lib/views';
import type { Execution, TaskId } from '../../types';
import { compareEmpty } from './CompareResult';
import { dupontAvailable } from './DupontResult';
import { compareMetricIds, isMultiCompany } from './LookupCompare';
import { lookupHasMetrics, trendMetricIds } from './LookupResult';
import { peerTargetAvailable } from './PeerResult';
import { isKnownView } from './registry';

const v = (component: ViewSpec['component'], extra: Partial<ViewSpec> = {}): ViewSpec => ({
  component,
  data: 'result',
  ...extra,
});

/**
 * 五种任务的默认展示方案（阶段 0：与重构前的页面逐项一致）。
 * 以后这些就是规则模式的“模板默认图”；模型给出的方案校验不通过时也回退到这里。
 */
const DEFAULTS: Record<TaskId, (ex: Execution) => ViewSet> = {
  peer_compare: (ex) => ({
    summary: peerTargetAvailable(ex)
      ? [v('peer_headline'), v('peer_stats'), v('rank_strip'), v('box_plot'), v('peer_notes')]
      : [v('peer_missing')],
    detail: [v('peer_table'), v('excluded')],
  }),
  dupont: (ex) => ({
    summary: dupontAvailable(ex)
      ? [v('dupont_headline'), v('dupont_stats'), v('waterfall'), v('factor_tree'), v('diverging_bar'), v('dupont_notes')]
      : [v('dupont_missing')],
    detail: [v('dupont_table')],
  }),
  screen: () => ({
    summary: [v('screen_headline'), v('funnel'), v('screen_notes')],
    detail: [v('screen_table'), v('excluded')],
  }),
  compare: (ex) => ({
    summary: compareEmpty(ex)
      ? [v('compare_empty'), v('compare_notes')]
      : [v('compare_headline'), v('compare_stats'), v('group_bars'), v('compare_notes')],
    detail: [v('compare_table'), v('excluded')],
  }),
  company_lookup: (ex) => {
    if (isMultiCompany(ex)) {
      // 多家公司对比：每个指标一张图，多年画折线、单年画条形；两张以上并排
      const ids = compareMetricIds(ex);
      const multiYear = (ex.plan.years || [ex.plan.year]).length > 1;
      const size = ids.length > 1 ? 'half' : 'full';
      const charts = ids.map((metric) => v(multiYear ? 'multi_line' : 'multi_bar', { metric, size }));
      return {
        summary: ids.length ? [v('cmp_headline'), v('grid', { children: charts })] : [v('lookup_missing')],
        detail: [v('cmp_table'), v('excluded')],
      };
    }
    if (!lookupHasMetrics(ex)) return { summary: [v('lookup_missing')], detail: [v('lookup_table')] };
    const trends = trendMetricIds(ex);
    const size = trends.length > 1 ? 'half' : 'full';
    const summary: ViewSpec[] = [v('lookup_headline'), v('lookup_stats')];
    if (trends.length) summary.push(v('grid', { children: trends.map((metric) => v('line', { metric, size })) }));
    return { summary, detail: [v('lookup_table')] };
  },
};

export function defaultViews(ex: Execution): ViewSet | null {
  const make = DEFAULTS[ex.plan.task as TaskId];
  return make ? make(ex) : null;
}

function flatten(views: ViewSpec[]): ViewSpec[] {
  return views.flatMap((spec) => [spec, ...flatten(spec.children || [])]);
}

/** 校验外部展示声明：结构、结果归属、指标、样本兼容性和嵌套上限均由程序检查。 */
export function validateViews(views: unknown, ex?: Execution): ViewSpec[] {
  if (!Array.isArray(views)) return [];
  const defaults = ex ? defaultViews(ex) : null;
  const allowed = defaults ? flatten([...defaults.summary, ...defaults.detail]) : null;
  const keys = new Set(['component', 'data', 'metric', 'size', 'children', 'mark']);
  let count = 0;
  const walk = (input: unknown, depth: number): ViewSpec[] => {
    if (!Array.isArray(input) || depth > MAX_VIEW_DEPTH) return [];
    const out: ViewSpec[] = [];
    for (const raw of input) {
      if (!raw || typeof raw !== 'object' || count >= MAX_VIEW_NODES) continue;
      const spec = raw as ViewSpec;
      if (Object.keys(raw).some((k) => !keys.has(k)) || !isKnownView(String(spec.component))) continue;
      if (spec.data != null && typeof spec.data !== 'string') continue;
      if (ex && spec.data !== 'result') continue;
      if (spec.metric != null && typeof spec.metric !== 'string') continue;
      if (spec.size != null && spec.size !== 'half' && spec.size !== 'full') continue;
      if (spec.children && spec.component !== 'grid') continue;
      if (allowed && !allowed.some((a) => a.component === spec.component && (a.metric || '') === (spec.metric || ''))) continue;
      const clean: ViewSpec = { component: spec.component, data: spec.data };
      if (spec.metric != null) clean.metric = spec.metric;
      if (spec.size) clean.size = spec.size;
      if (spec.mark) {
        const years = spec.mark.years;
        if (!Array.isArray(years) || years.some((y) => !Number.isInteger(y))) continue;
        clean.mark = { years: [...years], ...(spec.mark.label ? { label: String(spec.mark.label) } : {}) };
      }
      if (spec.children) {
        const children = walk(spec.children, depth + 1);
        if (!children.length) continue;
        clean.children = children;
      }
      out.push(clean);
      count += 1;
    }
    return out;
  };
  return walk(views, 1);
}
