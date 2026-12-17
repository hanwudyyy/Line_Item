import { useCatalog, useReadableSummary } from '../lib/catalog';
import { SOURCE_LABEL, STATUS_META, TASK_LABEL } from '../lib/format';
import { diffText, formulaList, planRows } from '../lib/plan';
import type { Dict, ParseResponse, TaskId } from '../types';
import { Badge, Callout, Disclosure, Spinner } from './ui';
import { ScopeAdvice } from './ScopeAdvice';

interface Props {
  parsed: ParseResponse | null;
  question: string;
  stale: string | null;
  confirming: boolean;
  onConfirm: () => void;
  onDiscard: () => void;
  onAnswer: (text: string) => void;
  onEdit: () => void;
  onAskAsNew?: () => void;
  onSwitchSample: (sample: string, question: string) => void;
  onAsk: (question: string) => void;
  onImport: () => void;
}

function PeerPreview({ plan }: { plan: Dict }) {
  const cat = useCatalog();
  const codes = plan.peer_codes && new Set<string>(plan.peer_codes);
  const eligible = (cat.catalog?.companies || []).filter((c) =>
    c.years.includes(plan.year) && c.industry_by_year?.[plan.year] === plan.industry,
  );
  const members = eligible.filter((c) => codes ? codes.has(c.code)
    : !plan.sub_industry || c.sub_industry_by_year?.[plan.year] === plan.sub_industry);
  const unlabeled = plan.sub_industry ? eligible.filter((c) => !c.sub_industry_by_year?.[plan.year]) : [];
  return (
    <>
      <Disclosure summary={`核对候选名单 · ${members.length} 家（含目标公司）`} defaultOpen={Boolean(codes)}>
        <p>{members.map((c) => cat.companyLabel(c.code)).join('、')}</p>
        {unlabeled.length > 0 && <p>当年缺少细分标签，未纳入：{unlabeled.map((c) => cat.companyLabel(c.code)).join('、')}</p>}
      </Disclosure>
      <p className="footnote">
        按代码去重，缺少有效指标的公司不参与排名和中位数计算。按未舍入值排序，同值并列，名次不代表表现优劣。
        {plan.sample === 'c15' && '可在问题中写“只看白酒企业”或“只选汾酒、茅台、五粮液”。'}
      </p>
    </>
  );
}

export function PlanReview({ parsed, question, stale, confirming, onConfirm, onDiscard, onAnswer, onEdit, onAskAsNew, onSwitchSample, onAsk, onImport }: Props) {
  const cat = useCatalog();
  const readable = useReadableSummary();

  if (stale && !parsed) {
    return (
      <section className="card plan-card">
        <Callout
          tone="warn"
          title="这个方案已经过期"
          action={
            <button type="button" className="btn btn-secondary btn-sm" onClick={onEdit}>
              重新生成方案
            </button>
          }
        >
          {stale}
        </Callout>
      </section>
    );
  }
  if (!parsed) return null;

  const cand = parsed.candidate;
  const meta =
    cand.status === 'missing_data' && cand.missing?.kind === 'not_applicable'
      ? { text: '指标不适用', tone: 'amber' as const }
      : STATUS_META[cand.status] || { text: cand.status, tone: 'red' as const };
  const executable =
    (cand.status === 'executable' || cand.status === 'executable_with_defaults') &&
    cand.validation?.ok === true &&
    Boolean(parsed.candidate_digest && parsed.operation_id);
  const task = cand.plan?.task as TaskId | undefined;
  const rows = planRows(cand.plan, cat, cand.explanation?.field_sources);
  const defaults = cand.explanation?.defaults_used || [];
  const formulas = formulaList(cand.explanation?.formulas, cat);
  const diffs = (cand.diff || []).map((d) => diffText(d, cat));
  const advice = !executable && parsed.scope_advice && parsed.scope_advice.issues.length > 0 ? parsed.scope_advice : null;

  return (
    <section className="card plan-card" aria-labelledby="plan-title" id="plan">
      <header className="card-head">
        <div>
          <div className="eyebrow">核对方案 · 确认后才计算</div>
          <h2 className="card-title" id="plan-title">
            {executable
              ? '我是这样理解你的问题的'
              : advice
                ? '当前数据集回答不了这个问题'
                : cand.status === 'clarify'
                ? '有一处说法需要你确认'
                : '这个问题暂时不能直接计算'}
          </h2>
          <p className="card-desc question-echo" title={question}>“{question}”</p>
        </div>
        <div className="card-aside">
          {task && !advice && <Badge tone="ink">{TASK_LABEL[task] || task}</Badge>}
          <Badge tone={advice ? 'red' : meta.tone}>{advice ? '超出数据范围' : meta.text}</Badge>
        </div>
      </header>

      {advice && <ScopeAdvice advice={advice} onSwitch={onSwitchSample} onAsk={onAsk} onImport={onImport} />}

      {executable && (
        <>
          <p className="plan-summary">{readable(cand.summary_zh)}</p>

          {diffs.length > 0 && (
            <div className="diff-box">
              <div className="diff-title">相对上一步，这次只改了：</div>
              {diffs.map((d) => (
                <div key={d.field} className="diff-row">
                  <span className="diff-field">{d.field}</span>
                  <span className="diff-old">{d.from}</span>
                  <span aria-hidden>→</span>
                  <span className="diff-new">{d.to}</span>
                </div>
              ))}
            </div>
          )}

          <dl className="plan-grid">
            {rows.map((r) => {
              const s = r.source ? SOURCE_LABEL[r.source] : undefined;
              return (
                <div key={r.label} className={`plan-row ${r.source === 'default' ? 'is-default' : ''}`}>
                  <dt>{r.label}</dt>
                  <dd>
                    <span>{r.value}</span>
                    {s && <span className={`src src-${s.tone}`}>{s.text}</span>}
                  </dd>
                </div>
              );
            })}
          </dl>
          {task === 'peer_compare' && cand.plan && <PeerPreview plan={cand.plan} />}

          {defaults.length > 0 && (
            <Callout tone="warn" title="以下设置是系统替你补上的，请确认是否符合你的本意">
              <ul className="plain-list">
                {defaults.map((d) => (
                  <li key={d}>{d}</li>
                ))}
              </ul>
              <span className="muted">不符合的话，在问题里写明（例如“门槛 10 个百分点”“2022 年”）再解析一次即可。</span>
            </Callout>
          )}

          {formulas.length > 0 && (
            <Disclosure summary={`用到的指标怎么算（${formulas.length} 个）`}>
              <ul className="formula-list">
                {formulas.map((f) => (
                  <li key={f.id}>
                    <b>{f.name}</b>
                    <span>= {cat.prettyFormula(f.formula)}</span>
                  </li>
                ))}
              </ul>
            </Disclosure>
          )}

          <div className="plan-actions">
            <button type="button" className="btn btn-primary btn-lg" onClick={onConfirm} disabled={confirming}>
              {confirming ? <Spinner label="正在计算…" /> : '确认方案，开始计算'}
            </button>
            <button type="button" className="btn btn-ghost" onClick={onEdit} disabled={confirming}>
              修改问题
            </button>
            <span className="muted small">确认前不会执行任何计算；方案由程序校验，不会让模型直接算数。</span>
          </div>
        </>
      )}

      {cand.status === 'clarify' && !advice && (
        <div className="clarify">
          <Callout tone="warn" title={cand.clarification?.question || cand.summary_zh} />
          {(cand.clarification?.options?.length || 0) > 0 && (
            <div className="option-list">
              <div className="muted small">选一个最接近你意思的说法，系统会据此重新理解：</div>
              {cand.clarification?.options?.map((opt) => (
                <button key={opt} type="button" className="option-btn" onClick={() => onAnswer(opt)}>
                  {opt}
                  <span aria-hidden>→</span>
                </button>
              ))}
            </div>
          )}
          <div className="plan-actions">
            <button type="button" className="btn btn-ghost" onClick={onEdit}>
              换个说法重新提问
            </button>
          </div>
        </div>
      )}

      {!advice && cand.status === 'missing_data' && cand.missing?.kind === 'not_applicable' && (
        <Callout
          tone="warn"
          title={`这个指标不适用于${cand.missing.template_zh || '当前行业'}`}
          action={
            <button type="button" className="btn btn-secondary btn-sm" onClick={onEdit}>
              修改问题
            </button>
          }
        >
          {(cand.missing.not_applicable || []).map((n) => (
            <p key={n.metric_id}>
              <b>{n.zh_name}</b>：{n.reason}。
            </p>
          ))}
          {(cand.missing.alternatives_zh?.length || 0) > 0 && (
            <p>可以改看：{cand.missing.alternatives_zh?.join('、')}。</p>
          )}
          <p className="muted small">
            {cand.missing.template_zh}的报表结构与一般企业不同，这类指标即使能凑出数字也没有可比意义，因此不计算。
          </p>
        </Callout>
      )}

      {!advice && cand.status === 'missing_data' && cand.missing?.kind !== 'not_applicable' && (
        <Callout
          tone="error"
          title="当前数据集缺少计算所需的数据"
          action={
            <button type="button" className="btn btn-secondary btn-sm" onClick={onEdit}>
              修改问题
            </button>
          }
        >
          <p>{cand.missing?.reason || cand.summary_zh}</p>
          {(cand.missing?.missing_years?.length || 0) > 0 && (cand.missing?.available_years?.length || 0) > 0 && (
            <p>当前数据集可用年份：{cand.missing?.available_years?.join('、')}</p>
          )}
          {(cand.missing?.missing_fields?.length || 0) > 0 && (
            <p>缺少字段：{cand.missing?.missing_fields?.map((f) => cat.catalog?.fields?.[f] || f).join('、')}</p>
          )}
          <p className="muted small">系统不会把缺失数据当成 0 来算。可以换一个年份或指标，或切换到字段更全的数据集。</p>
        </Callout>
      )}

      {!advice && cand.status === 'rejected' && (
        <Callout tone="error" title="这个请求超出了本工具的能力范围">
          <p>{cand.rejection?.reason || cand.summary_zh}</p>
          <ul className="plain-list muted">
            {(cat.catalog?.boundaries || []).map((b) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        </Callout>
      )}

      {!advice && !executable && !['clarify', 'missing_data', 'rejected'].includes(cand.status) && (
        <Callout
          tone="error"
          title={cand.status === 'backend_error' ? '解析服务出错' : '方案没有通过校验'}
          action={
            <button type="button" className="btn btn-secondary btn-sm" onClick={onEdit}>
              修改问题
            </button>
          }
        >
          {cand.validation?.error || cand.error || cand.summary_zh || '请调整问法后重试。'}
          {cand.mode === 'model' && <p className="muted small">可以把“理解问题用”切换到“内置规则”再试一次。</p>}
        </Callout>
      )}

      {!executable && onAskAsNew && (
        <Callout
          tone="info"
          title="这是一个新问题吗？"
          action={
            <button type="button" className="btn btn-primary btn-sm" onClick={onAskAsNew}>
              作为新问题提问
            </button>
          }
        >
          刚才是按“修改上一步”来理解的。如果你想做另一类分析（比如从分组比较换成同业排名），请作为新问题提问。
        </Callout>
      )}

      {!executable && (
        <div className="plan-actions end">
          <button type="button" className="btn btn-ghost btn-sm" onClick={onEdit}>
            修改问题
          </button>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onDiscard}>
            关闭
          </button>
        </div>
      )}
    </section>
  );
}
