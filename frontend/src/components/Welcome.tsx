import type { ReactNode } from 'react';
import { useCatalog } from '../lib/catalog';
import { TASK_LABEL } from '../lib/format';
import { researchExamplePlan } from '../lib/researchExamples';

/** Home: one question, one input, a handful of examples. Everything else lives in 帮助. */
export function Welcome({
  composer,
  showExamples,
  onPick,
  onHelp,
  onPickResearch,
  modelConfigured,
  mode = 'rule',
}: {
  composer: ReactNode;
  showExamples: boolean;
  onPick: (q: string) => void;
  onHelp: () => void;
  onPickResearch?: (q: string, engine: 'auto' | 'rule') => void;
  modelConfigured?: boolean;
  mode?: 'rule' | 'model';
}) {
  const { catalog } = useCatalog();
  if (!catalog) return null;
  const cov = catalog.coverage;
  const examples = catalog.examples.slice(0, 5);
  const plan = researchExamplePlan(mode, Boolean(modelConfigured), catalog.companies.map((c) => c.name), cov.years[cov.years.length - 1], catalog.statement_template);
  const research = plan.questions;
  return (
    <div className="welcome">
      <h1 className="welcome-title">你想从财报中了解什么？</h1>
      <p className="welcome-sub">
        {cov.industries.join('、')} · {cov.company_count} 家上市公司 · {cov.years[0]}–{cov.years[cov.years.length - 1]} 年报
      </p>
      {composer}
      {showExamples && (
        <>
          <ul className="examples" aria-label="示例问题">
            {examples.map((e) => (
              <li key={e.question}>
                <button type="button" className="example-btn" onClick={() => onPick(e.question)}>
                  <span className="ex-task">{TASK_LABEL[e.task]}</span>
                  <span className="ex-q">{e.question}</span>
                </button>
              </li>
            ))}
          </ul>
          {onPickResearch && research.length > 0 && (
            <ul className="examples" aria-label="深入研究示例">
              {research.map((q) => (
                <li key={q}>
                  <button type="button" className="example-btn" onClick={() => onPickResearch(q, plan.engine)}>
                    <span className="ex-task">深入研究</span>
                    <span className="ex-q">{q}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {onPickResearch && plan.note && <p className="muted small welcome-note">{plan.note}</p>}
          <p className="welcome-foot">
            只做同业对比与描述性统计，不做预测、估值或投资建议。
            <button type="button" className="link-btn" onClick={onHelp}>
              能做什么、怎么算 →
            </button>
          </p>
        </>
      )}
    </div>
  );
}
