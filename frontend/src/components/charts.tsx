import { useState } from 'react';
import { fmtNum, isNum } from '../lib/format';

/* Hand-rolled SVG charts: no chart dependency, colors come from CSS variables. */

const W = 720;

function niceExtent(values: number[], padRatio = 0.08): [number, number] {
  let lo = Math.min(...values);
  let hi = Math.max(...values);
  // 数值几乎不变时，按数值量级留出余量，避免 100 亿量级的数据按 1 元分格。
  const minSpan = Math.max(Math.abs(hi), Math.abs(lo)) * 0.1 || 2;
  if (hi - lo < minSpan) {
    const mid = (hi + lo) / 2;
    lo = mid - minSpan / 2;
    hi = mid + minSpan / 2;
  }
  const pad = (hi - lo) * padRatio;
  return [lo - pad, hi + pad];
}

/** 刻度小数位：跨度越大位数越少，大数取整。 */
function tickDigits(lo: number, hi: number): number {
  const span = Math.abs(hi - lo);
  if (span >= 30) return 0;
  if (span >= 3) return 1;
  return 2;
}

function ticks(lo: number, hi: number, count = 5): number[] {
  const span = hi - lo;
  const raw = span / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => span / s <= count + 1) || raw;
  const out: number[] = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(Number(v.toFixed(10)));
  return out;
}

/* ---------- Rank strip: every peer as a dot, target highlighted ---------- */

export interface StripPoint {
  code: string;
  name: string;
  value: number;
  highlight?: boolean;
}

export function RankStrip({
  points,
  q1,
  median,
  q3,
  unit = '',
  label,
}: {
  points: StripPoint[];
  q1?: number | null;
  median?: number | null;
  q3?: number | null;
  unit?: string;
  label: string;
}) {
  const [hover, setHover] = useState<StripPoint | null>(null);
  if (!points.length) return null;
  // 极端值离群太远时（超出四分位区间 3 倍），坐标轴只覆盖主体，离群点贴在两端并注明家数，
  // 避免主体被压成一根柱子。
  const iqr = isNum(q1) && isNum(q3) ? q3 - q1 : 0;
  const fenceLo = iqr > 0 ? (q1 as number) - 3 * iqr : -Infinity;
  const fenceHi = iqr > 0 ? (q3 as number) + 3 * iqr : Infinity;
  const inside = points.filter((p) => (p.value >= fenceLo && p.value <= fenceHi) || p.highlight).map((p) => p.value);
  const [lo, hi] = niceExtent(inside.length ? inside : points.map((p) => p.value));
  const nLow = points.filter((p) => p.value < lo).length;
  const nHigh = points.filter((p) => p.value > hi).length;
  const left = 24;
  const right = W - 24;
  const x = (v: number) => left + ((Math.min(Math.max(v, lo), hi) - lo) / (hi - lo)) * (right - left);
  const R = 6;
  const lanes: number[][] = [];
  const placed = [...points]
    .sort((a, b) => a.value - b.value)
    .map((p) => {
      const px = x(p.value);
      let lane = lanes.findIndex((xs) => xs.every((o) => Math.abs(o - px) > R * 2 + 1));
      if (lane === -1) {
        lanes.push([]);
        lane = lanes.length - 1;
      }
      lanes[lane].push(px);
      return { ...p, px, lane };
    });
  const laneH = R * 2 + 2;
  const top = 34;
  const baseY = top + lanes.length * laneH + 8;
  // 轴下方固定留出刻度文字的高度，避免负数刻度被裁掉
  const H = Math.max(top + 3 * laneH + 40, baseY + 36);
  const target = placed.find((p) => p.highlight);
  const shown = hover || target;

  return (
    <figure className="chart chart-wide">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {isNum(q1) && isNum(q3) && (
          <rect x={x(q1)} y={top - 8} width={Math.max(2, x(q3) - x(q1))} height={baseY - top + 8} className="c-band" rx={4} />
        )}
        {isNum(median) && (
          <>
            <line x1={x(median)} x2={x(median)} y1={top - 14} y2={baseY} className="c-median" />
            <text x={x(median)} y={top - 18} className="c-note" textAnchor="middle">
              中位数 {fmtNum(median)}
              {unit}
            </text>
          </>
        )}
        <line x1={left} x2={right} y1={baseY} y2={baseY} className="c-axis" />
        {nLow > 0 && (
          <text x={left} y={top - 18} className="c-note" textAnchor="start">
            ◂ 另有 {nLow} 家低于 {fmtNum(lo)}
            {unit}
          </text>
        )}
        {nHigh > 0 && (
          <text x={right} y={top - 18} className="c-note" textAnchor="end">
            另有 {nHigh} 家高于 {fmtNum(hi)}
            {unit} ▸
          </text>
        )}
        {ticks(lo, hi).map((t) => (
          <g key={t}>
            <line x1={x(t)} x2={x(t)} y1={baseY} y2={baseY + 4} className="c-axis" />
            <text x={x(t)} y={baseY + 18} className="c-tick" textAnchor="middle">
              {fmtNum(t, Math.abs(hi - lo) < 5 ? 2 : 0)}
            </text>
          </g>
        ))}
        {placed.map((p) => (
          <circle
            key={p.code}
            cx={p.px}
            cy={baseY - 8 - p.lane * laneH}
            r={p.highlight ? R + 1.5 : R}
            className={p.highlight ? 'c-dot-hi' : hover?.code === p.code ? 'c-dot-hover' : 'c-dot'}
            onMouseEnter={() => setHover(p)}
            onMouseLeave={() => setHover(null)}
          >
            <title>{`${p.name}：${fmtNum(p.value)}${unit}`}</title>
          </circle>
        ))}
      </svg>
      <figcaption>
        {shown ? (
          <span>
            <b className={shown.highlight ? 'txt-accent' : ''}>{shown.name}</b> {fmtNum(shown.value)}
            {unit}
          </span>
        ) : null}
        <span className="legend">
          <i className="lg-dot hi" />目标公司 <i className="lg-dot" />同业公司 <i className="lg-band" />中间 50%（四分位区间）
        </span>
      </figcaption>
    </figure>
  );
}

/* ---------- Group comparison bars ---------- */

export function GroupBars({
  rows,
  max = 1,
  format,
}: {
  rows: Array<{ label: string; sub: string; value: number | null; tone: 'accent' | 'muted' }>;
  max?: number;
  format: (v: number) => string;
}) {
  return (
    <div className="gbars">
      {rows.map((r) => (
        <div key={r.label} className="gbar-row">
          <div className="gbar-label">
            <b>{r.label}</b>
            <span>{r.sub}</span>
          </div>
          <div className="gbar-track">
            {isNum(r.value) && (
              <div
                className={`gbar-fill ${r.tone}`}
                style={{ width: `${Math.max(1.5, (Math.abs(r.value) / (max || 1)) * 100)}%` }}
              />
            )}
          </div>
          <div className="gbar-value">{isNum(r.value) ? format(r.value) : '无样本'}</div>
        </div>
      ))}
    </div>
  );
}

/* ---------- Waterfall (DuPont) ---------- */

export interface WaterfallStep {
  label: string;
  value: number;
  kind: 'total' | 'delta';
}

export function Waterfall({ steps, unit = '%', label }: { steps: WaterfallStep[]; unit?: string; label: string }) {
  const bars: Array<WaterfallStep & { from: number; to: number }> = [];
  let run = 0;
  for (const s of steps) {
    if (s.kind === 'total') {
      bars.push({ ...s, from: 0, to: s.value });
      run = s.value;
    } else {
      bars.push({ ...s, from: run, to: run + s.value });
      run += s.value;
    }
  }
  // Zoom the axis around the levels (not 0) so small factor contributions stay visible.
  const levels = bars.flatMap((b) => (b.kind === 'total' ? [b.to] : [b.from, b.to]));
  const rawLo = Math.min(...levels);
  const rawHi = Math.max(...levels);
  const span = Math.max(rawHi - rawLo, Math.abs(rawHi) * 0.02, 0.01);
  let lo = rawLo - span * 1.2;
  const hi = rawHi + span * 0.25;
  if (rawLo >= 0 && lo < 0) lo = 0;
  if (rawLo < 0 && rawHi > 0) lo = Math.min(lo, 0);
  const H = 260;
  const top = 26;
  const bottom = H - 46;
  const y = (v: number) => bottom - ((v - lo) / (hi - lo || 1)) * (bottom - top);
  const left = 54;
  const slot = (W - left - 16) / bars.length;
  const bw = Math.min(86, slot * 0.56);
  return (
    <figure className="chart chart-wide">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {ticks(lo, hi, 4).map((t) => (
          <g key={t}>
            <line x1={left} x2={W - 16} y1={y(t)} y2={y(t)} className="c-grid" />
            <text x={left - 8} y={y(t) + 4} className="c-tick" textAnchor="end">
              {fmtNum(t, 1)}
            </text>
          </g>
        ))}
        {lo > 0 && (
          <text x={W - 16} y={top - 10} className="c-note" textAnchor="end">
            注意：纵轴未从 0 开始，以便看清各因子的贡献
          </text>
        )}
        {bars.map((b, i) => {
          const cx = left + slot * i + slot / 2;
          const from = b.kind === 'total' ? Math.max(lo, Math.min(0, b.to)) : b.from;
          const y1 = y(Math.max(from, b.to));
          const y2 = y(Math.min(from, b.to));
          const cls = b.kind === 'total' ? 'c-wf-total' : b.value >= 0 ? 'c-wf-up' : 'c-wf-down';
          const next = bars[i + 1];
          return (
            <g key={b.label}>
              <rect x={cx - bw / 2} y={y1} width={bw} height={Math.max(2, y2 - y1)} className={cls} rx={3} />
              {next && (
                <line x1={cx + bw / 2} x2={cx + slot - bw / 2} y1={y(b.to)} y2={y(b.to)} className="c-connector" />
              )}
              <text x={cx} y={y1 - 7} className="c-val" textAnchor="middle">
                {b.kind === 'total' ? `${fmtNum(b.value)}${unit}` : `${b.value >= 0 ? '+' : '−'}${fmtNum(Math.abs(b.value))}`}
              </text>
              <text x={cx} y={bottom + 20} className="c-label" textAnchor="middle">
                {b.label}
              </text>
            </g>
          );
        })}
      </svg>
    </figure>
  );
}

/* ---------- Line chart with gaps for missing years ---------- */

/** 折线图上的年份标记：一条竖向虚线，顶端写标注（如“高点”）。 */
function YearMarks({ years, label, x, top, bottom }: { years: number[]; label?: string; x: (yr: number) => number; top: number; bottom: number }) {
  if (!years.length) return null;
  return (
    <g className="c-yearmark" aria-label={`${years.join('、')} 年${label || ''}`}>
      {years.map((yr) => (
        <line key={yr} x1={x(yr)} x2={x(yr)} y1={top - 6} y2={bottom} className="c-yearmark-line" />
      ))}
      {label && (
        <text x={(x(years[0]) + x(years[years.length - 1])) / 2} y={top - 10} className="c-yearmark-note" textAnchor="middle">
          {label}
        </text>
      )}
    </g>
  );
}

export function LineChart({
  points,
  unit = '',
  label,
  width = W,
  mark,
}: {
  points: Array<{ year: number; value: number | null; tick?: string }>;
  unit?: string;
  label: string;
  width?: number;
  /** 标出的年份（如拐点），画竖线并加标注。 */
  mark?: { years: number[]; label?: string };
}) {
  const valid = points.filter((p) => isNum(p.value)) as Array<{ year: number; value: number }>;
  const H = 190;
  const left = width < W ? 44 : 56;
  const right = width - 28;
  const top = 28;
  const bottom = H - 34;
  if (!valid.length) return <div className="empty-chart">所选年份均无可用数据</div>;
  const [lo, hi] = niceExtent(valid.map((p) => p.value), 0.25);
  const xs = points.map((p) => p.year);
  // 首尾点与坐标轴留出间距，数值标签不会压到纵轴刻度
  const inset = 30;
  const x = (yr: number) =>
    xs.length === 1
      ? (left + right) / 2
      : left + inset + ((yr - xs[0]) / (xs[xs.length - 1] - xs[0])) * (right - left - inset * 2);
  const y = (v: number) => bottom - ((v - lo) / (hi - lo)) * (bottom - top);
  const segs: string[] = [];
  let cur: string[] = [];
  for (const p of points) {
    if (isNum(p.value)) cur.push(`${x(p.year)},${y(p.value)}`);
    else if (cur.length) {
      segs.push(cur.join(' '));
      cur = [];
    }
  }
  if (cur.length) segs.push(cur.join(' '));
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${width} ${H}`} role="img" aria-label={label}>
        {ticks(lo, hi, 3).map((t) => (
          <g key={t}>
            <line x1={left} x2={right} y1={y(t)} y2={y(t)} className="c-grid" />
            <text x={left - 8} y={y(t) + 4} className="c-tick" textAnchor="end">
              {fmtNum(t, tickDigits(lo, hi))}
            </text>
          </g>
        ))}
        <YearMarks years={(mark?.years || []).filter((yr) => xs.includes(yr))} label={mark?.label} x={x} top={top} bottom={bottom} />
        {segs.map((s) => (
          <polyline key={s} points={s} className="c-line" />
        ))}
        {points.map((p) => (
          <g key={p.year}>
            <text x={x(p.year)} y={H - 10} className="c-label" textAnchor="middle">
              {p.tick ?? p.year}
            </text>
            {isNum(p.value) ? (
              <>
                <circle cx={x(p.year)} cy={y(p.value)} r={5} className="c-dot-hi" />
                <text x={x(p.year)} y={y(p.value) - 11 < top - 6 ? y(p.value) + 20 : y(p.value) - 11} className="c-val c-val-bg" textAnchor="middle">
                  {fmtNum(p.value)}
                  {unit}
                </text>
              </>
            ) : (
              <text x={x(p.year)} y={(top + bottom) / 2} className="c-note" textAnchor="middle">
                缺失
              </text>
            )}
          </g>
        ))}
      </svg>
      {(lo > 0 || hi < 0) && <figcaption className="c-axis-note">纵轴未从 0 开始</figcaption>}
    </figure>
  );
}

/* ---------- Multi-series line chart: names at line ends, no legend lookup ---------- */

export interface LineSeries {
  key: string;
  name: string;
  points: Array<{ year: number; value: number | null }>;
  highlight?: boolean;
}

export function MultiLine({
  series,
  unit = '',
  label,
  years,
  band,
  mark,
  tickLabels,
}: {
  series: LineSeries[];
  unit?: string;
  label: string;
  years: number[];
  /** 横轴标签（期间结果用序号作横坐标，标签写 24Q1 等）。 */
  tickLabels?: Record<number, string>;
  /** 在两条序列之间画浅色差距带（两者都有值的年份）。 */
  band?: { from: string; to: string };
  /** 标出的年份（如拐点），画竖线并加标注。 */
  mark?: { years: number[]; label?: string };
}) {
  const all = series.flatMap((s) => s.points.map((p) => p.value)).filter(isNum) as number[];
  if (!all.length) return <div className="empty-chart">所选年份均无可用数据</div>;
  const H = 230;
  const left = 56;
  const right = W - 150;
  const top = 24;
  const bottom = H - 34;
  const [lo, hi] = niceExtent(all, 0.15);
  const inset = 24;
  const x = (yr: number) =>
    years.length === 1 ? (left + right) / 2 : left + inset + ((yr - years[0]) / (years[years.length - 1] - years[0])) * (right - left - inset * 2);
  const y = (v: number) => bottom - ((v - lo) / (hi - lo)) * (bottom - top);
  // 线尾标签：按纵坐标排序后至少间隔 15px，避免重叠
  const ends = series
    .map((s, i) => {
      const last = [...s.points].reverse().find((p) => isNum(p.value));
      return last ? { i, s, yr: last.year, v: last.value as number, ly: y(last.value as number) } : null;
    })
    .filter(Boolean) as Array<{ i: number; s: LineSeries; yr: number; v: number; ly: number }>;
  ends.sort((a, b) => a.ly - b.ly);
  // 差距带：只连续画两条序列都有值的年份
  let bandPath = '';
  if (band) {
    const A = series.find((s) => s.key === band.from);
    const B = series.find((s) => s.key === band.to);
    if (A && B) {
      const both = years
        .map((yr) => ({ yr, a: A.points.find((p) => p.year === yr)?.value, b: B.points.find((p) => p.year === yr)?.value }))
        .filter((r) => isNum(r.a) && isNum(r.b)) as Array<{ yr: number; a: number; b: number }>;
      if (both.length > 1) {
        const top = both.map((r) => `${x(r.yr)},${y(r.a)}`);
        const bot = [...both].reverse().map((r) => `${x(r.yr)},${y(r.b)}`);
        bandPath = `M${top.join('L')}L${bot.join('L')}Z`;
      }
    }
  }
  for (let k = 1; k < ends.length; k++) ends[k].ly = Math.max(ends[k].ly, ends[k - 1].ly + 15);
  return (
    <figure className="chart chart-wide">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {bandPath && <path d={bandPath} className="c-gap" />}
        <YearMarks years={(mark?.years || []).filter((yr) => years.includes(yr))} label={mark?.label} x={x} top={top} bottom={bottom} />
        {ticks(lo, hi, 4).map((t) => (
          <g key={t}>
            <line x1={left} x2={right} y1={y(t)} y2={y(t)} className="c-grid" />
            <text x={left - 8} y={y(t) + 4} className="c-tick" textAnchor="end">
              {fmtNum(t, tickDigits(lo, hi))}
            </text>
          </g>
        ))}
        {years.map((yr) => (
          <text key={yr} x={x(yr)} y={H - 10} className="c-label" textAnchor="middle">
            {tickLabels?.[yr] ?? yr}
          </text>
        ))}
        {series.map((s, i) => {
          const segs: string[] = [];
          let cur: string[] = [];
          for (const p of s.points) {
            if (isNum(p.value)) cur.push(`${x(p.year)},${y(p.value)}`);
            else if (cur.length) {
              segs.push(cur.join(' '));
              cur = [];
            }
          }
          if (cur.length) segs.push(cur.join(' '));
          const cls = `c-s${(i % 5) + 1}${s.highlight ? ' c-s-hi' : ''}`;
          return (
            <g key={s.key} className={cls}>
              {segs.map((sg) => (
                <polyline key={sg} points={sg} className="c-mline" />
              ))}
              {s.points.filter((p) => isNum(p.value)).map((p) => (
                <circle key={p.year} cx={x(p.year)} cy={y(p.value as number)} r={s.highlight ? 4.5 : 3.5} className="c-mdot" />
              ))}
            </g>
          );
        })}
        {ends.map((e) => (
          <g key={e.s.key} className={`c-s${(e.i % 5) + 1}`}>
            <line x1={right + 8} x2={right + 22} y1={e.ly} y2={e.ly} className="c-end-sw" />
            <text x={right + 28} y={e.ly + 4} className={`c-end${e.s.highlight || series.length === 1 ? ' hi' : ''}`}>
              <tspan className="c-end-name">{e.s.name}</tspan> {fmtNum(e.v)}
              {unit}
            </text>
          </g>
        ))}
      </svg>
      {(lo > 0 || hi < 0) && <figcaption className="c-axis-note">纵轴未从 0 开始</figcaption>}
    </figure>
  );
}

/* ---------- Grouped bars: axis always includes 0, missing shown as 缺失 ---------- */

export function PairedBars({
  categories,
  series,
  unit = '',
  label,
  mark,
  markLabel,
}: {
  categories: string[];
  series: Array<{ name: string; values: Array<number | null> }>;
  unit?: string;
  label: string;
  /** 需要标注的类别（例如背离年份），画浅色底。 */
  mark?: Set<string>;
  /** 浅色底上方的短标注，例如“背离”。 */
  markLabel?: string;
}) {
  const all = series.flatMap((s) => s.values).filter(isNum) as number[];
  if (!all.length) return <div className="empty-chart">没有可用数据</div>;
  const H = 240;
  const left = 56;
  const right = W - 16;
  const top = 26;
  const bottom = H - 40;
  const lo = Math.min(0, ...all);
  const hi = Math.max(0, ...all);
  const pad = (hi - lo) * 0.12 || 1;
  const yl = lo < 0 ? lo - pad : 0;
  const yh = hi > 0 ? hi + pad : 0;
  const y = (v: number) => bottom - ((v - yl) / (yh - yl || 1)) * (bottom - top);
  const slot = (right - left) / categories.length;
  const bw = Math.min(28, (slot * 0.56) / series.length);
  return (
    <figure className="chart chart-wide">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {ticks(yl, yh, 4).map((t) => (
          <g key={t}>
            <line x1={left} x2={right} y1={y(t)} y2={y(t)} className={t === 0 ? 'c-axis' : 'c-grid'} />
            <text x={left - 8} y={y(t) + 4} className="c-tick" textAnchor="end">
              {fmtNum(t, tickDigits(yl, yh))}
            </text>
          </g>
        ))}
        {categories.map((c, ci) => {
          const cx = left + slot * ci + slot / 2;
          const x0 = cx - (bw * series.length) / 2;
          // 同一类别相邻柱的数值标签离得太近时，把较高的那个往上错开
          const labelY = series.map((s) => {
            const v = s.values[ci];
            return isNum(v) ? (v >= 0 ? y(Math.max(0, v)) - 5 : y(Math.min(0, v)) + 13) : NaN;
          });
          for (let k = 1; k < labelY.length; k++) {
            const prev = labelY[k - 1];
            if (Number.isNaN(prev) || Number.isNaN(labelY[k])) continue;
            if (Math.abs(labelY[k] - prev) < 13) {
              if (labelY[k] <= prev) labelY[k] = prev - 13;
              else labelY[k - 1] = labelY[k] - 13;
            }
          }
          return (
            <g key={c}>
              {mark?.has(c) && (
                <>
                  <rect x={left + slot * ci + 4} y={top - 10} width={slot - 8} height={bottom - top + 10} className="c-mark" rx={4} />
                  {markLabel && (
                    <text x={cx} y={top + 2} className="c-mark-note" textAnchor="middle">
                      {markLabel}
                    </text>
                  )}
                </>
              )}
              {series.map((s, si) => {
                const v = s.values[ci];
                const bx = x0 + bw * si;
                if (!isNum(v)) {
                  return (
                    <text key={s.name} x={bx + bw / 2} y={y(0) - 6} className="c-note" textAnchor="middle">
                      缺失
                    </text>
                  );
                }
                const y1 = y(Math.max(0, v));
                const y2 = y(Math.min(0, v));
                return (
                  <g key={s.name} className={`c-s${(si % 5) + 1}`}>
                    <rect x={bx + 1} y={y1} width={bw - 2} height={Math.max(1.5, y2 - y1)} className="c-bar" rx={2} />
                    {series.length * categories.length <= 12 && (
                      <text x={bx + bw / 2} y={labelY[si]} className="c-val-sm" textAnchor="middle">
                        {fmtNum(v)}
                        {unit}
                      </text>
                    )}
                  </g>
                );
              })}
              <text x={cx} y={bottom + 20} className="c-label" textAnchor="middle">
                {c}
              </text>
            </g>
          );
        })}
      </svg>
      {series.length > 1 && (
        <figcaption>
          <span className="legend">
            {series.map((s, si) => (
              <span key={s.name} className="legend">
                <i className={`lg-sw c-s${(si % 5) + 1}`} />
                {s.name}
              </span>
            ))}
          </span>
        </figcaption>
      )}
    </figure>
  );
}

/* ---------- Scatter / quadrant: two metrics for the same companies (G2-12 phase 3) ---------- */

export interface ScatterPoint {
  code: string;
  name: string;
  x: number;
  y: number;
  highlight?: boolean;
}

function quartiles(vs: number[]): [number, number] {
  const s = [...vs].sort((a, b) => a - b);
  const q = (p: number) => {
    const i = (s.length - 1) * p;
    const lo = Math.floor(i);
    return s[lo] + (s[Math.min(lo + 1, s.length - 1)] - s[lo]) * (i - lo);
  };
  return [q(0.25), q(0.75)];
}

/**
 * 象限散点：以两个中位数为界分四个象限，目标公司高亮。
 * 画法底线：不画拟合线，不写相关或因果；离群点贴边并注明家数，避免主体被压扁。
 */
export function Scatter({
  points,
  xMedian,
  yMedian,
  xLabel,
  yLabel,
  xUnit = '',
  yUnit = '',
  label,
}: {
  points: ScatterPoint[];
  xMedian?: number | null;
  yMedian?: number | null;
  xLabel: string;
  yLabel: string;
  xUnit?: string;
  yUnit?: string;
  label: string;
}) {
  const [hover, setHover] = useState<ScatterPoint | null>(null);
  if (points.length < 2) return null;
  const fence = (vs: number[]): [number, number] => {
    const [a, b] = quartiles(vs);
    const iqr = b - a;
    return iqr > 0 ? [a - 3 * iqr, b + 3 * iqr] : [-Infinity, Infinity];
  };
  const [fxl, fxh] = fence(points.map((p) => p.x));
  const [fyl, fyh] = fence(points.map((p) => p.y));
  const core = points.filter((p) => (p.x >= fxl && p.x <= fxh && p.y >= fyl && p.y <= fyh) || p.highlight);
  const base = core.length >= 2 ? core : points;
  const [xlo, xhi] = niceExtent(base.map((p) => p.x));
  const [ylo, yhi] = niceExtent(base.map((p) => p.y));
  const outside = points.filter((p) => p.x < xlo || p.x > xhi || p.y < ylo || p.y > yhi).length;
  const H = 380;
  const L = 56;
  const R = W - 20;
  const T = 26;
  const B = H - 44;
  const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi);
  const sx = (v: number) => L + ((clamp(v, xlo, xhi) - xlo) / (xhi - xlo)) * (R - L);
  const sy = (v: number) => B - ((clamp(v, ylo, yhi) - ylo) / (yhi - ylo)) * (B - T);
  const target = points.find((p) => p.highlight);
  const shown = hover || target;
  const xd = tickDigits(xlo, xhi);
  const yd = tickDigits(ylo, yhi);
  return (
    <figure className="chart chart-wide">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
        {ticks(ylo, yhi).map((t) => (
          <g key={`y${t}`}>
            <line x1={L} x2={R} y1={sy(t)} y2={sy(t)} className="c-grid" />
            <text x={L - 8} y={sy(t) + 4} className="c-tick" textAnchor="end">
              {fmtNum(t, yd)}
            </text>
          </g>
        ))}
        {ticks(xlo, xhi).map((t) => (
          <text key={`x${t}`} x={sx(t)} y={B + 18} className="c-tick" textAnchor="middle">
            {fmtNum(t, xd)}
          </text>
        ))}
        <line x1={L} x2={R} y1={B} y2={B} className="c-axis" />
        {isNum(xMedian) && <line x1={sx(xMedian)} x2={sx(xMedian)} y1={T} y2={B} className="c-median" />}
        {isNum(yMedian) && <line x1={L} x2={R} y1={sy(yMedian)} y2={sy(yMedian)} className="c-median" />}
        <text x={R} y={T - 8} className="c-note" textAnchor="end">
          虚线：两个指标的中位数
        </text>
        <text x={L} y={T - 8} className="c-note" textAnchor="start">
          ↑ {yLabel}
          {yUnit ? `（${yUnit}）` : ''}
        </text>
        <text x={R} y={B + 36} className="c-note" textAnchor="end">
          {xLabel}
          {xUnit ? `（${xUnit}）` : ''} →
        </text>
        {points
          .filter((p) => !p.highlight)
          .map((p) => (
            <circle
              key={p.code}
              cx={sx(p.x)}
              cy={sy(p.y)}
              r={5}
              className={hover?.code === p.code ? 'c-dot-hover' : 'c-dot'}
              onMouseEnter={() => setHover(p)}
              onMouseLeave={() => setHover(null)}
            >
              <title>{`${p.name}：${xLabel} ${fmtNum(p.x)}${xUnit}，${yLabel} ${fmtNum(p.y)}${yUnit}`}</title>
            </circle>
          ))}
        {target && (
          <>
            <circle cx={sx(target.x)} cy={sy(target.y)} r={7} className="c-dot-hi">
              <title>{`${target.name}：${xLabel} ${fmtNum(target.x)}${xUnit}，${yLabel} ${fmtNum(target.y)}${yUnit}`}</title>
            </circle>
            <text
              x={sx(target.x) + (sx(target.x) > R - 120 ? -11 : 11)}
              y={sy(target.y) + 4}
              className="c-end hi"
              textAnchor={sx(target.x) > R - 120 ? 'end' : 'start'}
            >
              {target.name}
            </text>
          </>
        )}
      </svg>
      <figcaption>
        {shown ? (
          <span>
            <b className={shown.highlight ? 'txt-accent' : ''}>{shown.name}</b> {xLabel} {fmtNum(shown.x)}
            {xUnit} · {yLabel} {fmtNum(shown.y)}
            {yUnit}
          </span>
        ) : null}
        <span className="legend">
          {target && (
            <>
              <i className="lg-dot hi" />
              目标公司{' '}
            </>
          )}
          <i className="lg-dot" />
          其他公司
          {outside > 0 && ` · 另有 ${outside} 家数值过于极端，贴在边缘`}
        </span>
      </figcaption>
    </figure>
  );
}
