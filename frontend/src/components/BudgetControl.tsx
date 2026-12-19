import { useEffect, useRef, useState } from 'react';

/**
 * G5-1 B2：深入研究"最多调用模型 N 次"控件。
 * 紧凑芯片 → 展开为整数滑块 + 可编辑数字；滑轨随输入向上扩展；
 * 支持恢复默认与"设为以后默认"（只保存数字）。纯规则模式由调用方隐藏。
 */
export function BudgetControl({
  value,
  onChange,
  onSaveDefault,
  disabled = false,
}: {
  value: number;
  onChange: (n: number) => void;
  onSaveDefault: () => void;
  disabled?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(String(value));
  const [error, setError] = useState('');
  const box = useRef<HTMLDivElement | null>(null);

  useEffect(() => { setDraft(String(value)); }, [value]);
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const apply = (raw: string | number) => {
    const n = typeof raw === 'number' ? raw : Number(raw);
    if (!Number.isInteger(n) || n < 1) {
      setError('请输入不小于 1 的整数');
      return;
    }
    setError('');
    onChange(n);
  };
  const sliderMax = Math.max(20, value);

  return (
    <div className="budget-control" ref={box}>
      <button
        type="button"
        className="engine-chip"
        aria-expanded={open}
        aria-label="设置深入研究最多调用模型的次数"
        title="规划、审视和撰写共用的调用上限；证据充分会提前结束"
        disabled={disabled}
        onClick={() => setOpen((v) => !v)}
      >
        最多 {value} 次<span aria-hidden className="engine-caret">▾</span>
      </button>
      {open && (
        <div className="budget-pop" role="group" aria-label="模型调用次数设置">
          <div className="budget-row">
            <input
              type="range"
              min={1}
              max={sliderMax}
              value={Math.min(value, sliderMax)}
              aria-label="调用次数滑块"
              onChange={(e) => apply(Number(e.target.value))}
            />
            <input
              className="budget-num"
              inputMode="numeric"
              aria-label="调用次数"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onBlur={() => apply(draft)}
              onKeyDown={(e) => e.key === 'Enter' && apply(draft)}
            />
          </div>
          {error && <p className="error-text small" role="alert">{error}</p>}
          <p className="muted small">最多 {value} 次，含规划、审视和撰写；实际用几次取决于证据。</p>
          <div className="budget-row budget-actions">
            <button type="button" className="link-btn small" onClick={() => apply(5)}>恢复默认 5 次</button>
            <button type="button" className="link-btn small" onClick={onSaveDefault}>设为以后默认</button>
          </div>
        </div>
      )}
    </div>
  );
}
