import { useCatalog } from '../../lib/catalog';
import { currencyLabel, fmtDelta, fmtValue, isMoneyUnit, unitSuffix } from '../../lib/format';
import type { Dict, Execution } from '../../types';
import { LineChart } from '../charts';
import { Callout, Stat } from '../ui';
import { Headline, TableWrap } from './common';

const DIR_ZH: Record<string, string> = { increase: '上升', decrease: '下降', flat: '持平' };

const isMoney = (unit?: string) => isMoneyUnit(unit);

/** 金额按量级换算成亿元或万元，图表刻度才有意义。 */
function moneyScale(values: number[], unit: string): { div: number; label: string } {
  const toYuan = unit === '万元' ? 1e4 : 1;
  const max = Math.max(...values.map((v) => Math.abs(v * toYuan)), 0);
  const cur = currencyLabel();
  if (max >= 1e8) return { div: 1e8 / toYuan, label: `亿${cur}` };
  if (max >= 1e4) return { div: 1e4 / toYuan, label: `万${cur}` };
  return { div: 1 / toYuan, label: cur };
}

function unitLabel(unit?: string): string {
  if (unit === '%') return '单位：%';
  if (isMoneyUnit(unit)) return `单位：${currencyLabel()}`;
  if (unit && unit !== 'ratio') return `单位：${unit}`;
  return '比值';
}

function available(m: Dict): Dict[] {
  return (m.series || []).filter((p: Dict) => p.available && p.value != null);
}

export function LookupSummary({ ex }: { ex: Execution }) {
  const cat = useCatalog();
  const rec: Dict = ex.result?.records?.[0] || {};
  const metrics: Dict[] = Object.values(rec.metrics || {});
  const name = rec.name || cat.companyName(ex.plan.company_code);
  if (!metrics.length) {
    return (
      <div className="result-body">
        <Callout tone="warn" title="没有可展示的指标数据" />
      </div>
    );
  }
  const single = metrics.filter((m) => available(m).length <= 1);
  const multi = metrics.filter((m) => available(m).length > 1);
  const singleYears = new Set(single.map((m) => available(m)[0]?.year).filter(Boolean));
  const sameYear = singleYears.size === 1 ? [...singleYears][0] : null;

  const level = (m: Dict) => {
    const p = available(m)[0];
    if (!p) return `${m.zh_name}暂无数据`;
    return `${sameYear ? '' : `${p.year} 年`}${m.zh_name} ${fmtValue(p.value, m.unit)}`;
  };
  const trend = (m: Dict) => {
    const t = m.trend;
    if (!t || t.change == null) return level(m);
    if (t.direction === 'flat') return `${m.zh_name} ${t.start_year}→${t.end_year} 年基本持平`;
    // 已有“上升/下降”时去掉正负号，避免“下降 −1.69”。
    const mag = fmtDelta(t.change, m.unit).replace(/^[+−-]/, '');
    return `${m.zh_name} ${t.start_year}→${t.end_year} 年${DIR_ZH[t.direction] || '变化'} ${mag}`;
  };
  const parts = [...single.map(level), ...multi.map(trend)];

  return (
    <div className="result-body">
      <Headline>
        <b>{name}</b>
        {sameYear && multi.length === 0 ? ` ${sameYear} 年：` : ' '}
        {parts.join('；')}。
      </Headline>

      {single.length > 0 && (
        <>
          <div className="stat-row">
            {single.map((m) => {
              const p = available(m)[0];
              return (
                <Stat
                  key={m.metric_id}
                  label={m.zh_name}
                  value={p ? fmtValue(p.value, m.unit) : '—'}
                  sub={p ? `${p.year} 年` : '缺失'}
                />
              );
            })}
          </div>
          {multi.length === 0 && (
            <p className="footnote">只有一个年份的数据，看不出变化方向；可以追问更多年份，或和同行比较。</p>
          )}
        </>
      )}

      {multi.length > 0 && (
        <div className={`lookup-grid ${multi.length > 1 ? 'two' : ''}`}>
          {multi.map((m) => {
            const missing = (m.series || []).filter((p: Dict) => !p.available);
            const vals = available(m).map((p) => Number(p.value));
            const sc = isMoney(m.unit) ? moneyScale(vals, m.unit) : null;
            return (
              <div key={m.metric_id} className="mini-card">
                <div className="mini-head">
                  <b>{m.zh_name}</b>
                  <span className="muted small">{sc ? `单位：${sc.label}` : unitLabel(m.unit)}</span>
                </div>
                <LineChart
                  label={`${m.zh_name}逐年走势`}
                  width={multi.length > 1 ? 440 : 720}
                  unit={sc ? '' : unitSuffix(m.unit)}
                  points={(m.series || []).map((p: Dict) => ({
                    year: p.year,
                    value: p.available && p.value != null ? (sc ? Number(p.value) / sc.div : p.value) : null,
                  }))}
                />
                {missing.length > 0 && (
                  <p className="footnote">
                    {missing.map((p: Dict) => `${p.year} 年缺失：${p.reason || '数据不全'}`).join('；')}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function LookupDetail({ ex }: { ex: Execution }) {
  const cat = useCatalog();
  const rec: Dict = ex.result?.records?.[0] || {};
  const metrics: Dict[] = Object.values(rec.metrics || {});
  const years: number[] = ex.plan.years || [ex.plan.year];
  return (
    <div className="result-body">
      <TableWrap caption="单公司指标逐年明细">
        <thead>
          <tr>
            <th>指标</th>
            {years.map((y) => (
              <th key={y} className="num">
                {y}
              </th>
            ))}
            <th>公式</th>
          </tr>
        </thead>
        <tbody>
          {metrics.map((m) => (
            <tr key={m.metric_id}>
              <th scope="row">{m.zh_name}</th>
              {years.map((y) => {
                const p: Dict | undefined = (m.series || []).find((s: Dict) => s.year === y);
                return (
                  <td key={y} className="num">
                    {p?.available ? (
                      <>
                        {fmtValue(p.value, m.unit)}
                        {p.delta_from_prev != null && <div className="cell-sub">{fmtDelta(p.delta_from_prev, m.unit)}</div>}
                      </>
                    ) : (
                      <span className="muted" title={p?.reason || ''}>
                        缺失
                      </span>
                    )}
                  </td>
                );
              })}
              <td className="small muted">{cat.prettyFormula(m.formula)}</td>
            </tr>
          ))}
        </tbody>
      </TableWrap>
    </div>
  );
}
