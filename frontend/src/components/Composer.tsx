import { forwardRef, useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { useCatalog, useReadableSummary } from '../lib/catalog';
import { shortTitle } from '../lib/plan';
import type { Execution, SampleInfo } from '../types';
import { clsx } from '../lib/format';

import { Spinner } from './ui';
import { BudgetControl } from './BudgetControl';

interface Props {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  depth: 'quick' | 'research';
  onDepthChange: (d: 'quick' | 'research') => void;
  mode: 'rule' | 'model';
  onModeChange: (m: 'rule' | 'model') => void;
  modelConfigured: boolean;
  modelName?: string | null;
  onOpenModelSettings?: () => void;
  parsing: boolean;
  /** 可追问的对象：当前打开的深入研究，或快速回答的最新一步。没有时为 null。 */
  follow: FollowTarget | null;
  intent: 'followup' | 'new';
  onIntentChange: (v: 'followup' | 'new') => void;
  docked?: boolean;
  /** 提交前的提示（例如问题里的公司在别的数据集），带一个一键操作。 */
  hint?: { text: string; action: string; onAction: () => void } | null;
  /** G5-1 B2：深入研究的模型调用预算（仅模型模式下显示） */
  modelBudget?: number;
  onModelBudgetChange?: (n: number) => void;
  scopeValue?: string;
  scopeOptions?: SampleInfo[];
  onScopeChange?: (sample: string) => void;
}

const isNarrow = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 640px)').matches;

export interface FollowTarget {
  kind: 'quick' | 'research';
  /** 简短标题，显示在“针对：”后面 */
  label: string;
  full?: string;
  /** 快速回答的步数、方案（由组件内按数据集生成简短标题） */
  step?: number;
  /** 正在回看的步骤；与 step 不同时提示追问仍接在最新一步之后 */
  viewing?: number;
  plan?: Execution['plan'];
  summary?: string;
}

export const Composer = forwardRef<HTMLTextAreaElement, Props>(function Composer(
  { value, onChange, onSubmit, depth, onDepthChange, mode, onModeChange, modelConfigured, modelName, onOpenModelSettings, parsing, follow, intent, onIntentChange, docked, hint, modelBudget, onModelBudgetChange, scopeValue, scopeOptions, onScopeChange },
  ref,
) {
  const cat = useCatalog();
  const readable = useReadableSummary();
  // 窄屏停靠时，空输入框失焦后收起成一行，把屏幕留给结果（样式只在窄屏生效）。
  const [compact, setCompact] = useState(true);
  const sectionRef = useRef<HTMLElement | null>(null);
  const onBlurWithin = () => {
    window.setTimeout(() => {
      const el = sectionRef.current;
      if (el && !el.contains(document.activeElement)) setCompact(true);
    }, 200);
  };
  const researchOn = depth === 'research' && (!follow || intent === 'new');
  const submit = () => {
    if (value.trim() && !parsing) onSubmit();
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };
  return (
    <section
      ref={sectionRef}
      className={clsx('composer', docked && 'docked', docked && compact && !value.trim() && !parsing && 'compact')}
      aria-label="提问"
      onFocus={() => setCompact(false)}
      onBlur={onBlurWithin}
    >
      <div className="composer-top">
        {scopeValue && scopeOptions && onScopeChange && (
          <select className="scope-select" aria-label="当前数据范围" value={scopeValue}
            onChange={e => onScopeChange(e.target.value)} disabled={parsing}>
            {scopeOptions.filter(x => !x.hidden && !x.retired).map(x =>
              <option key={x.key} value={x.key}>{x.title.replace(/（.*$/, '')}</option>)}
          </select>
        )}
        {follow && (
          <div className="seg" role="radiogroup" aria-label="提问方式">
            <button
              type="button"
              role="radio"
              aria-checked={intent === 'followup'}
              className={clsx('seg-btn', intent === 'followup' && 'on')}
              onClick={() => onIntentChange('followup')}
            >
              {follow?.kind === 'research' ? '追问这项研究' : `追问第 ${follow?.step} 步`}
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={intent === 'new'}
              className={clsx('seg-btn', intent === 'new' && 'on')}
              onClick={() => onIntentChange('new')}
            >
              新问题
            </button>
          </div>
        )}
        {follow && (
          <span className="composer-hint">
            {intent === 'followup' ? (
              <>
                针对：<span title={follow.full || readable(follow.summary) || follow.label}>
                  {follow.label || (follow.plan && shortTitle(follow.plan, cat)) || readable(follow.summary)}
                </span>
                {follow.kind === 'quick' && follow.viewing && follow.viewing !== follow.step && (
                  <span className="composer-viewing">（你在看第 {follow.viewing} 步，追问会接在最新的第 {follow.step} 步之后）</span>
                )}
              </>
            ) : (
              '新问题会重新开始，当前内容保存在左侧研究目录里'
            )}
          </span>
        )}
      </div>
      {hint && (
        <div className="composer-note" role="status">
          <span>{hint.text}</span>
          <button type="button" className="link-btn small" onClick={hint.onAction}>
            {hint.action} →
          </button>
        </div>
      )}
      <div className="composer-box">
        <label htmlFor="question" className="sr-only">
          研究问题
        </label>
        <textarea
          id="question"
          ref={ref}
          rows={2}
          onClick={() => setCompact(false)}
          value={value}
          placeholder={
            cat.catalog?.coverage.quarter_years?.length && (!follow || intent === 'new')
              ? cat.catalog.coverage.quarter_example || '例如，最近四个季度营收是多少？'
              : docked && compact
              ? follow && intent === 'followup'
                ? isNarrow()
                  ? follow?.kind === 'research' ? '追问这项研究…' : `追问第 ${follow?.step} 步…`
                  : follow?.kind === 'research'
                  ? '接着问这项研究，如：只看毛利率、换成 2024 年…'
                  : `接着改第 ${follow?.step} 步，如：换成 2023 年…`
                : '提一个新问题…'
              : isNarrow()
              ? // 手机上输入框只有两行宽度，用短提示，避免第三行被截断
                follow && intent === 'followup'
                ? follow?.kind === 'research'
                  ? '继续问，如：只看毛利率、换成 2024 年'
                  : '只说要改的地方，如：换成2023年'
                : depth === 'research'
                ? '问“为什么”，如：利润增长了，钱收回来了吗？'
                : `例如：${cat.catalog?.examples?.find((e) => e.task === 'peer_compare')?.question || '2024年贵州茅台的毛利率在同业中处于什么分位'}？`
              : follow && intent === 'followup'
              ? follow?.kind === 'research'
                ? '在这项研究基础上继续问，保留原数据和已算结果。例如：只看毛利率、换成 2024 年、再和辉瑞比一比'
                : '只说要改的地方，例如：换成2023年、把阈值改成10个百分点'
              : depth === 'research'
              ? '深入研究适合问“为什么”“靠什么”“能不能持续”，例如：某公司利润增长，钱收回来了吗？'
              : `快速回答：查指标、排名、分组比较。例如：${cat.catalog?.examples?.find((e) => e.task === 'peer_compare')?.question || '2024年贵州茅台的毛利率在同业中处于什么分位'}？`
          }
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKey}
        />
        <div className="composer-bar">
          {(!follow || intent === 'new') && (
            <button
              type="button"
              role="switch"
              aria-checked={depth === 'research'}
              aria-label="回答方式：快速回答或深入研究"
              className={clsx('depth-switch', depth === 'research' && 'on')}
              onClick={() => onDepthChange(depth === 'quick' ? 'research' : 'quick')}
              title={depth === 'quick' ? '快速回答：给出计算方案，确认后算出结果' : '深入研究：拆成子问题、补往年和同行对照，给出带证据的结论（较慢）'}
            >
              <span className="depth-thumb" aria-hidden />
              <span className={clsx('depth-opt', depth === 'quick' && 'cur')}>快速</span>
              <span className={clsx('depth-opt', depth === 'research' && 'cur')}>深入</span>
            </button>
          )}
          {depth === 'research' && mode === 'model' && modelBudget != null && onModelBudgetChange && (
            <BudgetControl
              value={modelBudget}
              onChange={onModelBudgetChange}
              disabled={parsing}
            />
          )}
          <EngineMenu
            mode={mode}
            onModeChange={onModeChange}
            modelConfigured={modelConfigured}
            modelName={modelName}
            onOpenModelSettings={onOpenModelSettings}
          />
          <span className="composer-hint-inline hide-sm">Enter 提交 · Shift+Enter 换行</span>
          <button
            type="button"
            className="btn btn-primary composer-send"
            onClick={submit}
            disabled={!value.trim() || parsing}
            aria-label={researchOn ? '开始研究' : follow && intent === 'followup' ? '提交追问' : '生成计算方案'}
          >
            {parsing ? (
              <Spinner label={researchOn ? '规划中…' : '理解中…'} />
            ) : researchOn ? (
              '开始研究'
            ) : follow && intent === 'followup' ? (
              '提交追问'
            ) : (
              '提交'
            )}
          </button>
        </div>
      </div>
    </section>
  );
});

/** “理解问题用”下拉：平时只显示当前用的是什么，点开再选。 */
function EngineMenu({
  mode,
  onModeChange,
  modelConfigured,
  modelName,
  onOpenModelSettings,
}: {
  mode: 'rule' | 'model';
  onModeChange: (m: 'rule' | 'model') => void;
  modelConfigured: boolean;
  modelName?: string | null;
  onOpenModelSettings?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: globalThis.KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);
  const useModel = mode === 'model' && modelConfigured;
  const pick = (m: 'rule' | 'model') => {
    setOpen(false);
    if (m === 'model' && !modelConfigured) {
      onOpenModelSettings?.();
      return;
    }
    onModeChange(m);
  };
  return (
    <div className="engine-menu" ref={box}>
      <button
        type="button"
        className={clsx('engine-chip', useModel && 'model')}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        title="选择由谁来理解你的问题（数字始终由程序计算）"
      >
        {useModel ? (modelName ? `AI · ${modelName}` : 'AI 模型') : '内置规则'}
        <span aria-hidden className="engine-caret">▾</span>
      </button>
      {open && (
        <ul className="engine-pop" role="menu">
          <li>
            <button type="button" role="menuitemradio" aria-checked={useModel} onClick={() => pick('model')}>
              <b>AI 模型{useModel ? ' ✓' : ''}</b>
              <span>
                {modelConfigured
                  ? `由 ${modelName || '已配置的模型'} 理解问题，能处理自由问法，约 5–30 秒；问题和数据集概况会发给模型服务`
                  : '还没配置模型，点击去配置'}
              </span>
            </button>
          </li>
          <li>
            <button type="button" role="menuitemradio" aria-checked={!useModel} onClick={() => pick('rule')}>
              <b>内置规则{!useModel ? ' ✓' : ''}</b>
              <span>离线、秒级，能理解常见问法，不发送任何数据</span>
            </button>
          </li>
          {onOpenModelSettings && (
            <li className="engine-pop-foot">
              <button
                type="button"
                role="menuitem"
                onClick={() => {
                  setOpen(false);
                  onOpenModelSettings();
                }}
              >
                {modelConfigured ? '模型设置…' : '配置模型…'}
              </button>
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
