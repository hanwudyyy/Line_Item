import { useState } from 'react';
import { useCatalog } from '../lib/catalog';
import { fmtSigned, isNum } from '../lib/format';
import type { AgentRun, Dict, Execution, MandatoryBatch, MandatoryCheck } from '../types';
import { Badge, Callout, Disclosure, Section, Spinner } from './ui';

const STATUS: Record<string, { text: string; tone: string }> = {
  completed: { text: '已完成', tone: 'green' },
  skipped: { text: '已跳过', tone: 'gray' },
  failed: { text: '失败', tone: 'red' },
};

const EVIDENCE: Array<[keyof AgentRun, string, string]> = [
  ['supporting_evidence', '支持原结论', 'green'],
  ['contrary_evidence', '与原结论相反或敏感', 'red'],
  ['alternative_perspective_evidence', '换个角度看', 'blue'],
  ['inconclusive_evidence', '证据不足 / 无法判断', 'gray'],
];

function CheckRow({ c }: { c: MandatoryCheck }) {
  const { humanize } = useCatalog();
  const s = STATUS[c.status] || { text: c.status, tone: 'gray' };
  const moved: Dict[] = c.details?.moved_companies || [];
  return (
    <li className="check-row">
      <Badge tone={s.tone}>{s.text}</Badge>
      <div>
        <div>{humanize(c.summary_zh || c.reason || c.check_id)}</div>
        {c.reason && c.reason !== c.summary_zh && <div className="muted small">{humanize(c.reason)}</div>}
        {moved.length > 0 && (
          <div className="muted small">换组公司：{moved.map((m) => m.name || m.code).join('、')}</div>
        )}
      </div>
    </li>
  );
}

function Verdict({ base, checks }: { base?: number | null; checks: MandatoryCheck[] }) {
  const { humanize } = useCatalog();
  if (!isNum(base) || base === 0) return null;
  const comparable = checks.filter((c) => c.status === 'completed' && isNum(c.details?.group_diff_pp));
  if (!comparable.length) return null;
  const flipped = comparable.filter((c) => Math.sign(c.details?.group_diff_pp) !== Math.sign(base));
  const dir = base > 0 ? '高于' : '低于';
  if (!flipped.length) {
    return (
      <div className="check-verdict">
        <Callout tone="ok" title="结论方向稳定">
          原结果中观察组{dir}对照组（{fmtSigned(base)} 个百分点）；{comparable.length} 项换口径的重算方向全部一致。
        </Callout>
      </div>
    );
  }
  return (
    <div className="check-verdict">
      <Callout tone="warn" title="结论对口径敏感">
        原结果中观察组{dir}对照组（{fmtSigned(base)} 个百分点），但 {comparable.length} 项重算中有 {flipped.length} 项方向相反（
        {flipped.map((c) => `${humanize(c.summary_zh?.split('：')[0]) || c.check_id} ${fmtSigned(c.details?.group_diff_pp)} 个百分点`).join('；')}
        ）。这说明结论依赖于具体门槛或年份的选择，下结论前要谨慎。
      </Callout>
    </div>
  );
}

function evidenceText(e: Dict): string {
  return String(e.summary_zh || e.conclusion_zh || e.claim_zh || e.text || e.description || e.result_id || JSON.stringify(e));
}

interface Props {
  target: Execution;
  batches: MandatoryBatch[];
  agentRun: AgentRun | null;
  modelConfigured: boolean;
  onOpenModelSettings?: () => void;
  runningChecks: boolean;
  runningAgent: boolean;
  agentStatus: string;
  onRunChecks: () => void;
  onRunAgent: (opts: { model: boolean; rounds: number }) => void;
  onCancelAgent: () => void;
}

export function RobustnessPanel({
  target,
  batches,
  agentRun,
  modelConfigured,
  onOpenModelSettings,
  runningChecks,
  runningAgent,
  agentStatus,
  onRunChecks,
  onRunAgent,
  onCancelAgent,
}: Props) {
  const [useModel, setUseModel] = useState(false);
  const [rounds, setRounds] = useState(2);
  const rid = target.e1?.result_id;
  const mine = batches.filter((b) => b.primary_result_id === rid);
  const latest = mine[mine.length - 1];
  const agent = agentRun && (!agentRun.primary_result_id || agentRun.primary_result_id === rid) ? agentRun : null;
  const busy = runningChecks || runningAgent;

  return (
    <Section
      id="robust"
      title="稳健性检查"
      desc="换几种预先固定的口径重算，看结论是不是只因为某个门槛或年份恰好这样选。"
      aside={latest && <Badge tone="green">已检查 {latest.completed_count} 项</Badge>}
    >
      <div className="robust-actions">
        <button type="button" className="btn btn-secondary" onClick={onRunChecks} disabled={busy}>
          {runningChecks ? <Spinner label="正在重算…" /> : latest ? '再运行一次稳健性检查' : '运行稳健性检查'}
        </button>
        <span className="muted small">约几秒，不调用模型，结果会写入研究记录和报告。</span>
      </div>

      {latest ? (
        <div className="check-block">
          <div className="check-meta">
            第 {latest.batch_no} 批 · 完成 {latest.completed_count} · 跳过 {latest.skipped_count} · 失败 {latest.failed_count}
          </div>
          <ul className="check-list">
            {latest.checks.map((c) => (
              <CheckRow key={c.check_id} c={c} />
            ))}
          </ul>
          {mine.length > 1 && <p className="muted small">此前还运行过 {mine.length - 1} 批，内容见导出报告。</p>}
          <Verdict base={target.group_diff_pp} checks={latest.checks} />
        </div>
      ) : (
        !runningChecks && <p className="empty-hint">还没有对这个结果做过稳健性检查。</p>
      )}

      <Disclosure key={`agent-${rid}-${Boolean(agent)}`} summary="高级：让研究助手在检查之外继续探索" defaultOpen={Boolean(agent)}>
        <p className="small">
          研究助手会先跑完上面的检查，再在 12 次工具调用的预算内尝试其他口径，并把发现按“支持 / 相反 / 换角度 / 证据不足”归类。它只能调用白名单里的计算工具，不能改动你的主结论。
        </p>
        <div className="agent-opts">
          <label className="check-inline">
            <input
              type="checkbox"
              checked={useModel && modelConfigured}
              disabled={busy}
              onChange={(e) => {
                if (!modelConfigured && onOpenModelSettings) {
                  onOpenModelSettings();
                  return;
                }
                setUseModel(e.target.checked);
              }}
            />
            让模型提出探索方向
            {!modelConfigured && (
              <button type="button" className="link-btn" onClick={onOpenModelSettings}>
                （去配置模型）
              </button>
            )}
          </label>
          <label className="check-inline">
            最多探索
            <select value={rounds} onChange={(e) => setRounds(Number(e.target.value))} disabled={busy} aria-label="探索轮次">
              {[1, 2, 3].map((n) => (
                <option key={n} value={n}>
                  {n} 轮
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() => onRunAgent({ model: useModel && modelConfigured, rounds })}
          >
            {runningAgent ? <Spinner label="研究助手运行中…" /> : '启动研究助手'}
          </button>
          {runningAgent && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={onCancelAgent}>
              停止探索
            </button>
          )}
        </div>
        {runningAgent && agentStatus && (
          <p className="agent-status" aria-live="polite">
            {agentStatus}
          </p>
        )}
        {agent && !runningAgent && (
          <div className="agent-result">
            <Callout tone={agent.degraded_mode ? 'warn' : 'info'} title={agent.degraded_mode ? '模型不可用，已退回只做必跑检查' : '研究助手已完成'}>
              {agent.stop_explanation}
              {agent.budget && (
                <span className="muted">
                  {' '}
                  · 已用 {agent.budget.used_calls}/{agent.budget.max_calls} 次调用
                </span>
              )}
            </Callout>
            {EVIDENCE.map(([key, title, tone]) => {
              const list = (agent[key] as Dict[] | undefined) || [];
              if (!list.length) return null;
              return (
                <div key={String(key)} className="evidence">
                  <div className="evidence-head">
                    <Badge tone={tone}>{title}</Badge>
                    <span className="muted small">{list.length} 项</span>
                  </div>
                  <ul className="plain-list">
                    {list.map((e, i) => (
                      <li key={i}>{evidenceText(e)}</li>
                    ))}
                  </ul>
                </div>
              );
            })}
            {agent.run_metrics && agent.run_mode !== 'mandatory_only' && (
              <p className="muted small">
                模型提出 {agent.run_metrics.valid_proposals ?? 0} 个有效探索方向（另有 {agent.run_metrics.rejected_requests ?? 0} 个被规则拒绝）·
                实际执行 {agent.run_metrics.executed_checks ?? 0} 项 · 因预算或条件不满足跳过 {agent.run_metrics.skipped_requests ?? 0} 项
              </p>
            )}
            {(agent.open_questions?.length || 0) > 0 && (
              <div className="evidence">
                <div className="evidence-head">
                  <Badge tone="amber">待你判断的问题</Badge>
                </div>
                <ul className="plain-list">
                  {agent.open_questions?.map((q, i) => (
                    <li key={i}>{typeof q === 'string' ? q : evidenceText(q)}</li>
                  ))}
                </ul>
              </div>
            )}
            {EVIDENCE.every(([k]) => !((agent[k] as Dict[] | undefined) || []).length) && (
              <p className="muted small">本次没有额外的探索性发现，主结论与上面的稳健性检查保持不变。</p>
            )}
          </div>
        )}
      </Disclosure>
    </Section>
  );
}
