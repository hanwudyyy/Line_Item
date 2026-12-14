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
  if (it.unit === 'percentage_point') return `${fmtSigned(v)} 个百分点`;
  if (it.unit === '元' || it.unit === '万元') return fmtMoney(v, it.unit);
  if (it.unit === '次') return fmtNum(v, 3);
  return fmtNum(v);
}

function delta(it: ComparisonItem): { text: string; dir: 'up' | 'down' | 'flat' } {
  const d = it.delta;
  if (!isNum(d)) return { text: '—', dir: 'flat' };
  if (Math.abs(d) < 0.005) return { text: '不变', dir: 'flat' };
  if (it.kind === 'rank') return d < 0 ? { text: `前进 ${-d} 位`, dir: 'up' } : { text: `后退 ${d} 位`, dir: 'down' };
  if (it.kind === 'count') return { text: `${d > 0 ? '+' : '−'}${Math.abs(d)} 家`, dir: 'flat' };
  const pp = it.unit === '%' || it.unit === 'percentage_point';
  const txt = it.unit === '元' || it.unit === '万元' ? `${d > 0 ? '+' : '−'}${fmtMoney(Math.abs(d), it.unit)}` : `${fmtSigned(d, it.unit === '次' ? 3 : 2)}${pp ? ' 个百分点' : ''}`;
  return { text: txt, dir: d > 0 ? 'up' : 'down' };
}

export function Comparison({
  cmp,
  parentStep,
  onShowTrace,
}: {
  cmp: StepComparison;
  parentStep: number;
  onShowTrace?: () => void;
}) {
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
        差值按两步结果的精确值计算，展示时才四舍五入。
        {onShowTrace && (
          <button type="button" className="link-btn" onClick={onShowTrace}>
            查看计算依据
          </button>
        )}
      </p>
    </div>
  );
}

/** Evidence binding for the step comparison, shown under 口径与溯源. */
export function ComparisonTrace({ cmp, parentStep }: { cmp: StepComparison; parentStep: number }) {
  return (
    <>
      <h3 className="sub-title">与第 {parentStep} 步对比的依据</h3>
      <p className="small muted">
        差值由服务端读取两步结果中保存的精确分数直接相减，不使用页面上四舍五入后的数字；导出报告和复算包会同时记录这段对比。
      </p>
      <dl className="id-grid">
        <dt>{cmp.base_label}</dt>
        <dd>
          <code>{cmp.base_result_id}</code>
        </dd>
        <dt>{cmp.target_label}</dt>
        <dd>
          <code>{cmp.target_result_id}</code>
        </dd>
        <dt>数据快照</dt>
        <dd>
          <code>{cmp.snapshot_id}</code>
        </dd>
      </dl>
    </>
  );
}
