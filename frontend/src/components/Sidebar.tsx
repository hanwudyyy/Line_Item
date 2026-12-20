import { Brand } from './Brand';
import { clsx } from '../lib/format';
import type { ResearchProjectItem, SampleInfo } from '../types';

interface Props {
  samples: SampleInfo[];
  projects: ResearchProjectItem[];
  total: number;
  projectsLoaded: boolean;
  activeProjectId?: string | null;
  query: string;
  onQuery: (value: string) => void;
  archived: boolean;
  onArchived: (value: boolean) => void;
  onOpenProject: (projectId: string) => void;
  onNewStudy: () => void;
  onMore: () => void;
  busy: boolean;
}

const STATUS: Record<string, string> = {
  awaiting_confirmation: '待确认', needs_clarification: '待补充', needs_model: '需要模型', submitted: '处理中',
};

export function Sidebar({ samples, projects, total, projectsLoaded, activeProjectId, query, onQuery, archived,
  onArchived, onOpenProject, onNewStudy, onMore, busy }: Props) {
  const sampleTitle = (key?: string | null) => samples.find(x => x.key === key)?.title.replace(/（.*$/, '').replace(/^(美股|A股)·/, '') || key || '';
  const unfinished = projects.filter(p => ['failed', 'cancelled', 'out_of_scope'].includes(p.status));
  const active = projects.filter(p => !unfinished.includes(p));
  const row = (p: ResearchProjectItem) => (
    <li key={p.project_id}>
      <button type="button" className={clsx('project-item', p.project_id === activeProjectId && 'active')}
        onClick={() => onOpenProject(p.project_id)} disabled={busy} title={p.title}>
        <span className="project-title">{p.title}</span>
        <span className="project-meta">
          {[sampleTitle(p.sample), p.subtitle, STATUS[p.status]].filter(Boolean).join(' · ') || '尚无有效成果'}
        </span>
      </button>
    </li>
  );
  return (
    <aside className="sidebar project-sidebar" aria-label="研究目录">
      <div className="side-brand">
        <div className="side-brand-text"><Brand variant="lockup" /><span className="brand-name">财报研究助手</span></div>
      </div>
      <button type="button" className="btn btn-primary new-project" onClick={onNewStudy} disabled={busy}>＋ 新研究</button>
      <label className="project-search">
        <span className="sr-only">搜索研究</span>
        <input value={query} onChange={e => onQuery(e.target.value)} placeholder="搜索研究、公司或原问题" />
      </label>
      <div className="side-head">
        <span className="side-label">{archived ? '已归档' : '研究'}</span>
        <span className="muted small">{total}</span>
      </div>
      {!projectsLoaded ? <div className="side-skeleton" aria-hidden><i /><i /><i /></div> : (
        <div className="project-list">
          {active.length === 0 && unfinished.length === 0 &&
            <p className="side-empty">{query ? '没有匹配的研究。' : archived ? '没有已归档的研究。' : '完成一次查询后，研究会出现在这里。'}</p>}
          <ul className="project-list">{active.map(row)}</ul>
          {unfinished.length > 0 && (
            <details className="unfinished-projects">
              <summary>未完成 <span className="muted small">{unfinished.length}</span></summary>
              <ul className="project-list">{unfinished.map(row)}</ul>
            </details>
          )}
          {projects.length < total && <button type="button" className="btn btn-ghost btn-sm" onClick={onMore}>加载更多</button>}
        </div>
      )}
      <button type="button" className="link-btn small archived-toggle" onClick={() => onArchived(!archived)}>
        {archived ? '← 返回研究' : '查看已归档'}
      </button>
    </aside>
  );
}
