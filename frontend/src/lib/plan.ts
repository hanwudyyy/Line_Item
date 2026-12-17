import type { CatalogApi } from './catalog';
import { EVENT_ZH, OP_ZH, unitSuffix } from './format';
import type { Dict } from '../types';

export interface PlanRow {
  label: string;
  value: string;
  source?: string; // explicit | default | inherited
}

const SUMMARY_ZH: Record<string, string> = {
  event_rate: '比较两组发生该变化的公司占比',
  mean_diff: '比较两组的平均变化幅度',
  list: '列出名单',
};

function src(fieldSources: Record<string, string> | undefined, ...keys: string[]): string | undefined {
  if (!fieldSources) return undefined;
  for (const k of keys) if (fieldSources[k]) return fieldSources[k];
  return undefined;
}

function condText(c: Dict, cat: CatalogApi): string {
  const m = cat.metric(c.metric);
  const th = c.threshold ?? c.threshold_pp;
  return `${m.zh_name} ${OP_ZH[c.op] || c.op} ${th}${unitSuffix(m.unit)}`;
}

export function peerScopeLabel(plan: Dict) {
  if (Array.isArray(plan.peer_codes)) return `自选 ${new Set(plan.peer_codes).size} 家公司`;
  return plan.sub_industry ? `细分行业 · ${plan.sub_industry}` : '当前行业全部公司';
}

/** Turn a validated plan into human-readable rows tagged with where each value came from. */
export function planRows(plan: Dict | null | undefined, cat: CatalogApi, fs?: Record<string, string>): PlanRow[] {
  if (!plan) return [];
  const rows: PlanRow[] = [];
  const task = plan.task;
  const industry = { label: '比较范围', value: `${plan.industry || '—'}`, source: src(fs, 'industry') };

  if (task === 'compare') {
    const gb = plan.group_by || {};
    const out = plan.outcome || {};
    const gm = cat.metric(gb.metric);
    const om = cat.metric(out.metric);
    const nextYear = Number(plan.year) + Number(out.horizon || 1);
    rows.push({ label: '基准年', value: `${plan.year} 年`, source: src(fs, 'year') });
    rows.push(industry);
    rows.push({ label: '分组依据', value: gm.zh_name, source: src(fs, 'group_by.metric') });
    rows.push({
      label: '观察组条件',
      value: `${gm.zh_name} ${OP_ZH[gb.op] || gb.op} ${gb.threshold_pp}${unitSuffix(gm.unit)}（其余公司为对照组）`,
      source: src(fs, 'group_by.threshold_pp', 'group_by.op'),
    });
    rows.push({
      label: '看什么结果',
      value: `${nextYear} 年${om.zh_name}是否${EVENT_ZH[out.event] || out.event}`,
      source: src(fs, 'outcome.metric', 'outcome.event'),
    });
    rows.push({ label: '统计方式', value: SUMMARY_ZH[plan.summary] || plan.summary, source: src(fs, 'summary') });
    if (plan.exclude_codes?.length)
      rows.push({ label: '剔除公司', value: plan.exclude_codes.map((c: string) => cat.companyLabel(c)).join('、') });
  } else if (task === 'peer_compare') {
    const m = cat.metric(plan.metric);
    rows.push({ label: '目标公司', value: cat.companyLabel(plan.company_code), source: src(fs, 'company_code') });
    rows.push({ label: '年份', value: `${plan.year} 年`, source: src(fs, 'year') });
    rows.push({
      label: '比较范围',
      value: `${peerScopeLabel(plan)}（${industry.value}）`,
      source: src(fs, 'peer_codes', 'sub_industry', 'industry'),
    });
    rows.push({ label: '比较指标', value: m.zh_name, source: src(fs, 'metric') });
    const orderSrc = src(fs, 'order');
    const isDefaultOrder = orderSrc === 'task_default' || orderSrc === 'default';
    rows.push({
      label: '排名方向',
      value:
        plan.order === 'asc'
          ? isDefaultOrder
            ? '按默认规则从低到高（数值越小排名越前）'
            : '从低到高（数值越小排名越前）'
          : isDefaultOrder
            ? '按默认规则从高到低（数值越大排名越前）'
            : '从高到低（数值越大排名越前）',
      source: orderSrc,
    });
  } else if (task === 'screen') {
    rows.push({ label: '年份', value: `${plan.year} 年`, source: src(fs, 'year') });
    rows.push(industry);
    (plan.conditions || []).forEach((c: Dict, i: number) =>
      rows.push({
        label: `条件 ${i + 1}`,
        value: condText(c, cat),
        source: src(fs, `conditions[${i}].threshold`, `conditions[${i}].metric`),
      }),
    );
    if (plan.sort_by?.metric)
      rows.push({
        label: '结果排序',
        value: `按${cat.metricName(plan.sort_by.metric)}${plan.sort_by.order === 'asc' ? '从低到高' : '从高到低'}`,
        source: src(fs, 'sort_by'),
      });
    if (plan.top_n) rows.push({ label: '只取前', value: `${plan.top_n} 家`, source: src(fs, 'top_n') });
  } else if (task === 'dupont') {
    const order = (plan.chain_order || []) as string[];
    rows.push({ label: '目标公司', value: cat.companyLabel(plan.company_code), source: src(fs, 'company_code') });
    rows.push({
      label: '对比年份',
      value: `${plan.base_year ?? Number(plan.year) - 1} 年 → ${plan.year} 年`,
      source: src(fs, 'base_year', 'year'),
    });
    rows.push({
      label: '拆解顺序',
      value: order.map((f) => cat.metricName(f)).join(' → ') || '默认',
      source: src(fs, 'chain_order'),
    });
  } else if (task === 'financial_checks') {
    rows.push({ label: '目标公司', value: cat.companyLabel(plan.company_code), source: src(fs, 'company_code') });
    rows.push({ label: '目标年', value: `${plan.year} 年`, source: src(fs, 'year') });
    rows.push({ label: '使用期间', value: `${Number(plan.year) - 2}–${plan.year} 年，前两年按项目使用` });
    rows.push({ label: '报表口径', value: '合并报表，净利润使用合并净利润' });
    rows.push({
      label: '固定五项',
      value: '增收不增利、利润升现金流降、应收增速高于营收、存货增速高于营收、负债率连续三年上升',
    });
    if (plan.focus) rows.push({ label: '本次重点', value: `展开第 ${plan.focus} 项依据，仍保留五项` });
  } else if (task === 'company_lookup') {
    const yrs = (plan.years || [plan.year]) as number[];
    rows.push({ label: '目标公司', value: cat.companyLabel(plan.company_code), source: src(fs, 'company_code') });
    rows.push({
      label: '年份',
      value: yrs.length > 1 ? `${yrs[0]}–${yrs[yrs.length - 1]} 年` : `${yrs[0]} 年`,
      source: src(fs, 'years', 'year'),
    });
    rows.push({
      label: '查询指标',
      value: ((plan.metrics || []) as string[]).map((m) => cat.metricName(m)).join('、'),
      source: src(fs, 'metrics'),
    });
  } else {
    rows.push({ label: '任务', value: String(task) });
  }
  return rows;
}

const FIELD_ZH: Record<string, string> = {
  year: '年份',
  base_year: '起始年',
  industry: '行业',
  company_code: '公司',
  peer_codes: '自选公司',
  sub_industry: '细分行业',
  metric: '指标',
  metrics: '指标',
  years: '年份',
  order: '排序方向',
  chain_order: '拆解顺序',
  conditions: '筛选条件',
  sort_by: '排序',
  top_n: '数量上限',
  focus: '重点查看项目',
  'group_by.threshold_pp': '分组门槛',
  'group_by.op': '比较方式',
  'group_by.metric': '分组指标',
  'outcome.metric': '结果指标',
  'outcome.event': '结果方向',
  summary: '统计方式',
};

export function diffText(d: { field: string; old: unknown; new: unknown }, cat: CatalogApi): { field: string; from: string; to: string } {
  const fmt = (v: unknown): string => {
    if (v === null || v === undefined) return '—';
    if (Array.isArray(v)) return v.map(fmt).join('、');
    if (typeof v === 'object') return JSON.stringify(v);
    const s = String(v);
    if (d.field === 'company_code' || d.field === 'peer_codes') return cat.companyLabel(s);
    if (/metric|chain_order|metrics/.test(d.field)) return cat.metricName(s);
    if (d.field.includes('op')) return OP_ZH[s] || s;
    if (d.field.includes('event')) return EVENT_ZH[s] || s;
    return s;
  };
  return { field: FIELD_ZH[d.field] || d.field, from: fmt(d.old), to: fmt(d.new) };
}

export function formulaList(formulas: Record<string, string> | undefined, cat: CatalogApi) {
  return Object.entries(formulas || {}).map(([id, f]) => ({ id, name: cat.metricName(id), formula: f }));
}

/** A compact, scannable title for sidebars and history: who · what · when. */
export function shortTitle(plan: Dict | null | undefined, cat: CatalogApi): string | null {
  if (!plan || !plan.task) return null;
  const co = plan.company_code ? cat.companyName(plan.company_code) : '';
  switch (plan.task) {
    case 'peer_compare':
      return [co, cat.metricName(plan.metric), `${plan.year}`, plan.sub_industry || (plan.peer_codes && peerScopeLabel(plan))].filter(Boolean).join(' · ');
    case 'financial_checks':
      return [co, '五项财务变化', plan.year].filter(Boolean).join(' · ');
    case 'company_lookup': {
      const yrs = (plan.years || [plan.year]) as number[];
      const span = yrs.length > 1 ? `${yrs[0]}–${yrs[yrs.length - 1]}` : `${yrs[0]}`;
      const ms = ((plan.metrics || []) as string[]).map((m) => cat.metricName(m));
      const what = ms.length > 2 ? `${ms.slice(0, 2).join('、')} 等 ${ms.length} 项` : ms.join('、');
      return [co, what, span].filter(Boolean).join(' · ');
    }
    case 'dupont':
      return [co, 'ROE 杜邦拆解', `${plan.base_year ?? Number(plan.year) - 1}→${plan.year}`].filter(Boolean).join(' · ');
    case 'screen': {
      const conds = ((plan.conditions || []) as Dict[]).map((c) => {
        const m = cat.metric(c.metric);
        const op = ({ gt: '>', ge: '≥', lt: '<', le: '≤' } as Record<string, string>)[c.op] || c.op;
        return `${m.zh_name}${op}${c.threshold ?? c.threshold_pp}${m.unit === '%' ? '%' : ''}`;
      });
      return [`${plan.year} 筛选`, conds.join('、')].filter(Boolean).join(' · ');
    }
    case 'compare': {
      const gb = plan.group_by || {};
      const out = plan.outcome || {};
      return `${plan.year} · 按${cat.metricName(gb.metric)}分组 · 看次年${cat.metricName(out.metric)}`;
    }
    default:
      return null;
  }
}
