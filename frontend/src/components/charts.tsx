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
  const [lo, hi] = niceExtent(points.map((p) => p.value));
  const left = 24;
  const right = W - 24;
  const x = (v: number) => left + ((v - lo) / (hi - lo)) * (right - left);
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
            <title>
              {p.name}：{fmtNum(p.value)}
              {unit}
            </title>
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

export function LineChart({
  points,
  unit = '',
  label,
  width = W,
}: {
  points: Array<{ year: number; value: number | null }>;
  unit?: string;
  label: string;
  width?: number;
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
        {segs.map((s) => (
          <polyline key={s} points={s} className="c-line" />
        ))}
        {points.map((p) => (
          <g key={p.year}>
            <text x={x(p.year)} y={H - 10} className="c-label" textAnchor="middle">
              {p.year}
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
    </figure>
  );
}
