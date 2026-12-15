import type { ReactNode } from 'react';
import { useCatalog } from '../lib/catalog';
import { TASK_LABEL } from '../lib/format';

/** Home: one question, one input, a handful of examples. Everything else lives in 帮助. */
export function Welcome({
  composer,
  showExamples,
  onPick,
  onHelp,
  onPickResearch,
  modelConfigured,
}: {
  composer: ReactNode;
  showExamples: boolean;
  onPick: (q: string) => void;
  onHelp: () => void;
  onPickResearch?: (q: string) => void;
  modelConfigured?: boolean;
}) {
  const { catalog } = useCatalog();
  if (!catalog) return null;
  const cov = catalog.coverage;
  const examples = catalog.examples.slice(0, 5);
  const short = (n: string) => n.replace(/（.*$/, '');
  const [a, b] = catalog.companies.slice(0, 2).map((c) => short(c.name));
  const last = cov.years[cov.years.length - 1];
  const research = a
    ? modelConfigured
      ? [`${a}这几年的赚钱能力是变好还是变差了？在同行里处于什么位置？`, ...(b ? [`${a}和${b}谁的盈利更稳、现金流更好？`] : [])]
      : [`${a}${last}年赚钱能力怎么样`, `${a}${last}年的资产负债率在同业中排第几`]
    : [];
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
                  <button type="button" className="example-btn" onClick={() => onPickResearch(q)}>
                    <span className="ex-task">深入研究</span>
                    <span className="ex-q">{q}</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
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
