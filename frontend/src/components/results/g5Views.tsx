/**
 * G5-2R3 第一批视图：FactorTree、Dumbbell、PeriodHeatmap、QuantileBand、RankPath、SmallMultiples。
 *
 * 全部为纯展示组件：输入为后端已计算结果（分位数、贡献、排名均由可信计算层生成），
 * 声明输入形状/单位/期间/最小样本量；含单位、图例、悬浮明细（title）与数据出处。
 */
import React from 'react';
import type { Dict } from '../../types';

const W = 720;
const H = 240;
const fmt = (v: number, digits = 2) => (Number.isFinite(v) ? Number(v.toFixed(digits)).toString() : '缺失');

function Frame({ title, note, children, table }: { title: string; note?: string; children: React.ReactNode; table?: React.ReactNode }) {
  return (
    <figure className="chart chart-wide">
      <figcaption className="chart-title">{title}{note && <span className="muted small"> · {note}</span>}</figcaption>
      {children}
      {table && <details className="chart-table"><summary>等价数据表</summary>{table}</details>}
    </figure>
  );
}

/* ---------- 1. Factor Tree 因子分解树 ---------- */
export interface FactorNode {
  id: string;
  label: string;
  op?: 'mul' | 'add' | 'sub';
  base?: number | null;
  curr?: number | null;
  contribution?: number | null;
  valueUnit?: string;
  contributionUnit?: string;
  children?: FactorNode[];
}

/** 因子树：多层公式；节点列基期/本期/贡献；乘法与加减关系明确标注；支持展开折叠。 */
export function FactorTreeView({ root, unit = '', title }: { root: FactorNode; unit?: string; title: string }) {
  const [collapsed, setCollapsed] = React.useState<Record<string, boolean>>({});
  const flatten = (node: FactorNode): FactorNode[] => [node, ...(node.children || []).flatMap(flatten)];
  const renderNode = (n: FactorNode, depth: number): React.ReactNode => {
    const kids = n.children || [];
    const isCollapsed = collapsed[n.id];
    return (
      <li key={n.id} className="ft-node">
        <div className="ft-row" style={{ paddingLeft: depth * 22 }}>
          {kids.length > 0 && (
            <button type="button" className="link-btn small" aria-expanded={!isCollapsed}
                    aria-label={isCollapsed ? `展开${n.label}` : `折叠${n.label}`}
                    onClick={() => setCollapsed((c) => ({ ...c, [n.id]: !c[n.id] }))}>
              {isCollapsed ? '▸' : '▾'}
            </button>
          )}
          <span className="ft-label" title={n.op === 'mul' ? '乘法关系' : n.op === 'add' ? '加法关系' : n.op === 'sub' ? '减法关系（负向贡献）' : ''}>
            {n.label}{n.op && <span className="muted small">（{n.op === 'mul' ? '×' : n.op === 'sub' ? '−' : '+'}）</span>}
          </span>
          <span className="ft-vals muted small">
            {n.base != null && <>基期 {fmt(n.base)}{n.valueUnit ?? unit} </>}
            {n.curr != null && <>本期 {fmt(n.curr)}{n.valueUnit ?? unit} </>}
            {n.contribution != null && <b title="对总变化的贡献">贡献 {n.contribution >= 0 ? '+' : '−'}{fmt(Math.abs(n.contribution))}{n.contributionUnit ?? unit}</b>}
          </span>
        </div>
        {!isCollapsed && kids.length > 0 && <ul className="ft-children">{kids.map((k) => renderNode(k, depth + 1))}</ul>}
      </li>
    );
  };
  return (
    <Frame title={title} note="展开/折叠查看公式层级；原值与贡献单位分别标明" table={
      <table><thead><tr><th>因子</th><th>关系</th><th>基期</th><th>本期</th><th>贡献</th></tr></thead>
        <tbody>{flatten(root).map((n) => <tr key={n.id}><td>{n.label}</td><td>{n.op === 'mul' ? '乘法 ×' : n.op === 'sub' ? '减法 −' : '加法 +'}</td>
          <td>{n.base != null ? `${fmt(n.base)}${n.valueUnit ?? unit}` : '—'}</td><td>{n.curr != null ? `${fmt(n.curr)}${n.valueUnit ?? unit}` : '—'}</td>
          <td>{n.contribution != null ? `${n.contribution >= 0 ? '+' : '−'}${fmt(Math.abs(n.contribution))}${n.contributionUnit ?? unit}` : '—'}</td></tr>)}</tbody></table>
    }>
      <ul className="factor-tree" role="tree">{renderNode(root, 0)}</ul>
    </Frame>
  );
}

/* ---------- 2. Dumbbell 哑铃图 ---------- */
export interface DumbbellRow {
  label: string;
  from: number;
  to: number;
  difference: number;
  unit?: string;
  differenceUnit?: string;
  fromLabel?: string;
  toLabel?: string;
}

/** 哑铃图：两家公司多指标或同公司两期差异；标注基准端/目标端与带方向差额；异单位分面由调用方拆分。 */
export function DumbbellChart({ rows, unit = '', title, fromLabel = '基准', toLabel = '目标' }: {
  rows: DumbbellRow[]; unit?: string; title: string; fromLabel?: string; toLabel?: string;
}) {
  const lo = Math.min(...rows.flatMap((r) => [r.from, r.to]));
  const hi = Math.max(...rows.flatMap((r) => [r.from, r.to]));
  const span = hi - lo || 1;
  const x = (v: number) => 70 + ((v - lo) / span) * (W - 160);
  return (
    <Frame title={title} note={`${fromLabel} → ${toLabel}；差额保留方向`} table={
      <table><thead><tr><th>项目</th><th>{fromLabel}</th><th>{toLabel}</th><th>差额</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.label}><td>{r.label}</td><td>{fmt(r.from)}{r.unit ?? unit}</td><td>{fmt(r.to)}{r.unit ?? unit}</td><td>{r.difference >= 0 ? '+' : '−'}{fmt(Math.abs(r.difference))}{r.differenceUnit ?? r.unit ?? unit}</td></tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${rows.length * 44 + 30}`} role="img" aria-label={title}>
        {rows.map((r, i) => {
          const y = i * 44 + 30;
          const diff = r.difference;
          return (
            <g key={r.label}>
              <text x={64} y={y + 4} textAnchor="end" className="c-label">{r.label}</text>
              <line x1={x(r.from)} x2={x(r.to)} y1={y} y2={y} className="c-connector" />
              <circle cx={x(r.from)} cy={y} r={6} className="c-wf-total"><title>{`${r.label} ${fromLabel}：${fmt(r.from)}${unit}`}</title></circle>
              <circle cx={x(r.to)} cy={y} r={6} className={diff >= 0 ? 'c-wf-up' : 'c-wf-down'}>
                <title>{`${r.label} ${toLabel}：${fmt(r.to)}${r.unit ?? unit}（差额 ${diff >= 0 ? '+' : '−'}${fmt(Math.abs(diff))}${r.differenceUnit ?? r.unit ?? unit}）`}</title>
              </circle>
              <text x={x(r.to) + 10} y={y + 4} className="c-val">{diff >= 0 ? '+' : '−'}{fmt(Math.abs(diff))}{r.differenceUnit ?? r.unit ?? unit}</text>
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}

/* ---------- 3. Period Heatmap 季度热力图 ---------- */
export interface PeriodCell {
  year: number;
  quarter: number;
  value: number | null;
  reason?: string;
}

/** 季度热力图：年 × 财季矩阵；缺失用独立纹理（斜线）而非零；变化量色阶以零居中；保留数值表。 */
export function PeriodHeatmap({ cells, unit = '', title, fiscal = true }: {
  cells: PeriodCell[]; unit?: string; title: string; fiscal?: boolean;
}) {
  const years = [...new Set(cells.map((c) => c.year))].sort();
  const vals = cells.map((c) => c.value).filter((v): v is number => v != null);
  const maxAbs = Math.max(...vals.map(Math.abs), 1e-9);
  const get = (y: number, q: number) => cells.find((c) => c.year === y && c.quarter === q);
  return (
    <Frame title={title} note={`${fiscal ? '财季' : '自然季'}；斜线为缺失（不按零计）`} table={
      <table><thead><tr><th>年份</th>{[1, 2, 3, 4].map((q) => <th key={q}>Q{q}</th>)}</tr></thead>
        <tbody>{years.map((y) => <tr key={y}><td>{y}</td>{[1, 2, 3, 4].map((q) => <td key={q}>{get(y, q)?.value != null ? fmt(get(y, q)!.value!) : '缺失'}</td>)}</tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${years.length * 40 + 40}`} role="img" aria-label={title}>
        <defs>
          <pattern id="g5-missing" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="var(--bg-card, #fff)" />
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--line, #ccc)" strokeWidth="2" />
          </pattern>
        </defs>
        {[1, 2, 3, 4].map((q) => <text key={q} x={70 + (q - 1) * 150 + 60} y={18} className="c-label">Q{q}</text>)}
        {years.map((y, yi) => (
          <g key={y}>
            <text x={60} y={yi * 40 + 52} textAnchor="end" className="c-label">{y}</text>
            {[1, 2, 3, 4].map((q) => {
              const c = get(y, q);
              const v = c?.value;
              const intensity = v == null ? 0 : Math.min(Math.abs(v) / maxAbs, 1);
              const fill = v == null ? 'url(#g5-missing)' : v >= 0 ? `rgba(70, 90, 200, ${0.12 + intensity * 0.75})` : `rgba(190, 70, 60, ${0.12 + intensity * 0.75})`;
              return (
                <g key={q}>
                  <rect x={70 + (q - 1) * 150} y={yi * 40 + 28} width={140} height={32} rx={4} fill={fill} stroke="var(--line, #ddd)">
                    <title>{c ? `${y} Q${q}：${v != null ? fmt(v) + unit : `缺失（${c.reason || '未披露'}）`}` : `${y} Q${q}：缺失`}</title>
                  </rect>
                  <text x={70 + (q - 1) * 150 + 70} y={yi * 40 + 49} textAnchor="middle" className="c-val">
                    {v != null ? fmt(v) : '—'}
                  </text>
                </g>
              );
            })}
          </g>
        ))}
      </svg>
    </Frame>
  );
}

/* ---------- 4. Quantile Band 同业分位带 ---------- */
export interface BandPoint {
  period: string;
  median: number | null;
  q25: number | null;
  q75: number | null;
  target: number | null;
  n: number;
  sampleNote?: string;
}

/** 同业分位带：行业中位数与 25%–75% 区间带，目标公司走势叠加；每期标有效样本量与样本口径。 */
export function QuantileBand({ points, unit = '', title }: { points: BandPoint[]; unit?: string; title: string }) {
  const valid = points.filter((p) => p.median != null && p.q25 != null && p.q75 != null);
  if (!valid.length) return null;
  const all = valid.flatMap((p) => [p.q25!, p.q75!, p.median!, ...(p.target != null ? [p.target] : [])]);
  const lo = Math.min(...all);
  const hi = Math.max(...all);
  const span = hi - lo || 1;
  const x = (i: number) => 60 + (i / Math.max(valid.length - 1, 1)) * (W - 120);
  const y = (v: number) => H - 30 - ((v - lo) / span) * (H - 60);
  const area = valid.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i)},${y(p.q75!)}`).join(' ') +
    valid.slice().reverse().map((p, i) => `L${x(valid.length - 1 - i)},${y(p.q25!)}`).join(' ') + ' Z';
  const medianLine = valid.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(i)},${y(p.median!)}`).join(' ');
  const targetLine = valid.filter((p) => p.target != null).map((p) => `${valid.indexOf(p) === 0 ? 'M' : 'L'}${x(valid.indexOf(p))},${y(p.target!)}`).join(' ');
  return (
    <Frame title={title} note="阴影为 25%–75% 区间，中线为中位数，点线为目标公司" table={
      <table><thead><tr><th>期间</th><th>中位数</th><th>Q25</th><th>Q75</th><th>目标公司</th><th>有效样本</th></tr></thead>
        <tbody>{points.map((p) => <tr key={p.period}><td>{p.period}</td><td>{p.median != null ? fmt(p.median) : '缺失'}</td><td>{p.q25 != null ? fmt(p.q25) : '—'}</td><td>{p.q75 != null ? fmt(p.q75) : '—'}</td><td>{p.target != null ? fmt(p.target) : '—'}</td><td>{p.n}</td></tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        <path d={area} className="c-band" fill="rgba(100,100,180,0.15)" />
        <path d={medianLine} fill="none" stroke="var(--fg, #333)" strokeWidth={2} />
        {targetLine && <path d={targetLine} fill="none" stroke="var(--accent, #46a)" strokeWidth={2} strokeDasharray="4 3" />}
        {valid.map((p, i) => (
          <text key={p.period} x={x(i)} y={H - 8} textAnchor="middle" className="c-tick">
            {p.period}
            <title>{`${p.period}：中位数 ${fmt(p.median!)}${unit}，区间 ${fmt(p.q25!)}–${fmt(p.q75!)}${unit}，有效样本 ${p.n} 家${p.sampleNote ? `（${p.sampleNote}）` : ''}`}</title>
          </text>
        ))}
      </svg>
    </Frame>
  );
}

/* ---------- 5. Rank Path 排名轨迹 ---------- */
export interface RankSeries {
  label: string;
  points: { period: string; rank: number | null; n: number; tied?: boolean }[];
}

/** 排名轨迹：多家公司历年排名（排名越低越靠前由调用方统一为名次数值）；并列标注、样本量变化、缺失断线。 */
export function RankPath({ series, title }: { series: RankSeries[]; title: string }) {
  const all = series.flatMap((s) => s.points);
  const maxRank = Math.max(...all.map((p) => p.rank ?? 1), 1);
  const maxN = Math.max(...all.map((p) => p.n), 1);
  const periods = [...new Set(all.map((p) => p.period))].sort();
  const x = (p: string) => 70 + (periods.indexOf(p) / Math.max(periods.length - 1, 1)) * (W - 140);
  const y = (r: number) => 24 + ((r - 1) / Math.max(maxRank - 1, 1)) * (H - 70);
  const colors = ['#46a', '#a64', '#4a6', '#a4a', '#68a'];
  return (
    <Frame title={title} note="名次 1 为最前；断线为缺失期间；悬停看名次/样本量/并列" table={
      <table><thead><tr><th>公司</th>{periods.map((p) => <th key={p}>{p}</th>)}</tr></thead>
        <tbody>{series.map((s) => <tr key={s.label}><td>{s.label}</td>{periods.map((p) => {
          const pt = s.points.find((q) => q.period === p);
          return <td key={p}>{pt?.rank != null ? `${pt.rank}/${pt.n}${pt.tied ? '（并列）' : ''}` : '缺失'}</td>;
        })}</tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        {series.map((s, si) => {
          const pts = s.points.filter((p) => p.rank != null);
          // 缺失期间断线：按连续段分别连线
          const segments: typeof pts[] = [];
          let cur: typeof pts = [];
          for (const p of s.points) {
            if (p.rank != null) cur.push(p);
            else if (cur.length) { segments.push(cur); cur = []; }
          }
          if (cur.length) segments.push(cur);
          return (
            <g key={s.label}>
              {segments.map((seg, gi) => (
                <path key={gi} fill="none" stroke={colors[si % colors.length]} strokeWidth={2}
                      d={seg.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(p.period)},${y(p.rank!)}`).join(' ')} />
              ))}
              {pts.map((p) => (
                <circle key={p.period} cx={x(p.period)} cy={y(p.rank!)} r={4} fill={colors[si % colors.length]}>
                  <title>{`${s.label} ${p.period}：第 ${p.rank} 名 / ${p.n} 家${p.tied ? '（并列）' : ''}`}</title>
                </circle>
              ))}
              <text x={W - 60} y={y(pts[pts.length - 1]?.rank ?? 1)} className="c-label">{s.label}</text>
            </g>
          );
        })}
        {periods.map((p) => <text key={p} x={x(p)} y={H - 12} textAnchor="middle" className="c-tick">{p}</text>)}
      </svg>
    </Frame>
  );
}

/* ---------- 6. Small Multiples 分面小图 ---------- */
export interface SmallSeries {
  label: string;
  points: { period: string; value: number | null }[];
}

/** 分面小图：多公司同指标或多指标长期趋势；同单位共享刻度，异单位由调用方分面并标明独立刻度。 */
export function SmallMultiples({ series, unit = '', title, sharedScale = true }: {
  series: SmallSeries[]; unit?: string; title: string; sharedScale?: boolean;
}) {
  const periods = [...new Set(series.flatMap((s) => s.points.map((p) => p.period)))].sort();
  const globalVals = series.flatMap((s) => s.points.map((p) => p.value)).filter((v): v is number => v != null);
  const gLo = Math.min(...globalVals, 0);
  const gHi = Math.max(...globalVals, 1e-9);
  const perRow = 2;
  const cw = (W - 40) / perRow;
  const ch = 130;
  return (
    <Frame title={title} note={sharedScale ? '各小图共享同一刻度' : '各小图独立刻度（异单位）'}>
      <svg viewBox={`0 0 ${W} ${Math.ceil(series.length / perRow) * (ch + 30)}`} role="img" aria-label={title}>
        {series.map((s, si) => {
          const ox = 20 + (si % perRow) * cw;
          const oy = Math.floor(si / perRow) * (ch + 30);
          const vals = s.points.map((p) => p.value).filter((v): v is number => v != null);
          const lo = sharedScale ? gLo : Math.min(...vals, 0);
          const hi = sharedScale ? gHi : Math.max(...vals, 1e-9);
          const x = (p: string) => ox + 10 + (periods.indexOf(p) / Math.max(periods.length - 1, 1)) * (cw - 40);
          const y = (v: number) => oy + ch - 20 - ((v - lo) / (hi - lo || 1)) * (ch - 40);
          return (
            <g key={s.label}>
              <text x={ox + 10} y={oy + 14} className="c-label">{s.label}{unit}</text>
              <rect x={ox} y={oy + 20} width={cw - 20} height={ch - 30} fill="none" stroke="var(--line, #eee)" />
              {s.points.filter((p) => p.value != null).map((p, i, arr) => (
                i > 0 && arr[i - 1] && (
                  <line key={p.period} x1={x(arr[i - 1].period)} y1={y(arr[i - 1].value!)} x2={x(p.period)} y2={y(p.value!)}
                        stroke="#46a" strokeWidth={1.5}><title>{`${s.label} ${p.period}：${fmt(p.value!)}${unit}`}</title></line>
                )
              ))}
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}

/* ---------- 7. Box Plot 箱线图 ---------- */
export interface BoxRow {
  label: string;
  min: number;
  q25: number;
  median: number;
  q75: number;
  max: number;
  n: number;
}

/** 箱线图：五数概括 + 有效样本量；离群值单独点出（由后端提供，前端不自行计算）。 */
export function BoxPlot({ rows, unit = '', title, outliers = {} }: {
  rows: BoxRow[]; unit?: string; title: string; outliers?: Record<string, number[]>;
}) {
  const all = rows.flatMap((r) => [r.min, r.max]);
  const lo = Math.min(...all);
  const hi = Math.max(...all);
  const y = (v: number) => H - 30 - ((v - lo) / (hi - lo || 1)) * (H - 60);
  const slot = (W - 80) / rows.length;
  return (
    <Frame title={title} note="箱体为 25%–75%，中线为中位数，须线为极值；悬停看五数与样本量" table={
      <table><thead><tr><th>组</th><th>最小</th><th>Q25</th><th>中位数</th><th>Q75</th><th>最大</th><th>样本</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.label}><td>{r.label}</td><td>{fmt(r.min)}</td><td>{fmt(r.q25)}</td><td>{fmt(r.median)}</td><td>{fmt(r.q75)}</td><td>{fmt(r.max)}</td><td>{r.n}</td></tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        {rows.map((r, i) => {
          const cx = 60 + slot * i + slot / 2;
          const bw = Math.min(60, slot * 0.5);
          return (
            <g key={r.label}>
              <line x1={cx} x2={cx} y1={y(r.min)} y2={y(r.max)} stroke="var(--fg, #333)" />
              <rect x={cx - bw / 2} y={y(r.q75)} width={bw} height={Math.max(2, y(r.q25) - y(r.q75))}
                    fill="rgba(100,100,180,0.2)" stroke="var(--fg, #333)">
                <title>{`${r.label}：Q25 ${fmt(r.q25)} / 中位 ${fmt(r.median)} / Q75 ${fmt(r.q75)}${unit}，样本 ${r.n}`}</title>
              </rect>
              <line x1={cx - bw / 2} x2={cx + bw / 2} y1={y(r.median)} y2={y(r.median)} stroke="var(--fg, #333)" strokeWidth={2} />
              {(outliers[r.label] || []).map((v, j) => <circle key={j} cx={cx} cy={y(v)} r={3} fill="#a64"><title>离群值 {fmt(v)}{unit}</title></circle>)}
              <text x={cx} y={H - 10} textAnchor="middle" className="c-tick">{r.label}</text>
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}

/* ---------- 8. Diverging Bar 正负贡献条形图 ---------- */
export interface DivergingRow {
  label: string;
  value: number;
  note?: string;
}

/** 正负贡献条形图：以零为中心，正负分色；总差额为零时各项抵消关系一眼可见。 */
export function DivergingBar({ rows, unit = '', title }: { rows: DivergingRow[]; unit?: string; title: string }) {
  const maxAbs = Math.max(...rows.map((r) => Math.abs(r.value)), 1e-9);
  const zeroX = W / 2;
  const scale = (W / 2 - 100) / maxAbs;
  const sorted = [...rows].sort((a, b) => Math.abs(b.value) - Math.abs(a.value));
  return (
    <Frame title={title} note="零线居中；左负右正；按绝对贡献排序" table={
      <table><thead><tr><th>因素</th><th>贡献</th></tr></thead>
        <tbody>{sorted.map((r) => <tr key={r.label}><td>{r.label}</td><td>{r.value >= 0 ? '+' : '−'}{fmt(Math.abs(r.value))}{unit}</td></tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${sorted.length * 34 + 20}`} role="img" aria-label={title}>
        <line x1={zeroX} x2={zeroX} y1={10} y2={sorted.length * 34 + 10} stroke="var(--fg, #333)" />
        {sorted.map((r, i) => {
          const y = i * 34 + 20;
          const w = Math.abs(r.value) * scale;
          const x = r.value >= 0 ? zeroX : zeroX - w;
          return (
            <g key={r.label}>
              <text x={zeroX - 100} y={y + 10} textAnchor="end" className="c-label">{r.label}</text>
              <rect x={x} y={y} width={Math.max(w, 2)} height={20} rx={3} className={r.value >= 0 ? 'c-wf-up' : 'c-wf-down'}>
                <title>{`${r.label}：${r.value >= 0 ? '+' : '−'}${fmt(Math.abs(r.value))}${unit}${r.note ? `（${r.note}）` : ''}`}</title>
              </rect>
              <text x={r.value >= 0 ? x + w + 8 : x - 8} y={y + 14} textAnchor={r.value >= 0 ? 'start' : 'end'} className="c-val">
                {r.value >= 0 ? '+' : '−'}{fmt(Math.abs(r.value))}{unit}
              </text>
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}

/* ---------- 9. Stacked Bar 堆叠结构图 ---------- */
export interface StackRow {
  label: string;
  parts: { name: string; value: number | null }[];
}

/** 堆叠结构图：构成占比；缺失分项用独立纹理且不当作零；负值分项单独列示不堆叠。 */
export function StackedBar({ rows, unit = '', title }: { rows: StackRow[]; unit?: string; title: string }) {
  const names = [...new Set(rows.flatMap((r) => r.parts.map((p) => p.name)))];
  const colors = ['#46a', '#a64', '#4a6', '#a4a', '#68a', '#a86'];
  const slot = (W - 80) / rows.length;
  const positive = Math.max(...rows.map((r) => r.parts.reduce((s, p) => s + Math.max(p.value ?? 0, 0), 0)), 1);
  const negative = Math.max(...rows.map((r) => r.parts.reduce((s, p) => s + Math.abs(Math.min(p.value ?? 0, 0)), 0)), 0);
  const scale = (H - 90) / (positive + negative || 1);
  const zeroY = 30 + positive * scale;
  return (
    <Frame title={title} note="数值为后端计算的内部构成比例；负项从同一零线向下，缺失不按零" table={
      <table><thead><tr><th>组</th>{names.map((n) => <th key={n}>{n}</th>)}</tr></thead>
        <tbody>{rows.map((r) => <tr key={r.label}><td>{r.label}</td>{names.map((n) => <td key={n}>{r.parts.find((p) => p.name === n)?.value != null ? `${fmt(r.parts.find((p) => p.name === n)!.value!)}${unit}` : '缺失'}</td>)}</tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        <line x1={50} x2={W - 20} y1={zeroY} y2={zeroY} stroke="var(--fg, #333)" />
        {rows.map((r, i) => {
          const x = 60 + slot * i + slot * 0.2;
          const bw = slot * 0.6;
          let above = 0, below = 0;
          return (
            <g key={r.label}>
              {r.parts.map((p) => {
                if (p.value == null) return null;
                const h = Math.abs(p.value) * scale;
                const yy = p.value >= 0 ? zeroY - above - h : zeroY + below;
                if (p.value >= 0) above += h; else below += h;
                const ci = names.indexOf(p.name);
                return (
                  <rect key={p.name} x={x} y={yy} width={bw} height={Math.max(h, 1)} fill={colors[ci % colors.length]} opacity={0.85}>
                    <title>{`${r.label} ${p.name}：${fmt(p.value)}${unit}（已披露期间费用内部构成）`}</title>
                  </rect>
                );
              })}
              {r.parts.some((p) => p.value == null) && (
                <text x={x + bw / 2} y={H - 36} textAnchor="middle" className="c-note">含缺失分项</text>
              )}
              <text x={x + bw / 2} y={H - 10} textAnchor="middle" className="c-tick">{r.label}</text>
            </g>
          );
        })}
        {names.map((n, i) => (
          <g key={n}>
            <rect x={60 + i * 110} y={6} width={10} height={10} fill={colors[i % colors.length]} />
            <text x={74 + i * 110} y={15} className="c-tick">{n}</text>
          </g>
        ))}
      </svg>
    </Frame>
  );
}

/* ---------- 10. Indexed Trend 基期标准化走势 ---------- */
export interface IndexedSeries {
  label: string;
  points: { period: string; value: number | null }[];
}

/** 基期标准化走势：后端按共同有效基期计算指数；基期缺失或非正的公司不进入图中。 */
export function IndexedTrend({ series, title }: { series: IndexedSeries[]; title: string }) {
  const periods = [...new Set(series.flatMap((s) => s.points.map((p) => p.period)))].sort();
  const normalized = series.map((s) => ({ label: s.label, points: s.points.map((p) => ({ ...p, iv: p.value })) }));
  const all = normalized.flatMap((s) => s.points.map((p) => p.iv)).filter((v): v is number => v != null);
  const lo = Math.min(...all, 100);
  const hi = Math.max(...all, 100);
  const x = (p: string) => 60 + (periods.indexOf(p) / Math.max(periods.length - 1, 1)) * (W - 120);
  const y = (v: number) => H - 30 - ((v - lo) / (hi - lo || 1)) * (H - 60);
  const colors = ['#46a', '#a64', '#4a6', '#a4a', '#68a'];
  return (
    <Frame title={title} note="共同基期 = 100（后端计算）；比较相对变化而非绝对规模" table={
      <table><thead><tr><th>公司</th>{periods.map((p) => <th key={p}>{p}</th>)}</tr></thead>
        <tbody>{normalized.map((s) => <tr key={s.label}><td>{s.label}</td>{periods.map((p) => <td key={p}>{s.points.find((q) => q.period === p)?.iv != null ? fmt(s.points.find((q) => q.period === p)!.iv!, 1) : '缺失'}</td>)}</tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        <line x1={60} x2={W - 60} y1={y(100)} y2={y(100)} stroke="var(--line, #ccc)" strokeDasharray="4 3" />
        {normalized.map((s, si) => {
          const pts = s.points.filter((p) => p.iv != null);
          return (
            <g key={s.label}>
              <path fill="none" stroke={colors[si % colors.length]} strokeWidth={2}
                    d={pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${x(p.period)},${y(p.iv!)}`).join(' ')} />
              {pts.map((p) => <circle key={p.period} cx={x(p.period)} cy={y(p.iv!)} r={3} fill={colors[si % colors.length]}>
                <title>{`${s.label} ${p.period}：指数 ${fmt(p.iv!, 1)}（基期 100）`}</title></circle>)}
              <text x={W - 55} y={y(pts[pts.length - 1]?.iv ?? 100)} className="c-label">{s.label}</text>
            </g>
          );
        })}
        {periods.map((p) => <text key={p} x={x(p)} y={H - 8} textAnchor="middle" className="c-tick">{p}</text>)}
      </svg>
    </Frame>
  );
}

/* ---------- 11. Histogram 直方分布图 ---------- */
export interface HistBin {
  lo: number;
  hi: number;
  count: number;
}

/** 直方分布图：分箱与频数由后端计算；标注分箱边界与有效样本量。 */
export function Histogram({ bins, unit = '', title, n }: { bins: HistBin[]; unit?: string; title: string; n: number }) {
  const maxC = Math.max(...bins.map((b) => b.count), 1);
  const slot = (W - 80) / bins.length;
  return (
    <Frame title={title} note={`有效样本 ${n} 家；分箱与频数由后端计算`} table={
      <table><thead><tr><th>区间</th><th>频数</th></tr></thead>
        <tbody>{bins.map((b, i) => <tr key={i}><td>{fmt(b.lo, 1)} – {fmt(b.hi, 1)}{unit}</td><td>{b.count}</td></tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        {bins.map((b, i) => {
          const h = (b.count / maxC) * (H - 70);
          return (
            <g key={i}>
              <rect x={60 + i * slot + 2} y={H - 30 - h} width={slot - 4} height={h} className="c-wf-total">
                <title>{`${fmt(b.lo, 1)}–${fmt(b.hi, 1)}${unit}：${b.count} 家`}</title>
              </rect>
              <text x={60 + i * slot + slot / 2} y={H - 10} textAnchor="middle" className="c-tick">{fmt(b.lo, 1)}</text>
            </g>
          );
        })}
      </svg>
    </Frame>
  );
}

/* ---------- 12. Slope Chart 斜率图 ---------- */
export interface SlopeRow {
  label: string;
  from: number;
  to: number;
  change: number;
  changeUnit?: string;
}

/** 斜率图：两期/两组间的排名或数值变化；交叉线条显示反转；标注起终值与方向。 */
export function SlopeChart({ rows, unit = '', title, fromLabel, toLabel }: {
  rows: SlopeRow[]; unit?: string; title: string; fromLabel: string; toLabel: string;
}) {
  const all = rows.flatMap((r) => [r.from, r.to]);
  const lo = Math.min(...all);
  const hi = Math.max(...all);
  const y = (v: number) => H - 30 - ((v - lo) / (hi - lo || 1)) * (H - 60);
  return (
    <Frame title={title} note={`${fromLabel} → ${toLabel}；交叉表示反转`} table={
      <table><thead><tr><th>项目</th><th>{fromLabel}</th><th>{toLabel}</th><th>变化</th></tr></thead>
        <tbody>{rows.map((r) => <tr key={r.label}><td>{r.label}</td><td>{fmt(r.from)}</td><td>{fmt(r.to)}</td><td>{r.change >= 0 ? '+' : '−'}{fmt(Math.abs(r.change))}{r.changeUnit ?? unit}</td></tr>)}</tbody></table>
    }>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={title}>
        {rows.map((r) => {
          const diff = r.change;
          return (
            <g key={r.label}>
              <line x1={180} y1={y(r.from)} x2={W - 180} y2={y(r.to)} stroke={diff >= 0 ? '#46a' : '#a64'} strokeWidth={2}>
                <title>{`${r.label}：${fmt(r.from)} → ${fmt(r.to)}${unit}（${diff >= 0 ? '+' : '−'}${fmt(Math.abs(diff))}${r.changeUnit ?? unit}）`}</title>
              </line>
              <text x={176} y={y(r.from) + 4} textAnchor="end" className="c-label">{r.label} {fmt(r.from)}</text>
              <text x={W - 172} y={y(r.to) + 4} className="c-label">{fmt(r.to)}</text>
            </g>
          );
        })}
        <text x={180} y={H - 4} textAnchor="middle" className="c-tick">{fromLabel}</text>
        <text x={W - 180} y={H - 4} textAnchor="middle" className="c-tick">{toLabel}</text>
      </svg>
    </Frame>
  );
}
