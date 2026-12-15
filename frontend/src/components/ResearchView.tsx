import { useEffect, useState } from 'react';
import { useCatalog, useReadableSummary } from '../lib/catalog';
import { clsx } from '../lib/format';
import type { ResearchAction, ResearchConclusion, ResearchRecord, ResearchResult, ResearchStep } from '../types';
import { Badge, Callout, Disclosure, Spinner } from './ui';

const OP_LABEL: Record<string, string> = {
  peer_set: '定义比较对象',
  series: '多年取值',
  cross_section: '同业分布与位置',
  trend: '区间变化',
  decompose: '拆解',
  screen: '条件筛选',
  group_compare: '分组比较',
  derive: '衍生指标',
  diff_results: '结果对比',
};

const ACTOR: Record<string, { text: string; tone: string }> = {
  rule: { text: '规则', tone: 'gray' },
  model: { text: '模型提出', tone: 'blue' },
  guard: { text: '程序补参照', tone: 'amber' },
  user: { text: '用户', tone: 'ink' },
  program: { text: '程序', tone: 'gray' },
};

const ACTION_ZH: Record<string, string> = {
  plan: '提出研究计划',
  confirm: '确认执行',
  authorize_budget: '授权自动研究',
  propose_steps: '提议追加分析',
  add_steps: '追加分析',
  add_reference: '自动补参照',
  finish: '结束研究',
  clarify: '请求澄清',
  decline: '不执行追加分析',
  invalid: '输出不合法',
  conclude: '生成结论',
};

const STATUS: Record<string, { text: string; tone: string }> = {
  awaiting_confirmation: { text: '等你确认', tone: 'amber' },
  done: { text: '研究完成', tone: 'green' },
  budget_exhausted: { text: '预算用尽（部分完成）', tone: 'amber' },
  needs_clarification: { text: '需要你补充', tone: 'amber' },
  needs_model: { text: '需要模型', tone: 'amber' },
  missing_data: { text: '数据不足', tone: 'red' },
  rejected: { text: '超出能力范围', tone: 'red' },
  failed: { text: '未能生成计划', tone: 'red' },
};

const SOURCE_ZH: Record<string, string> = {
  rule_fast_path: '问法明确，按内置规则直接理解（未调用模型）',
  rule_only: '按内置规则理解（含默认设置）',
  rule_after_model_error: '模型服务不可用，改用内置规则理解',
  model: '由模型拆解问题并提出计划，程序已校验',
  guard: '越界请求，已拦截',
};

const SIGNAL_ZH: Record<string, string> = {
  single_point: '单一时间点',
  small_sample: '样本少',
  high_missing: '缺失多',
  outlier_target: '处于极端位置',
  target_missing: '目标缺数据',
  inconclusive: '差异未获支持',
  empty_result: '结果为空',
  sign_change: '变化率不可用',
  order_sensitive: '归因顺序敏感',
};

function useDescribe() {
  const cat = useCatalog();
  return (step: Pick<ResearchStep, 'op' | 'args'>): string => {
    const a = step.args as Record<string, any>;
    const m = (id?: string) => (id ? cat.metricName(id) : '');
    const c = (code?: string) => (code ? cat.companyName(code) || code : '');
    const peers = (p: unknown) =>
      p && typeof p === 'object' ? `（${(p as { ref: string }).ref} 名单）` : typeof p === 'string' ? `（${p}）` : '';
    switch (step.op) {
      case 'peer_set':
        return a.codes
          ? `${a.year} 年指定名单 ${a.codes.length} 家`
          : a.size_near
            ? `${a.year} 年与 ${c(a.size_near.company)} 规模相近的 ${a.size_near.k ?? 5} 家`
            : `${a.year} 年${a.industry || '同行业'}`;
      case 'series':
        return `${c(a.company)}：${(a.metrics || []).map(m).join('、')}，${a.years?.[0]}${a.years?.length > 1 ? `–${a.years[a.years.length - 1]}` : ''} 年`;
      case 'cross_section':
        return `${a.year} 年${m(a.metric)}的同业分布${peers(a.peers)}${a.target ? `，看 ${c(a.target)} 的位置` : ''}`;
      case 'trend':
        return `${c(a.company)} ${m(a.metric)} ${a.start_year}→${a.end_year}`;
      case 'decompose':
        return `${c(a.company)} ${a.kind === 'dupont' ? '杜邦分解' : a.kind === 'profit' ? '净利润变化拆解' : '成本费用结构'} ${a.base_year ? `${a.base_year}→` : ''}${a.year}`;
      case 'screen':
        return `${a.year} 年筛选：${(a.conditions || []).map((x: any) => `${m(x.metric)} ${({ gt: '>', ge: '≥', lt: '<', le: '≤' } as any)[x.op]} ${x.threshold}`).join(' 且 ')}`;
      case 'group_compare':
        return `${a.year} 年按 ${m(a.group_by?.metric)} 分组，比较 ${m(a.outcome?.metric)} 的后续变化`;
      case 'derive':
        return `衍生指标 ${a.name}（${a.year} 年）`;
      case 'diff_results':
        return `${a.target?.ref} 相对 ${a.base?.ref} 的差值`;
      default:
        return step.op;
    }
  };
}

function useElapsed(startedAt?: number | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!startedAt) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [startedAt]);
  return startedAt ? Math.max(0, Math.round((now - startedAt) / 1000)) : 0;
}

function stageHint(sec: number, engine: 'model' | 'rule', phase: 'plan' | 'run' | 'auto'): string {
  if (engine === 'rule') return phase === 'plan' ? '正在理解问题并生成计划…' : '正在计算并生成结论…';
  if (phase === 'plan') return sec < 40 ? '模型正在拆解问题、规划要做的分析…' : '规划耗时较长，模型仍在思考…';
  // 时间只是大致阶段提示：规划 → 执行与审视 → 撰写并核对结论
  const t = phase === 'auto' ? sec : sec + 30;
  if (t < 30) return '模型正在拆解问题、规划要做的分析…';
  if (t < 40) return '程序正在执行分析…';
  if (t < 110) return '模型正在审视结果，判断是否需要补充参照…';
  return '模型正在撰写结论，程序会逐条核对每个数字…';
}

/** 发起研究后、计划返回前的占位卡片。 */
export function ResearchPending({ startedAt, engine, auto }: { startedAt: number | null; engine: 'model' | 'rule'; auto: boolean }) {
  const sec = useElapsed(startedAt);
  return (
    <section className="card research" aria-live="polite">
      <Spinner label={stageHint(sec, engine, auto ? 'auto' : 'plan')} />
      <p className="muted small">
        已用 {sec} 秒。{engine === 'model' ? (auto ? '自动研究通常需要 1–4 分钟（规划、执行、审视、撰写结论）。' : '模型规划通常需要 10–40 秒。') : '规则通道一般几秒内完成。'}
      </p>
    </section>
  );
}

function useHuman() {
  const cat = useCatalog();
  const readable = useReadableSummary();
  return (t?: string | null) => cat.humanize(readable(t));
}

function ActorBadge({ actor }: { actor: string }) {
  const a = ACTOR[actor] || { text: actor, tone: 'gray' };
  return <Badge tone={a.tone}>{a.text}</Badge>;
}

function StepCard({ id, step, result }: { id: string; step: ResearchStep; result?: ResearchResult }) {
  const describe = useDescribe();
  const human = useHuman();
  return (
    <li className="rs-step">
      <div className="rs-step-head">
        <span className="rs-id">{id}</span>
        <b>{OP_LABEL[step.op] || step.op}</b>
        <ActorBadge actor={step.actor} />
        {step.sub_question && <span className="muted small">{step.sub_question}</span>}
      </div>
      <div className="rs-desc">{describe(step)}</div>
      {step.reason && <div className="rs-reason">理由：{human(step.reason)}</div>}
      {result && (
        <>
          <ul className="rs-summary">
            {result.summary.map((line, i) => (
              <li key={i}>{human(line.replace(/^R\d+\s*/, ''))}</li>
            ))}
          </ul>
          {result.signals.length > 0 && (
            <div className="rs-signals">
              {result.signals.map((s, i) => (
                <span key={i} className="rs-signal" title={s.message}>
                  {SIGNAL_ZH[s.code] || s.code}
                </span>
              ))}
            </div>
          )}
        </>
      )}
    </li>
  );
}

function ActionLog({ actions }: { actions: ResearchAction[] }) {
  const human = useHuman();
  return (
    <ol className="rs-log">
      {actions.map((a, i) => (
        <li key={i}>
          <ActorBadge actor={a.actor} />
          <b>{ACTION_ZH[a.action] || a.action}</b>
          {a.steps && a.steps.length > 0 && <span className="muted small">（{a.steps.join('、')}）</span>}
          <div className="rs-reason">{human(a.reason)}</div>
          {(a.notes || []).map((n, j) => (
            <div key={j} className="muted small">
              · {n}
            </div>
          ))}
        </li>
      ))}
    </ol>
  );
}

function Conclusion({ c, subq }: { c: ResearchConclusion; subq: ResearchRecord['sub_questions'] }) {
  const human = useHuman();
  const [expanded, setExpanded] = useState<Record<number, boolean>>({});
  const FOLD = 4;
  const facts = new Map(c.facts.map((f) => [f.id, f]));
  const interps = new Map(c.interpretations.map((i) => [i.id, i]));
  const groups =
    c.answers.length > 0
      ? c.answers.map((a) => ({
          title: subq.find((q) => q.id === a.sub_question)?.text,
          id: a.sub_question,
          plain: a.plain || c.plain?.[a.sub_question],
          facts: a.facts.map((id) => facts.get(id)!).filter(Boolean),
          interps: a.interpretations.map((id) => interps.get(id)!).filter(Boolean),
        }))
      : [{ title: undefined as string | undefined, id: '', plain: undefined as { text: string } | undefined, facts: c.facts, interps: c.interpretations }];
  const used = new Set(groups.flatMap((g) => [...g.facts.map((f) => f.id), ...g.interps.map((i) => i.id)]));
  const rest = { facts: c.facts.filter((f) => !used.has(f.id)), interps: c.interpretations.filter((i) => !used.has(i.id)) };
  if (rest.facts.length || rest.interps.length) groups.push({ title: '其他', id: '', plain: undefined, facts: rest.facts, interps: rest.interps });
  const refChips = (f: ResearchConclusion['facts'][number]) => {
    const byResult = new Map<string, string[]>();
    for (const r of f.refs) {
      const rid = r.split(':')[0];
      byResult.set(rid, [...(byResult.get(rid) || []), f.values?.[r] || r]);
    }
    return [...byResult.entries()].map(([rid, vals]) => (
      <span key={rid} className="rs-ref" title={`${rid} 中的引用值：${vals.join('，')}`}>
        {rid}
      </span>
    ));
  };
  return (
    <div className="rs-conclusion">
      <div className="rs-label">
        结论{' '}
        <span className="muted small">
          （{c.source === 'model' ? '模型撰写' : '程序生成'}；每个数字都已与引用结果逐项核对）
        </span>
      </div>
      {c.takeaway && (
        <div className="rs-takeaway">
          <span className="rs-takeaway-label">一句话总结</span>
          <p>{human(c.takeaway.text)}</p>
        </div>
      )}
      {groups.map((g, gi) => (
        <div key={gi} className="rs-answer">
          {g.title && (
            <div className="rs-answer-q">
              {g.id && <b>{g.id}</b>} {g.title}
            </div>
          )}
          {g.facts.length === 0 && g.interps.length === 0 && <p className="muted small">现有结果不足以回答这个子问题。</p>}
          <ul className="rs-facts">
            {(expanded[gi] ? g.facts : g.facts.slice(0, FOLD)).map((f) => (
              <li key={f.id}>
                {human(f.text)} <span className="rs-refs">{refChips(f)}</span>
              </li>
            ))}
          </ul>
          {g.facts.length > FOLD && (
            <button type="button" className="link-btn small" onClick={() => setExpanded((e) => ({ ...e, [gi]: !e[gi] }))}>
              {expanded[gi] ? '收起' : `展开其余 ${g.facts.length - FOLD} 条事实`}
            </button>
          )}
          {g.interps.length > 0 && (
            <ul className="rs-interps">
              {g.interps.map((i) => (
                <li key={i.id}>
                  <Badge tone="blue">解读</Badge> {human(i.text)} <span className="muted small">（依据 {i.based_on.join('、')}）</span>
                </li>
              ))}
            </ul>
          )}
          {g.plain && (
            <div className="rs-plain">
              <span className="rs-plain-label">大白话</span> {human(g.plain.text)}
            </div>
          )}
        </div>
      ))}
      {c.dropped.length > 0 && (
        <Disclosure summary={`${c.dropped.length} 条声明未通过核对，已从结论中删去`}>
          <ul className="plain-list muted small">
            {c.dropped.map((d, i) => (
              <li key={i}>
                {d.layer === 'fact' ? '事实' : d.layer === 'plain' ? '大白话' : '解读'}「{human(d.text || '')}」：{d.errors.join('；')}
              </li>
            ))}
          </ul>
        </Disclosure>
      )}
      {c.model_error && <p className="muted small">模型撰写失败（{c.model_error}），已改用程序生成的结论。</p>}
    </div>
  );
}

interface Props {
  record: ResearchRecord;
  busy: boolean;
  startedAt?: number | null;
  onConfirm: () => void;
  onDecline: () => void;
  onAnswer: (text: string) => void;
  onClose: () => void;
  onOpenModelSettings: () => void;
}

export function ResearchView({ record, busy, startedAt, onConfirm, onDecline, onAnswer, onClose, onOpenModelSettings }: Props) {
  const sec = useElapsed(busy ? startedAt : null);
  const human = useHuman();
  const describe = useDescribe();
  const st = STATUS[record.status] || { text: record.status, tone: 'gray' };
  const u = record.understanding || {};
  const resultById = new Map(record.results.map((r) => [r.result_id, r]));
  const pending = record.pending;
  const offset = record.steps.length;
  const ended = ['done', 'budget_exhausted'].includes(record.status);
  const openLimits = record.limitations.filter((l) => !l.addressed);
  const closedLimits = record.limitations.filter((l) => l.addressed);

  return (
    <section className="card research" aria-label="研究过程">
      <div className="rs-top">
        <div>
          <div className="eyebrow">深入研究 · {record.engine === 'model' ? '模型规划' : '规则规划'}</div>
          <h2 className="rs-question">{record.question}</h2>
        </div>
        <div className="rs-top-right">
          <Badge tone={st.tone}>{st.text}</Badge>
          <button type="button" className="btn btn-ghost btn-sm" onClick={onClose}>
            关闭
          </button>
        </div>
      </div>

      {u.source && <p className="muted small">{SOURCE_ZH[u.source] || u.source}</p>}
      {u.intent && <p className="rs-intent">{human(u.intent)}</p>}
      {(u.defaults_used || []).length > 0 && (
        <p className="muted small">默认设置：{(u.defaults_used || []).join('；')}</p>
      )}

      {['rejected', 'missing_data', 'failed'].includes(record.status) && (
        <Callout tone="error" title={st.text}>
          {human(u.reason || '无法完成这个研究')}
          {(u.errors || []).length > 0 && (
            <ul className="plain-list muted small">
              {(u.errors || []).slice(0, 5).map((e) => (
                <li key={e}>{e}</li>
              ))}
            </ul>
          )}
        </Callout>
      )}
      {record.status === 'needs_model' && (
        <Callout
          tone="warn"
          title="内置规则没能理解这个问题"
          action={
            <button type="button" className="btn btn-secondary btn-sm" onClick={onOpenModelSettings}>
              配置模型
            </button>
          }
        >
          {u.reason}
        </Callout>
      )}
      {record.status === 'needs_clarification' && (
        <Callout tone="warn" title="需要你补充">
          <p>{u.clarification?.question || record.actions[record.actions.length - 1]?.clarification?.question || u.reason}</p>
          <div className="chip-row">
            {(u.clarification?.options || record.actions[record.actions.length - 1]?.clarification?.options || []).map((o) => (
              <button key={o} type="button" className="chip" onClick={() => onAnswer(o)}>
                {o}
              </button>
            ))}
          </div>
        </Callout>
      )}

      {ended && record.conclusion && <Conclusion c={record.conclusion} subq={record.sub_questions} />}

      {record.sub_questions.length > 0 && !(ended && record.conclusion) && (
        <div className="rs-subq">
          <div className="rs-label">要回答的子问题</div>
          <ol>
            {record.sub_questions.map((q) => (
              <li key={q.id}>
                <b>{q.id}</b> {q.text}
                {q.why && <span className="muted small">（{q.why}）</span>}
              </li>
            ))}
          </ol>
        </div>
      )}

      {record.steps.length > 0 &&
        (() => {
          const list = (
            <ol className="rs-steps">
              {record.steps.map((s, i) => (
                <StepCard key={i} id={`R${i + 1}`} step={s} result={resultById.get(`R${i + 1}`)} />
              ))}
            </ol>
          );
          return ended && record.conclusion ? (
            <Disclosure summary={`已执行的分析（${record.steps.length} 步，数字均由程序计算，结论中的 R 编号对应这里）`}>{list}</Disclosure>
          ) : (
            <div>
              <div className="rs-label">已执行的分析（数字均由程序计算）</div>
              {list}
            </div>
          );
        })()}

      {pending && record.status === 'awaiting_confirmation' && (
        <div className="rs-pending">
          <div className="rs-label">
            {pending.kind === 'plan' ? '研究计划（确认后才计算）' : '模型建议追加的分析（确认后执行）'}
          </div>
          {pending.reason && <p className="rs-reason">{human(pending.reason)}</p>}
          <ol className="rs-steps pending">
            {pending.steps.map((s, i) => (
              <li key={i} className="rs-step">
                <div className="rs-step-head">
                  <span className="rs-id">R{offset + i + 1}</span>
                  <b>{OP_LABEL[s.op] || s.op}</b>
                  <ActorBadge actor={s.actor} />
                </div>
                <div className="rs-desc">{describe(s)}</div>
                {s.reason && <div className="rs-reason">理由：{human(s.reason)}</div>}
              </li>
            ))}
          </ol>
          <div className="rs-actions">
            <button type="button" className="btn btn-primary" onClick={onConfirm} disabled={busy}>
              {busy ? <Spinner label={`${stageHint(sec, record.engine, 'run')}（${sec} 秒）`} /> : pending.kind === 'plan' ? '确认计划，开始计算' : '执行这些分析'}
            </button>
            {pending.kind === 'review' && (
              <button type="button" className="btn btn-ghost" onClick={onDecline} disabled={busy}>
                不追加，直接结束
              </button>
            )}
          </div>
          <p className="muted small">
            预算：模型调用 {record.usage.model_calls}/{record.budget.model_calls} 次 · 分析步数上限 {record.budget.op_steps}
          </p>
        </div>
      )}

      {ended && (openLimits.length > 0 || record.unfinished.length > 0) && (
        <Callout tone="warn" title="局限与未完成项">
          <ul className="plain-list">
            {openLimits.map((l, i) => (
              <li key={i}>
                <span className="rs-id">{[l.result_id, ...(l.also || [])].join("、")}</span> {human(l.text)}
              </li>
            ))}
            {record.unfinished.map((t, i) => (
              <li key={`u${i}`}>未完成：{t}</li>
            ))}
          </ul>
        </Callout>
      )}
      {ended && closedLimits.length > 0 && (
        <p className="muted small">已自动处理：{closedLimits.map((l) => human(l.text)).join('；')}</p>
      )}

      {record.actions.length > 0 && (
        <Disclosure summary={`研究过程记录（${record.actions.length} 条，每个动作都附理由）`}>
          <ActionLog actions={record.actions} />
        </Disclosure>
      )}

      {ended && (
        <div className={clsx('rs-actions')}>
          <a className="btn btn-secondary btn-sm" href={`/api/v1/research/${record.run_id}/export.zip`}>
            下载复算包
          </a>
          <span className="muted small">包含研究记录、样本与清单，可离线重算每个结果并核对</span>
        </div>
      )}
    </section>
  );
}
