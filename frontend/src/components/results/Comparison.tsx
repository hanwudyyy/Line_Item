import { useCatalog } from '../../lib/catalog';
import { fmtMoney, fmtNum, fmtSigned, isNum } from '../../lib/format';
import type { ComparisonItem, StepComparison } from '../../types';

function value(it: ComparisonItem, v: number | null, total?: number): string {
  if (!isNum(v)) return '—';
  switch (it.kind) {
    case 'rank':
      return total ? `${v} / ${total}` : String(v);
    case 'count':
      return `${v} 家`;
  }
  if (it.unit === '%') return `${fmtNum(v)}%`;
  if (it.unit === 'percentage_point') return `${fmtSigned(v)} pp`;
  if (it.unit === '元' || it.unit === '万元') return fmtMoney(v, it.unit);
  if (it.unit === '次') return fmtNum(v, 3);
  return fmtNum(v);
}

function delta(it: ComparisonItem): { text: string; dir: 'up' | 'down' | 'flat' } {
  const d = it.delta;
  if (!isNum(d)) return { text: '—', dir: 'flat' };
  if (Math.abs(d) < 0.005) return { text: it.kind === 'rank' ? '不变' : '持平', dir: 'flat' };
  if (it.kind === 'rank') return d < 0 ? { text: `前进 ${-d} 位`, dir: 'up' } : { text: `后退 ${d} 位`, dir: 'down' };
  if (it.kind === 'count') return { text: `${d > 0 ? '+' : '−'}${Math.abs(d)} 家`, dir: 'flat' };
  const pp = it.unit === '%' || it.unit === 'percentage_point';
  const txt = it.unit === '元' || it.unit === '万元' ? `${d > 0 ? '+' : '−'}${fmtMoney(Math.abs(d), it.unit)}` : `${fmtSigned(d, it.unit === '次' ? 3 : 2)}${pp ? ' pp' : ''}`;
  return { text: txt, dir: d > 0 ? 'up' : 'down' };
}

export function Comparison({ cmp, parentStep }: { cmp: StepComparison; parentStep: number }) {
  const { humanize } = useCatalog();
  return (
    <div className="compare-block">
      <div className="block-label">与第 {parentStep} 步对比</div>
      <p className="answer">{humanize(cmp.summary_zh)}</p>
      <div className="ctable-wrap">
        <table className="ctable">
          <thead>
            <tr>
              <th>指标</th>
              <th className="num">{cmp.base_label}</th>
              <th className="num">{cmp.target_label}</th>
              <th className="num">变化</th>
            </tr>
          </thead>
          <tbody>
            {cmp.items.map((it) => {
              const d = delta(it);
              return (
                <tr key={it.label}>
                  <th scope="row">{humanize(it.label)}</th>
                  <td className="num">{value(it, it.base, it.base_total)}</td>
                  <td className="num">{value(it, it.target, it.target_total)}</td>
                  <td className={`num delta-${d.dir}`}>{d.text}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="footnote">
        差值由服务端用两步结果中的精确分数直接相减，展示时才四舍五入 · 依据 <code>{cmp.base_result_id}</code> 与{' '}
        <code>{cmp.target_result_id}</code>
      </p>
    </div>
  );
}
