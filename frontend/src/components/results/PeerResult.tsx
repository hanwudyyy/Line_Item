import { useCatalog } from '../../lib/catalog';
import { fmtNum, fmtSigned, fmtValue, isNum, unitSuffix } from '../../lib/format';
import type { Dict, Execution } from '../../types';
import { RankStrip } from '../charts';
import { Callout, Stat, Term } from '../ui';
import { Headline, TableWrap } from './common';

type P = { ex: Execution };

function usePeer(ex: Execution) {
  const cat = useCatalog();
  const plan = ex.plan;
  const res = ex.result || {};
  const g: Dict = res.groups?.[0] || {};
  const unit = g.unit || cat.metric(plan.metric).unit;
  const name = g.target_name || cat.companyName(plan.company_code);
  const metricName = g.zh_name || cat.metricName(plan.metric);
  const asc = (g.order || plan.order) === 'asc';
  const records: Dict[] = res.records || [];
  return { cat, plan, res, g, unit, name, metricName, asc, records };
}

export const peerTargetAvailable = (ex: Execution) => Boolean(ex.result?.groups?.[0]?.target_available);

export function PeerMissing({ ex }: P) {
  const { plan, g, name, metricName, records } = usePeer(ex);
  return (
    <Callout tone="warn" title={`${name} 在 ${plan.year} 年缺少计算${metricName}所需的数据`}>
      同业其他 {g.n ?? records.length} 家公司已完成计算，可在“明细数据”中查看。
    </Callout>
  );
}

export function PeerHeadline({ ex }: P) {
  const { plan, g, unit, name, metricName, asc } = usePeer(ex);
  return (
    <Headline>
      {plan.year} 年 <b>{name}</b> 的{metricName}为 <b>{fmtValue(g.target_value, unit)}</b>，在 {g.n} 家同业中
      {asc ? '（从低到高）' : '（从高到低）'}排第 <b className="txt-accent">{g.rank}</b> 位
      {Number(g.tie_count) > 1 ? `（与 ${Number(g.tie_count) - 1} 家并列）` : ''}；行业中位数为 {fmtValue(g.median, unit)}，
      {name}比中位数{Number(g.diff_vs_median) >= 0 ? '高' : '低'} {fmtNum(Math.abs(g.diff_vs_median))}
      {unit === '%' ? ' 个百分点' : unitSuffix(unit)}。
    </Headline>
  );
}

export function PeerStats({ ex }: P) {
  const { g, unit, asc } = usePeer(ex);
  return (
    <div className="stat-row">
      <Stat label="同业排名" value={`${g.rank} / ${g.n}`} sub={asc ? '数值越小越靠前' : '数值越大越靠前'} tone="accent" />
      <Stat
        label={<Term tip="把同业按排名方向排好后，目标公司所处的位置。接近 100 表示排在最前面，50 左右表示处于中间。">百分位</Term>}
        value={fmtNum(g.percentile, 1)}
        sub="0–100，数值越高百分位越高"
      />
      <Stat label="行业中位数" value={fmtValue(g.median, unit)} sub={`与中位数差 ${fmtSigned(g.diff_vs_median)}${unit === '%' ? ' 个百分点' : unitSuffix(unit)}`} />
      <Stat label="四分位区间" value={`${fmtNum(g.q1, 1)} – ${fmtNum(g.q3, 1)}`} sub="中间 50% 公司的范围" />
    </div>
  );
}

/** 同业分布图：读取截面结果（同业排名的 records 与四分位）。 */
export function PeerRankStrip({ ex }: P) {
  const { g, unit, metricName, records } = usePeer(ex);
  return (
    <RankStrip
      label={`${metricName}同业分布`}
      unit={unitSuffix(unit)}
      q1={g.q1}
      median={g.median}
      q3={g.q3}
      points={records
        .filter((r) => isNum(r.metric_value))
        .map((r) => ({ code: r.code, name: r.name, value: r.metric_value, highlight: Boolean(r.is_target) }))}
    />
  );
}

export function PeerNotes({ ex }: P) {
  const { g } = usePeer(ex);
  return (
    <>
      {g.low_sample_warning && (
        <Callout tone="warn" title="同业样本较少">
          有效样本少于 10 家，排名和分位数会因个别公司变化而明显波动。
        </Callout>
      )}
      {g.scope_note && <p className="footnote">{g.scope_note}</p>}
    </>
  );
}

export function PeerTable({ ex }: P) {
  const { cat, res, g, unit } = usePeer(ex);
  const records: Dict[] = [...(res.records || [])].sort((a, b) => (a.rank ?? 1e9) - (b.rank ?? 1e9));
  return (
    <TableWrap caption="同业排名明细">
      <thead>
        <tr>
          <th className="num">排名</th>
          <th>公司</th>
          <th className="num">{g.zh_name || cat.metricName(ex.plan.metric)}</th>
          <th className="num">百分位</th>
        </tr>
      </thead>
      <tbody>
        {records.map((r) => (
          <tr key={r.code} className={r.is_target ? 'row-target' : ''}>
            <td className="num">{r.rank ?? '—'}</td>
            <th scope="row">
              {r.name}
              <span className="code">{r.code}</span>
              {r.is_target && <span className="pill pill-accent">目标</span>}
            </th>
            <td className="num">{fmtValue(r.metric_value, unit)}</td>
            <td className="num">{fmtNum(r.percentile, 1)}</td>
          </tr>
        ))}
      </tbody>
    </TableWrap>
  );
}
