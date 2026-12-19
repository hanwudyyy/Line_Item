import { useCallback, useEffect, useState } from 'react';
import { api } from '../api';
import type { QuestionLogItem, QuestionStatus } from '../types';
import { Badge, Spinner } from './ui';
import { useFriendlyText } from '../lib/catalog';

export const Q_STATUS: Record<QuestionStatus, { text: string; tone: string; hint: string }> = {
  submitted: { text: '处理中', tone: 'blue', hint: '已提交，正在理解或计算' },
  awaiting_confirmation: { text: '待确认', tone: 'amber', hint: '方案已生成，确认后才会计算' },
  needs_clarification: { text: '待补充', tone: 'amber', hint: '有一处说法需要你选择或补充' },
  needs_model: { text: '需要模型', tone: 'amber', hint: '内置规则没能理解，可配置模型后再问' },
  out_of_scope: { text: '超出范围', tone: 'red', hint: '当前数据集里没有所需的公司、年份或字段' },
  done: { text: '已完成', tone: 'green', hint: '已得到结果' },
  failed: { text: '失败', tone: 'red', hint: '处理时出错' },
  cancelled: { text: '已停止', tone: 'gray', hint: '你停止了这次研究' },
};

const MODE: Record<string, string> = { quick: '快速回答', research: '深入研究', followup: '追问' };
const FILTERS: Array<{ id: string; label: string; match?: QuestionStatus[] }> = [
  { id: 'all', label: '全部' },
  { id: 'done', label: '已完成', match: ['done'] },
  { id: 'todo', label: '待处理', match: ['awaiting_confirmation', 'needs_clarification', 'needs_model', 'submitted'] },
  { id: 'bad', label: '未成功', match: ['out_of_scope', 'failed', 'cancelled'] },
];

function when(iso: string) {
  const d = new Date(iso);
  const today = new Date();
  const same = d.toDateString() === today.toDateString();
  return same
    ? d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
    : d.toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

/** 「提问记录」抽屉：本浏览器会话里提过的所有问题（快速回答 + 深入研究），提交即记录，结束后更新状态。 */
export function QuestionLog({
  open,
  onClose,
  onOpen,
  onReask,
}: {
  open: boolean;
  onClose: () => void;
  /** 打开这条提问对应的结果（研究或快速回答）。 */
  onOpen: (q: QuestionLogItem) => void;
  /** 把问题填回输入框（必要时切换到原数据集）。 */
  onReask: (q: QuestionLogItem) => void;
}) {
  const friendly = useFriendlyText();
  const [items, setItems] = useState<QuestionLogItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState('all');

  const load = useCallback(async () => {
    setError(null);
    try {
      setItems((await api.questions()).questions);
    } catch (e) {
      setError(e instanceof Error ? e.message : '读取提问记录失败');
    }
  }, []);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    if (open) window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;
  const f = FILTERS.find((x) => x.id === filter);
  const shown = (items || []).filter((q) => !f?.match || f.match.includes(q.status));
  const count = (id: string) => {
    const m = FILTERS.find((x) => x.id === id)?.match;
    return (items || []).filter((q) => !m || m.includes(q.status)).length;
  };
  const remove = async (id: string) => {
    try {
      await api.deleteQuestion(id);
      setItems((prev) => (prev || []).filter((x) => x.question_id !== id));
    } catch (e) {
      setError(e instanceof Error ? e.message : '删除失败');
    }
  };

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer qlog" role="dialog" aria-modal="true" aria-label="提问记录" onClick={(e) => e.stopPropagation()}>
        <header className="drawer-head">
          <h2>提问记录</h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="关闭">
            ×
          </button>
        </header>
        <div className="qlog-bar">
          <div className="seg" role="radiogroup" aria-label="筛选">
            {FILTERS.map((x) => (
              <button
                key={x.id}
                type="button"
                role="radio"
                aria-checked={filter === x.id}
                className={`seg-btn${filter === x.id ? ' on' : ''}`}
                onClick={() => setFilter(x.id)}
              >
                {x.label}
                {items && <span className="seg-count">{count(x.id)}</span>}
              </button>
            ))}
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => void load()}>
            刷新
          </button>
        </div>
        <div className="drawer-body">
          <p className="muted small">每次提交问题都会记在这里，处理结束后自动更新状态。记录只保存在本浏览器的会话中。</p>
          {error && <p className="error-text">{error}</p>}
          {!items && !error && <Spinner label="正在读取…" />}
          {items && shown.length === 0 && <p className="muted">{items.length === 0 ? '还没有提过问题。' : '没有符合筛选条件的记录。'}</p>}
          <ul className="qlog-list">
            {shown.map((q) => {
              const st = Q_STATUS[q.status] || { text: q.status, tone: 'gray', hint: '' };
              const canOpen = Boolean(q.run_id || q.study_id);
              return (
                <li key={q.question_id} className="qlog-item">
                  <div className="qlog-meta">
                    <Badge tone={st.tone}>{st.text}</Badge>
                    <span>{MODE[q.mode] || q.mode}</span>
                    <span aria-hidden>·</span>
                    <span title={q.sample_title || ''}>{(q.sample_title || q.sample || '').replace(/（.*$/, '')}</span>
                    <span className="qlog-time">{when(q.created_at)}</span>
                  </div>
                  <p className="qlog-q">{q.question}</p>
                  {q.input_state && !['current', 'snapshot_kept'].includes(q.input_state) && (() => {
                    const marks: Record<string, string> = {
                      sample_changed: '原样本已更新 · 结果为当时样本',
                      metadata_changed: '口径元数据已变 · 结果为当时口径',
                      quarter_changed: '季度数据已变 · 结果为当时版本',
                      entities_changed: '主体映射已变 · 结果为当时版本',
                      sample_deleted: '原样本已删除 · 仅可查看历史结果',
                      unreadable: '原样本暂时读不到 · 历史结果仍可查看',
                      unknown: '原版本材料不全 · 历史结果仍可查看',
                    };
                    const text = marks[q.input_state];
                    return text ? (
                      <p className="qlog-detail muted small" title="历史结果仍可查看；按原输入离线复算需要当时版本的样本与快照。">{text}</p>
                    ) : null;
                  })()}
                  {q.detail && !['done', 'awaiting_confirmation'].includes(q.status) && <p className="qlog-detail">{friendly(q.detail)}</p>}
                  <div className="qlog-actions">
                    {canOpen && (
                      <button type="button" className="btn btn-secondary btn-sm" onClick={() => onOpen(q)}>
                        {q.status === 'done' ? '查看结果' : '打开'}
                      </button>
                    )}
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => onReask(q)}>
                      {q.status === 'done' ? '再问一次' : '修改后重问'}
                    </button>
                    <button type="button" className="link-btn small qlog-del" onClick={() => void remove(q.question_id)}>
                      删除记录
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </div>
      </aside>
    </div>
  );
}
