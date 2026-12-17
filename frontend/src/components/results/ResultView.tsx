import { useEffect, useState, type ReactNode } from 'react';
import { useCatalog, useReadableSummary } from '../../lib/catalog';
import { TASK_LABEL } from '../../lib/format';
import { diffText, planRows } from '../../lib/plan';
import type { CompanyInfo, Dict, Execution, TaskId } from '../../types';
import { Tabs } from '../ui';
import { QuickEvidence } from '../ResearchEvidence';
import { Comparison, ComparisonTrace } from './Comparison';
import { CompareDetail, CompareSummary } from './CompareResult';
import { DupontDetail, DupontSummary } from './DupontResult';
import { FinancialChecksDetail, FinancialChecksSummary } from './FinancialChecksResult';
import { LookupDetail, LookupSummary } from './LookupResult';
import { PeerDetail, PeerSummary } from './PeerResult';
import { ScreenDetail, ScreenSummary } from './ScreenResult';

const VIEWS: Record<TaskId, { Summary: (p: { ex: Execution }) => ReactNode; Detail: (p: { ex: Execution }) => ReactNode }> = {
  compare: { Summary: CompareSummary, Detail: CompareDetail },
  peer_compare: { Summary: PeerSummary, Detail: PeerDetail },
  screen: { Summary: ScreenSummary, Detail: ScreenDetail },
  dupont: { Summary: DupontSummary, Detail: DupontDetail },
  company_lookup: { Summary: LookupSummary, Detail: LookupDetail },
  financial_checks: { Summary: FinancialChecksSummary, Detail: FinancialChecksDetail },
};

type Tab = 'summary' | 'detail' | 'trace';

function planMetricIds(plan: Dict): string[] {
  const ids = new Set<string>();
  if (plan.group_by?.metric) ids.add(plan.group_by.metric);
  if (plan.outcome?.metric) ids.add(plan.outcome.metric);
  if (plan.metric) ids.add(plan.metric);
  (plan.metrics || []).forEach((m: string) => ids.add(m));
  (plan.conditions || []).forEach((c: Dict) => ids.add(c.metric));
  if (plan.sort_by?.metric) ids.add(plan.sort_by.metric);
  (plan.chain_order || []).forEach((m: string) => ids.add(m));
  return [...ids];
}

/** Follow-up phrasings that the offline rule parser is known to handle. */
export function followUps(ex: Execution, years: number[], adjacent: number[], companies: CompanyInfo[], sample: string): string[] {
  const p = ex.plan;
  const out: string[] = [];
  const otherYear = (pool: number[]) => pool.filter((y) => y !== Number(p.year)).sort((a, b) => b - a)[0];
  switch (p.task as TaskId) {
    case 'compare': {
      out.push(Number(p.group_by?.threshold_pp) === 10 ? '门槛改成20个百分点' : '把阈值改成10个百分点');
      if (p.outcome?.metric !== 'roe') out.push('结果指标换成ROE');
      if (p.summary !== 'mean_diff') out.push('改成比较平均变化');
      const y = otherYear(adjacent);
      if (y) out.push(`换成${y}年`);
      break;
    }
    case 'peer_compare': {
      const sub = companies.find((c) => c.code === p.company_code)?.sub_industry_by_year?.[p.year];
      if (p.sub_industry || p.peer_codes) out.push('恢复全部行业');
      else if (sub) out.push(`只看${sub}企业`);
      out.push(p.metric === 'roe' ? '改成资产负债率' : '换成ROE');
      const y = otherYear(years);
      if (y) out.push(`换成${y}年`);
      break;
    }
    case 'screen': {
      if (p.top_n !== 5) out.push('只看前5名');
      const y = otherYear(years);
      if (y) out.push(`换成${y}年`);
      break;
    }
    case 'dupont': {
      if ((p.chain_order || [])[0] !== 'equity_multiplier') out.push('用逆序替代');
      const by = Number(p.base_year ?? Number(p.year) - 1);
      if (years.includes(by - 1)) out.push(`改成${by - 1}到${by}年`);
      break;
    }
    case 'financial_checks': {
      const year = otherYear(years);
      if (year) out.push(`换成${year}年，还是看这五项`);
      const preferred = companies.find((c) => sample === 'c15' && c.code === '000858' && c.code !== p.company_code);
      const other = preferred ?? companies.find((c) => c.code !== p.company_code && c.years.includes(Number(p.year)));
      if (other) out.push(`换成${other.name}`);
      break;
    }
    case 'company_lookup': {
      if (!(p.metrics || []).includes('roe')) out.push('再加上ROE');
      const other = companies.find((c) => c.code !== p.company_code);
      if (other && sample !== 'demo') out.push(`换成${other.name}`);
      break;
    }
  }
  return out;
}

export function ResultView({
  ex,
  stepNo,
  steps,
  isLatest,
  followUpList,
  onFollowUp,
}: {
  ex: Execution;
  stepNo: number;
  steps?: Execution[];
  isLatest: boolean;
  followUpList: string[];
  onFollowUp: (q: string) => void;
}) {
  const cat = useCatalog();
  const readable = useReadableSummary();
  const [tab, setTab] = useState<Tab>('summary');
  useEffect(() => setTab('summary'), [ex.e1?.result_id]);
  const task = ex.plan.task as TaskId;
  const View = VIEWS[task];
  const diffs = (ex.diff || []).map((d) => diffText(d, cat));
  const parentIdx = ex.parent_plan_id && steps ? steps.findIndex((s) => s.e1?.plan_id === ex.parent_plan_id) : -1;
  const parentStep = parentIdx >= 0 ? parentIdx + 1 : Math.max(1, stepNo - 1);

  return (
    <section className={`result${ex.step_comparison ? ' has-compare' : ''}`} id="result" aria-labelledby="result-title">
      <div className="result-meta">
        <h2 className="task-tag" id="result-title">
          {TASK_LABEL[task] || task}
        </h2>
        <span>第 {stepNo} 步{!isLatest && ' · 回看'}</span>
        <span>{ex.mode === 'model' ? 'AI 模型理解' : '内置规则理解'}</span>
        <span className="verified">✓ 程序计算 · 可复算</span>
      </div>
      <p className="result-scope">{readable(ex.summary_zh)}</p>

      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        tabs={[
          { id: 'summary', label: ex.step_comparison ? '本步结论' : '结论' },
          { id: 'detail', label: '明细数据' },
          { id: 'trace', label: '口径与溯源' },
        ]}
      />

      {View ? (
        tab === 'summary' ? (
          <>
            {ex.step_comparison && (
              <Comparison cmp={ex.step_comparison} parentStep={parentStep} onShowTrace={() => setTab('trace')} />
            )}
            <View.Summary ex={ex} />
          </>
        ) : tab === 'detail' ? (
          <View.Detail ex={ex} />
        ) : (
          <div className="result-body">
            <dl className="plan-grid compact">
              {planRows(ex.plan, cat).map((r) => (
                <div key={r.label} className="plan-row">
                  <dt>{r.label}</dt>
                  <dd>{r.value}</dd>
                </div>
              ))}
            </dl>
            {diffs.length > 0 && (
              <p className="small">
                相对上一步的改动：{diffs.map((d) => `${d.field} ${d.from} → ${d.to}`).join('；')}
              </p>
            )}
            {task === 'financial_checks' ? (
              <p className="small muted">在「明细数据」逐项查看公式、原始报表金额和本次使用的年度。</p>
            ) : (
              <>
                <h3 className="sub-title">指标定义</h3>
                <ul className="formula-list">
                  {planMetricIds(ex.plan).map((id) => {
                    const m = cat.metric(id);
                    return (
                      <li key={id}>
                        <b>{m.zh_name}</b>
                        <span>= {cat.prettyFormula(m.formula) || '—'}</span>
                      </li>
                    );
                  })}
                </ul>
                <h3 className="sub-title">计算依据</h3>
                <p className="small muted">与深入研究使用同一套证据：每个数字的口径、公式、所用原始字段和精确值。</p>
                <QuickEvidence ex={ex} />
              </>
            )}
            {ex.step_comparison && <ComparisonTrace cmp={ex.step_comparison} parentStep={parentStep} />}
            <h3 className="sub-title">溯源编号</h3>
            <p className="small muted">
              每个结果都由研究编号、方案编号和结果编号唯一确定，导出的复算包可以按这些编号离线重算并核对。
            </p>
            <dl className="id-grid">
              <dt>研究</dt>
              <dd>
                <code>{ex.e1?.study_id}</code>
              </dd>
              <dt>方案</dt>
              <dd>
                <code>{ex.e1?.plan_id}</code>
              </dd>
              <dt>结果</dt>
              <dd>
                <code>{ex.e1?.result_id}</code>
              </dd>
              <dt>数据快照</dt>
              <dd>
                <code>{ex.snapshot_id}</code>
              </dd>
              <dt>计算规则</dt>
              <dd>
                <code>v{ex.result?.version}</code>
              </dd>
              <dt>样本公司</dt>
              <dd>{ex.e1?.member_count ?? '—'} 家</dd>
            </dl>
          </div>
        )
      ) : (
        <p className="muted">暂不支持展示该任务类型：{task}</p>
      )}

      {isLatest && followUpList.length > 0 && (
        <div className="followups">
          <span className="muted small">接着问：</span>
          {followUpList.map((q) => (
            <button key={q} type="button" className="chip-btn" onClick={() => onFollowUp(q)}>
              {q}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
