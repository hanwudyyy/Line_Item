import { useCatalog } from '../../lib/catalog';
import { fmtDelta, fmtValue, unitSuffix } from '../../lib/format';
import type { Dict, Execution } from '../../types';
import { LineChart } from '../charts';
import { Callout } from '../ui';
import { Headline, TableWrap } from './common';

const DIR_ZH: Record<string, string> = { increase: '上升', decrease: '下降', flat: '持平' };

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
  return (
    <div className="result-body">
      <Headline>
        <b>{name}</b>{' '}
        {metrics
          .map((m) => {
            const t = m.trend;
            if (!t || t.change == null) return `${m.zh_name}：可用年份不足，无法判断趋势`;
            return `${m.zh_name} ${t.start_year}→${t.end_year} 年${DIR_ZH[t.direction] || '变化'} ${fmtDelta(t.change, m.unit)}`;
          })
          .join('；')}
        。
      </Headline>
      <div className={`lookup-grid ${metrics.length > 1 ? 'two' : ''}`}>
        {metrics.map((m) => {
          const missing = (m.series || []).filter((p: Dict) => !p.available);
          return (
            <div key={m.metric_id} className="mini-card">
              <div className="mini-head">
                <b>{m.zh_name}</b>
                <span className="muted small">{m.unit === '%' ? '单位：%' : m.unit && m.unit !== 'ratio' ? `单位：${m.unit}` : '比值'}</span>
              </div>
              <LineChart
                label={`${m.zh_name}逐年走势`}
                width={metrics.length > 1 ? 440 : 720}
                unit={unitSuffix(m.unit)}
                points={(m.series || []).map((p: Dict) => ({ year: p.year, value: p.available ? p.value : null }))}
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
