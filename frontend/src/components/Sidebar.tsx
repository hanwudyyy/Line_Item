import { Brand } from './Brand';
import { DataPanel } from './DataPanel';
import { useCatalog, useFriendlyText, useReadableSummary } from '../lib/catalog';
import { shortTitle } from '../lib/plan';
import { TASK_LABEL, clsx, taskLabelOf } from '../lib/format';
import type { Catalog, Execution, QuestionLogItem, SampleInfo, TaskId } from '../types';
import { Q_STATUS } from './QuestionLog';

interface Props {
  samples: SampleInfo[];
  sample: string;
  catalog: Catalog | null;
  steps: Execution[];
  selectedId: string | null;
  checkedIds: Set<string>;
  onSelect: (resultId: string) => void;
  onSampleChange: (s: string, company?: string) => void;
  switching: string | null;
  onImportIndustry: () => void;
  onNewStudy: () => void;
  questions: QuestionLogItem[];
  questionsLoaded?: boolean;
  activeRunId?: string | null;
  activeStudyId?: string | null;
  onOpenQuestion?: (q: QuestionLogItem) => void;
  onOpenLog?: () => void;
  busy: boolean;
}

function when(iso: string) {
  const d = new Date(iso);
  return d.toDateString() === new Date().toDateString()
    ? d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' });
}

export function Sidebar({
  samples,
  sample,
  catalog,
  steps,
  selectedId,
  checkedIds,
  onSelect,
  onSampleChange,
  switching,
  onImportIndustry,
  onNewStudy,
  questions,
  questionsLoaded = true,
  activeRunId,
  activeStudyId,
  onOpenQuestion,
  onOpenLog,
  busy,
}: Props) {
  const sampleTitle = (k: string) =>
    samples.find((x) => x.key === k)?.title.replace(/（.*$/, '').replace(/^(美股|A股)·/, '') || k;
  const readable = useReadableSummary();
  const friendly = useFriendlyText();
  // 连续重复提交的同一个问题只显示一条，后面标出次数
  const grouped: Array<{ q: QuestionLogItem; n: number }> = [];
  for (const q of questions.slice(0, 60)) {
    const last = grouped[grouped.length - 1];
    if (last && last.q.mode === q.mode && last.q.run_id === q.run_id && last.q.result_id === q.result_id && last.q.question === q.question && last.q.sample === q.sample) last.n += 1;
    else grouped.push({ q, n: 1 });
  }
  const cat = useCatalog();
  return (
    <aside className="sidebar" aria-label="数据集与研究记录">
      <div className="side-brand">
        <div className="side-brand-text">
          <Brand variant="lockup" />
          <span className="brand-name">财报研究助手</span>
        </div>
        <button type="button" className="new-btn" onClick={onNewStudy} disabled={busy} title="新研究" aria-label="新研究">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden>
            <path d="M8 3.25v9.5M3.25 8h9.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          </svg>
        </button>
      </div>
      <DataPanel
        samples={samples}
        sample={sample}
        switching={switching}
        catalog={catalog}
        onSampleChange={onSampleChange}
        onManage={onImportIndustry}
        busy={busy}
      />

      {steps.length > 0 ? (
      <div className="side-block">
        <div className="side-head">
          <span className="side-label">本次研究{steps.length > 0 && ` · ${steps.length} 步`}</span>
          {steps.length > 0 && (
            <button type="button" className="link-btn" onClick={onNewStudy} disabled={busy}>
              ＋ 新研究
            </button>
          )}
        </div>
        {steps.length === 0 ? null : (
          <ol className="timeline">
            {steps.map((ex, i) => {
              const rid = ex.e1?.result_id;
              const task = ex.plan.task as TaskId;
              return (
                <li key={rid}>
                  <button
                    type="button"
                    className={clsx('tl-item', rid === selectedId && 'active')}
                    onClick={() => onSelect(rid)}
                    aria-current={rid === selectedId ? 'step' : undefined}
                  >
                    <span className="tl-dot" aria-hidden>
                      {i + 1}
                    </span>
                    <span className="tl-body">
                      <span className="tl-title">
                        {taskLabelOf(ex.plan) || task}
                        {checkedIds.has(rid) && <span className="tl-check" title="已做稳健性检查">✓</span>}
                      </span>
                      <span className="tl-sum" title={readable(ex.summary_zh)}>
                        {shortTitle(ex.plan, cat) || readable(ex.summary_zh)}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>
        )}
      </div>
      ) : (
        null
      )}

      <div className="side-block side-qlog">
        <div className="side-head">
          <span className="side-label">提问记录</span>
          {onOpenLog && questions.length > 0 && (
            <button type="button" className="link-btn small" onClick={onOpenLog}>
              全部
            </button>
          )}
        </div>
        {questions.length === 0 ? (
          questionsLoaded ? <p className="side-empty">提交的问题会出现在这里，包括没算出来的。</p> : <div className="side-skeleton" aria-hidden><i /><i /><i /></div>
        ) : (
          <ul className="history">
            {grouped.slice(0, 30).map(({ q, n }) => {
              const st = Q_STATUS[q.status] || { text: q.status, tone: 'gray', hint: '' };
              const active = activeRunId ? q.run_id === activeRunId :
                Boolean(!q.run_id && q.study_id === activeStudyId && q.result_id && q.result_id === selectedId);
              return (
                <li key={q.question_id}>
                  <button
                    type="button"
                    className={clsx('hist-item', active && 'active')}
                    onClick={() => onOpenQuestion?.(q)}
                    disabled={busy || q.status === 'submitted'}
                    title={`${q.question}\n${st.hint}${q.detail && q.status !== 'done' && q.status !== 'awaiting_confirmation' ? '：' + friendly(q.detail) : ''}${n > 1 ? `\n连续提交了 ${n} 次` : ''}`}
                  >
                    <span className="tl-sum">{q.question}{n > 1 && <span className="hist-count">×{n}</span>}</span>
                    <span className="hist-meta">
                      <span className={`q-dot q-${st.tone}`} aria-hidden />
                      <span className="hist-meta-text">
                        {st.text} · {q.mode === 'quick' ? '快速' : q.mode === 'followup' ? '追问' : '研究'} ·{' '}
                        {sampleTitle(q.sample || '')} · {when(q.created_at)}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>

    </aside>
  );
}
