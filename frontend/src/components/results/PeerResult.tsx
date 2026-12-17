import { useCatalog } from '../../lib/catalog';
import { fmtNum, fmtSigned, fmtValue, isNum, unitSuffix } from '../../lib/format';
import { peerScopeLabel } from '../../lib/plan';
import type { Dict, Execution } from '../../types';
import { RankStrip } from '../charts';
import { Callout, Disclosure, Stat, Term } from '../ui';
import { Excluded, Headline, TableWrap } from './common';

export function PeerSummary({ ex }: { ex: Execution }) {
  const cat = useCatalog();
  const plan = ex.plan;
  const res = ex.result || {};
  const g: Dict = res.groups?.[0] || {};
  const unit = g.unit || cat.metric(plan.metric).unit;
  const name = g.target_name || cat.companyName(plan.company_code);
  const metricName = g.zh_name || cat.metricName(plan.metric);
  const asc = (g.order || plan.order) === 'asc';
  const records: Dict[] = res.records || [];
  const diff = Number(g.diff_vs_median);
  const diffUnit = unit === '%' ? ' 个百分点' : unitSuffix(unit);

  const scope = (
    <Disclosure summary={`${peerScopeLabel(plan)} · 有效 ${records.length} 家（查看名单）`}>
      <p>{records.map((r) => `${r.name}（${r.code}）`).join('、') || '没有有效公司'}</p>
      <Excluded excluded={res.excluded} />
    </Disclosure>
  );

  if (!g.target_available) {
    return (
      <div className="result-body">
        {scope}
        <Callout tone="warn" title={`${name} 在 ${plan.year} 年缺少计算${metricName}所需的数据`}>
          {res.excluded?.[plan.company_code] && `${res.excluded[plan.company_code]}。`}{records.length
            ? `其余 ${records.length} 家的中位数为 ${fmtValue(g.median, unit)}，可在“明细数据”中查看。`
            : '范围内没有有效指标值，无法计算排名和中位数。'}
        </Callout>
      </div>
    );
  }

  return (
    <div className="result-body">
      {scope}
      <Headline>
        {plan.year} 年 <b>{name}</b> 的{metricName}为 <b>{fmtValue(g.target_value, unit)}</b>，在 {g.n} 家同业中
        {asc ? '（从低到高）' : '（从高到低）'}排第 <b className="txt-accent">{g.rank}</b> 位
        {Number(g.tie_count) > 1 ? `（与 ${Number(g.tie_count) - 1} 家并列）` : ''}。样本中位数为 {fmtValue(g.median, unit)}，
        {diff === 0 ? `${name}与中位数相同` :
          `${name}比中位数${diff > 0 ? '高' : '低'} ${Math.abs(diff) < 0.005 ? '不足 0.005' : fmtNum(Math.abs(diff))}${diffUnit}`}。
      </Headline>
      <div className="stat-row">
        <Stat label="同业排名" value={`${g.rank} / ${g.n}`} sub={asc ? '数值越小越靠前' : '数值越大越靠前'} tone="accent" />
        <Stat
          label={<Term tip="数值低于目标的公司数，加上同值公司数的一半，再除以有效公司数并乘以 100。切换排名方向不会改变百分位。">百分位</Term>}
          value={fmtNum(g.percentile, 1)}
          sub="0–100，数值越高百分位越高"
        />
        <Stat label="样本中位数" value={fmtValue(g.median, unit)} sub={`与中位数差 ${fmtSigned(g.diff_vs_median)}${unit === '%' ? ' pp' : unitSuffix(unit)}`} />
        <Stat label="四分位区间" value={`${fmtNum(g.q1, 1)} – ${fmtNum(g.q3, 1)}`} sub="中间 50% 公司的范围" />
      </div>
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
      {g.low_sample_warning && (
        <Callout tone="warn" title="同业样本较少">
          有效样本少于 10 家，排名和分位数会因个别公司变化而明显波动。
        </Callout>
      )}
      <p className="footnote">排名和中位数使用同一份有效名单。按未舍入值排序，同值并列并占用名次（如 1、2、2、4）。数值高低不代表财务表现优劣。</p>
    </div>
  );
}

export function PeerDetail({ ex }: { ex: Execution }) {
  const cat = useCatalog();
  const res = ex.result || {};
  const g: Dict = res.groups?.[0] || {};
  const unit = g.unit || cat.metric(ex.plan.metric).unit;
  const records: Dict[] = [...(res.records || [])].sort((a, b) => (a.rank ?? 1e9) - (b.rank ?? 1e9));
  return (
    <div className="result-body">
      <p className="footnote">{ex.plan.year} 年 · {peerScopeLabel(ex.plan)} · {records.length} 家有效公司 · {g.order === 'asc' ? '从低到高' : '从高到低'}</p>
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
      <Excluded excluded={res.excluded} />
    </div>
  );
}
