import { forwardRef, useRef, useState, type KeyboardEvent } from 'react';
import { useCatalog, useReadableSummary } from '../lib/catalog';
import { shortTitle } from '../lib/plan';
import { clsx } from '../lib/format';
import type { Execution } from '../types';
import { Spinner } from './ui';

interface Props {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
  depth: 'quick' | 'research';
  onDepthChange: (d: 'quick' | 'research') => void;
  autoResearch: boolean;
  onAutoResearchChange: (v: boolean) => void;
  mode: 'rule' | 'model';
  onModeChange: (m: 'rule' | 'model') => void;
  modelConfigured: boolean;
  modelName?: string | null;
  onOpenModelSettings?: () => void;
  parsing: boolean;
  parent: Execution | null;
  parentStep: number;
  intent: 'followup' | 'new';
  onIntentChange: (v: 'followup' | 'new') => void;
  docked?: boolean;
}

const isNarrow = () => typeof window !== 'undefined' && window.matchMedia('(max-width: 640px)').matches;

export const Composer = forwardRef<HTMLTextAreaElement, Props>(function Composer(
  { value, onChange, onSubmit, depth, onDepthChange, autoResearch, onAutoResearchChange, mode, onModeChange, modelConfigured, modelName, onOpenModelSettings, parsing, parent, parentStep, intent, onIntentChange, docked },
  ref,
) {
  const readable = useReadableSummary();
  const cat = useCatalog();
  // 窄屏停靠时，空输入框失焦后收起成一行，把屏幕留给结果（样式只在窄屏生效）。
  const [compact, setCompact] = useState(true);
  const sectionRef = useRef<HTMLElement | null>(null);
  const onBlurWithin = () => {
    window.setTimeout(() => {
      const el = sectionRef.current;
      if (el && !el.contains(document.activeElement)) setCompact(true);
    }, 200);
  };
  const researchOn = depth === 'research' && (!parent || intent === 'new');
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
        {parent && (
          <div className="seg" role="radiogroup" aria-label="提问方式">
            <button
              type="button"
              role="radio"
              aria-checked={intent === 'followup'}
              className={clsx('seg-btn', intent === 'followup' && 'on')}
              onClick={() => onIntentChange('followup')}
            >
              追问第 {parentStep} 步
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
        {parent && (
          <span className="composer-hint">
            {intent === 'followup' ? (
              <>
                针对：<span title={readable(parent.summary_zh)}>{shortTitle(parent.plan, cat) || readable(parent.summary_zh)}</span>
              </>
            ) : (
              '新问题会开启新的研究，当前研究保存在左侧历史中'
            )}
          </span>
        )}
      </div>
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
            docked && compact && isNarrow()
              ? parent && intent === 'followup'
                ? `追问第 ${parentStep} 步…`
                : '提一个新问题…'
              : parent && intent === 'followup'
              ? '只说要改的地方，例如：换成2023年、把阈值改成10个百分点'
              : `例如：${cat.catalog?.examples?.find((e) => e.task === 'peer_compare')?.question || '2024年贵州茅台的毛利率在同业中处于什么分位'}？`
          }
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKey}
        />
        {(!parent || intent === 'new') && (
          <div className="composer-depth">
            <div className="seg" role="radiogroup" aria-label="回答方式">
              <button
                type="button"
                role="radio"
                aria-checked={depth === 'quick'}
                className={clsx('seg-btn', depth === 'quick' && 'on')}
                onClick={() => onDepthChange('quick')}
                title="解析成一个计算方案，确认后直接算出结果"
              >
                快速回答
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={depth === 'research'}
                className={clsx('seg-btn', depth === 'research' && 'on')}
                onClick={() => onDepthChange('research')}
                title="拆成子问题，自动补往年与同业参照，每一步都写明理由"
              >
                深入研究
              </button>
            </div>
            {depth === 'research' && (
              <label className="check small">
                <input type="checkbox" checked={autoResearch} onChange={(e) => onAutoResearchChange(e.target.checked)} />
                自动研究（授权预算内不再逐步确认）
              </label>
            )}
          </div>
        )}
        <div className="composer-bar">
          <div className="seg" role="radiogroup" aria-label="解析方式">
            <button
              type="button"
              role="radio"
              aria-checked={mode === 'rule'}
              className={clsx('seg-btn', mode === 'rule' && 'on')}
              onClick={() => onModeChange('rule')}
              title="内置规则解析，离线、秒级，适合常见问法"
            >
              规则解析
            </button>
            <button
              type="button"
              role="radio"
              aria-checked={mode === 'model'}
              className={clsx('seg-btn', mode === 'model' && 'on')}
              onClick={() => {
                if (!modelConfigured && onOpenModelSettings) {
                  onOpenModelSettings();
                  return;
                }
                onModeChange('model');
              }}
              title={modelConfigured ? `由 ${modelName} 理解问题（5–30 秒），程序仍会校验方案` : '点击配置模型'}
            >
              模型解析
            </button>
          </div>
          <span className="muted small hide-sm">
            {mode === 'model' ? '模型只负责理解问题，计算全部由程序完成' : 'Enter 提交 · Shift+Enter 换行'}
          </span>
          <button type="button" className="btn btn-primary" onClick={submit} disabled={!value.trim() || parsing}>
            {parsing ? (
              <Spinner label={researchOn ? (mode === 'model' ? '模型规划中…' : '规划中…') : mode === 'model' ? '模型理解中…' : '解析中…'} />
            ) : researchOn ? (
              '开始研究'
            ) : (
              '解析问题'
            )}
          </button>
        </div>
      </div>
    </section>
  );
});
