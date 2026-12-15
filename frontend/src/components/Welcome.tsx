import type { ReactNode } from 'react';
import { useCatalog } from '../lib/catalog';
import { TASK_LABEL } from '../lib/format';
import { researchExamplePlan } from '../lib/researchExamples';

/** 首页：一个问题、一个输入框；第一次使用时给 3 个能算的示例，提过问题后不再出现。 */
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
  // 只放 3 个：两个不同类型的快速回答 + 一个深入研究；全部由数据集实际覆盖拼出，保证能算
  const seen = new Set<string>();
  const quick = examples.filter((e) => (seen.has(e.task) ? false : (seen.add(e.task), true))).slice(0, 2);
  const chips: Array<{ q: string; task?: string; research?: boolean }> = [
    ...quick.map((e) => ({ q: e.question, task: e.task })),
    ...(plan.questions[0] ? [{ q: plan.questions[0], research: true }] : []),
  ];
  return (
    <div className="welcome">
      <p className="welcome-eyebrow">Every number has a story.</p>
      <h1 className="welcome-title">你想从财报中了解什么？</h1>
      <p className="welcome-sub">
        {cov.industries.join('、')} · {cov.company_count} 家上市公司 · {cov.years[0]}–{cov.years[cov.years.length - 1]} 年报
      </p>
      {composer}
      {showExamples && chips.length > 0 && (
        <div className="starter" aria-label="可以这样问">
          <span className="starter-label">可以这样问</span>
          {chips.map((c) => (
            <button
              key={c.q}
              type="button"
              className="starter-chip"
              onClick={() => (c.research ? onPickResearch?.(c.q, plan.engine) : onPick(c.q))}
              title={c.research ? '深入研究示例' : `${TASK_LABEL[c.task as keyof typeof TASK_LABEL] || ''}示例`}
            >
              {c.research && <span className="starter-tag">深入</span>}
              {c.q}
            </button>
          ))}
        </div>
      )}
      <p className="welcome-foot">
        只做同业对比与描述性统计，不做预测、估值或投资建议。
        <button type="button" className="link-btn" onClick={onHelp}>
          能做什么、怎么算 →
        </button>
      </p>
    </div>
  );
}
