import { Fragment } from 'react';
import { useCatalog, useReadableSummary } from '../lib/catalog';
import { shortTitle } from '../lib/plan';
import { TASK_LABEL, clsx } from '../lib/format';
import type { HistoryItem } from '../lib/history';
import type { Catalog, Execution, SampleInfo, TaskId } from '../types';

interface Props {
  samples: SampleInfo[];
  sample: string;
  catalog: Catalog | null;
  steps: Execution[];
  selectedId: string | null;
  checkedIds: Set<string>;
  onSelect: (resultId: string) => void;
  onSampleChange: (s: string) => void;
  onNewStudy: () => void;
  history: HistoryItem[];
  onOpenHistory: (h: HistoryItem) => void;
  busy: boolean;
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
  onNewStudy,
  history,
  onOpenHistory,
  busy,
}: Props) {
  const sampleTitle = (k: string) => samples.find((x) => x.key === k)?.title.replace(/（.*$/, '') || k;
  const readable = useReadableSummary();
  const cat = useCatalog();
  const cov = catalog?.coverage;
  return (
    <aside className="sidebar" aria-label="数据集与研究记录">
      <div className="side-block">
        <label className="side-label" htmlFor="sample-select">
          数据集
        </label>
        <select id="sample-select" className="select" value={sample} onChange={(e) => onSampleChange(e.target.value)} disabled={busy}>
          {samples.map((s) => (
            <option key={s.key} value={s.key}>
              {s.title.replace(/（.*$/, '')}
            </option>
          ))}
        </select>
        {cov && (
          <p className="ds-meta">
            {[
              `${cov.company_count} 家`,
              `${cov.years[0]}–${cov.years[cov.years.length - 1]}`,
              `${cov.field_count} 个字段`,
              cov.unit ? `单位：${cov.unit}` : null,
            ]
              .filter(Boolean)
              .map((t, i) => (
                <Fragment key={i}>
                  {i > 0 && ' · '}
                  <span className="nowrap">{t}</span>
                </Fragment>
              ))}
          </p>
        )}
      </div>

      {steps.length > 0 ? (
      <div className="side-block grow">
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
                        {TASK_LABEL[task] || task}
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
        <div className="side-block grow" />
      )}

      {history.length > 0 && (
        <div className="side-block">
          <span className="side-label">历史</span>
          <ul className="history">
            {history.slice(0, 8).map((h) => (
              <li key={h.study_id}>
                <button type="button" className="hist-item" onClick={() => onOpenHistory(h)} disabled={busy}>
                  <span className="tl-sum" title={readable(h.title)}>
                    {(h.sample === sample && shortTitle(h.plan, cat)) || readable(h.title)}
                  </span>
                  <span className="hist-meta">
                    {sampleTitle(h.sample)} · {h.steps} 步 · {new Date(h.updated_at).toLocaleDateString('zh-CN', { month: 'numeric', day: 'numeric' })}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </aside>
  );
}
