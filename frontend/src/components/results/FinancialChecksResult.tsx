import { fmtNum, fmtSigned } from '../../lib/format';
import type { Execution } from '../../types';
import { Badge, Callout, Disclosure } from '../ui';

type CheckStatus = '触发' | '未触发' | '无法判断';

interface Evidence {
  year: number;
  field: string;
  label: string;
  value: number | null;
  value_fraction?: string | null;
  unit: string | null;
  currency: string | null;
  template?: string | null;
  scope?: string | null;
}

interface DerivedValue {
  label: string;
  year?: number;
  value: number;
  value_fraction?: string;
  unit: string;
}

interface Check {
  id: number;
  title: string;
  status: CheckStatus;
  rule: string;
  formula?: string;
  substitutions?: string[];
  explanation: string;
  reason?: string;
  evidence: Evidence[];
  derived: DerivedValue[];
  review_hint?: string;
}

interface FinancialChecksRecord {
  code: string;
  name: string;
  year: number;
  years: number[];
  focus?: number;
  checks: Check[];
  counts: { triggered: number; not_triggered: number; undetermined: number };
}

const STATUS_TONE: Record<CheckStatus, string> = { 触发: 'amber', 未触发: 'blue', 无法判断: 'gray' };
const TEMPLATE_NAMES: Record<string, string> = { general: '一般企业', bank: '银行', insurance: '保险' };
const SCOPE_NAMES: Record<string, string> = { consolidated: '合并报表', parent: '母公司报表' };

function formatDerived(value: DerivedValue) {
  const suffix = value.unit === 'percentage_point' || value.unit === '个百分点'
    ? ' 个百分点'
    : value.unit === '%' ? '%' : ` ${value.unit}`;
  return `${fmtSigned(value.value)}${suffix}`;
}

function FinancialCheckEvidence({ item, snapshot }: { item: Check; snapshot: string }) {
  return (
    <>
      <p><strong>判断规则</strong>　{item.rule}</p>
      {item.formula && <p><strong>计算公式</strong>　{item.formula}</p>}
      {!!item.substitutions?.length && (
        <ul className="plain-list" aria-label="代入原始金额">
          {item.substitutions.map((value) => <li key={value}>{value}</li>)}
        </ul>
      )}
      {item.derived.length > 0 && (
        <dl className="plan-grid compact">
          {item.derived.map((value, i) => (
            <div className="plan-row" key={`${value.year}-${value.label}-${i}`}>
              <dt>{value.year ? `${value.year} 年 ` : ''}{value.label}</dt>
              <dd>{formatDerived(value)}</dd>
            </div>
          ))}
        </dl>
      )}
      {item.evidence.length > 0 && (
        <div className="table-wrap" tabIndex={0} role="region" aria-label={`第 ${item.id} 项原始报表数据`}>
          <table className="dtable">
            <thead>
              <tr><th>年度</th><th>报表字段</th><th>原始金额</th><th>币种与单位</th><th>报表口径</th></tr>
            </thead>
            <tbody>
              {item.evidence.map((entry) => (
                <tr key={`${entry.year}-${entry.field}`}>
                  <td>{entry.year}</td>
                  <td>{entry.label} <code>{entry.field}</code></td>
                  <td className="num">
                    {entry.value == null ? '缺失' : fmtNum(entry.value)}
                    {entry.value_fraction && <div className="small muted">精确值 {entry.value_fraction}</div>}
                  </td>
                  <td>{[entry.currency, entry.unit].filter(Boolean).join(' · ') || '未标明'}</td>
                  <td>
                    {[
                      entry.template && (TEMPLATE_NAMES[entry.template] || entry.template),
                      entry.scope && (SCOPE_NAMES[entry.scope] || entry.scope),
                    ].filter(Boolean).join(' · ') || '未标明'}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="small muted">数据快照 <code>{snapshot}</code></p>
      {item.review_hint && <p className="small"><strong>人工核查线索</strong>　{item.review_hint}</p>}
    </>
  );
}

function FinancialChecksView({ ex, showEvidence }: { ex: Execution; showEvidence: boolean }) {
  const record = ex.result.records?.[0] as FinancialChecksRecord | undefined;
  if (!record || !Array.isArray(record.checks)) {
    return <div className="result-body"><Callout tone="warn" title="无法读取五项检查结果" /></div>;
  }
  const focus = record.focus ?? ex.plan.focus;
  return (
    <div className="result-body financial-checks-view">
      <header className="financial-checks-header">
        <div>
          <h3 className="sub-title">{record.name}（{record.code}） · {record.year} 年</h3>
          <p className="muted small">合并报表口径 · 净利润使用合并净利润</p>
        </div>
        <div className="financial-checks-counts" aria-label="五项检查状态统计">
          <Badge tone="amber">{`触发 ${record.counts.triggered} 项`}</Badge>
          <Badge tone="blue">{`未触发 ${record.counts.not_triggered} 项`}</Badge>
          <Badge tone="gray">{`无法判断 ${record.counts.undetermined} 项`}</Badge>
        </div>
      </header>
      <ol className="financial-checks-list">
        {record.checks.map((item) => (
          <li key={item.id} className={item.id === focus ? 'financial-check-focused' : undefined}>
            <div className="financial-check-heading">
              <h4>第 {item.id} 项 · {item.title}</h4>
              <Badge tone={STATUS_TONE[item.status]}>{item.status}</Badge>
            </div>
            <p>{item.explanation}</p>
            {item.reason && item.reason !== item.explanation && <p className="small muted">{item.reason}</p>}
            <Disclosure
              key={`${ex.e1?.result_id}-${item.id}-${showEvidence}`}
              summary={`查看第 ${item.id} 项依据`}
              defaultOpen={showEvidence || item.id === focus}
            >
              <FinancialCheckEvidence item={item} snapshot={ex.snapshot_id} />
            </Disclosure>
          </li>
        ))}
      </ol>
      <p className="footnote">结果用于定位年报核查线索。是否触发均不足以判断经营质量或风险水平。</p>
    </div>
  );
}

export function FinancialChecksSummary({ ex }: { ex: Execution }) {
  return <FinancialChecksView ex={ex} showEvidence={false} />;
}

export function FinancialChecksDetail({ ex }: { ex: Execution }) {
  return <FinancialChecksView ex={ex} showEvidence />;
}
