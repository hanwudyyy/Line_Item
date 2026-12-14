import { forwardRef, type KeyboardEvent } from 'react';
import { useReadableSummary } from '../lib/catalog';
import { clsx } from '../lib/format';
import type { Execution } from '../types';
import { Spinner } from './ui';

interface Props {
  value: string;
  onChange: (v: string) => void;
  onSubmit: () => void;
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

export const Composer = forwardRef<HTMLTextAreaElement, Props>(function Composer(
  { value, onChange, onSubmit, mode, onModeChange, modelConfigured, modelName, onOpenModelSettings, parsing, parent, parentStep, intent, onIntentChange, docked },
  ref,
) {
  const readable = useReadableSummary();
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
    <section className={clsx('composer', docked && 'docked')} aria-label="提问">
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
                针对：<span title={readable(parent.summary_zh)}>{readable(parent.summary_zh)}</span>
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
          value={value}
          placeholder={
            parent && intent === 'followup'
              ? '只说要改的地方，例如：换成2023年、把阈值改成10个百分点'
              : '例如：2024年贵州茅台的毛利率在同业中处于什么分位？'
          }
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKey}
        />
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
            {parsing ? <Spinner label={mode === 'model' ? '模型理解中…' : '解析中…'} /> : '解析问题'}
          </button>
        </div>
      </div>
    </section>
  );
});
