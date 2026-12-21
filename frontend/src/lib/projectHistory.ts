import type { ResearchProjectItem } from '../types';

export interface ProjectPage { items: ResearchProjectItem[]; total: number; all_total: number; archived_total: number }
export interface ProjectQuery { query: string; archived: boolean; limit: number; offset: number; signal: AbortSignal }
export interface ProjectHistoryState {
  query: string;
  archived: boolean;
  projects: ResearchProjectItem[];
  total: number;
  allTotal: number;
  archivedTotal: number;
  /** 首屏已有过结果或明确失败 */
  loaded: boolean;
  /** 首屏没有读出来 */
  failed: boolean;
  /** 列表还是上一个查询的结果，新的首屏没回来 */
  stale: boolean;
  /** 首屏成功后才能继续翻页 */
  ready: boolean;
  hasMore: boolean;
  more: 'idle' | 'loading' | 'error';
}

const EMPTY: ProjectHistoryState = {
  query: '', archived: false, projects: [], total: 0, allTotal: 0, archivedTotal: 0,
  loaded: false, failed: false, stale: true, ready: false, hasMore: false, more: 'idle',
};

/**
 * 研究目录的读取：首屏、翻页、搜索与归档切换共用一个版本号。
 * 条件一变立即换版本，旧版本的响应（成功、失败、收尾）一律不落到页面上。
 */
export class ProjectHistory {
  private state = EMPTY;
  private listeners = new Set<() => void>();
  private version = 0;
  private offset = 0; // 服务端已返回的原始条数，去重不影响它
  private started = false;
  private paging = false; // 同步锁：连点只发一次
  private timer: ReturnType<typeof setTimeout> | undefined;
  private abort: AbortController | null = null;

  private fetchPage: (q: ProjectQuery) => Promise<ProjectPage>;
  private limit: number;
  private debounce: number;

  constructor(fetchPage: (q: ProjectQuery) => Promise<ProjectPage>, limit = 100, debounce = 200) {
    this.fetchPage = fetchPage;
    this.limit = limit;
    this.debounce = debounce;
  }

  getState = () => this.state;
  subscribe = (fn: () => void) => { this.listeners.add(fn); return () => { this.listeners.delete(fn); }; };
  private set(patch: Partial<ProjectHistoryState>) {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((fn) => fn());
  }

  /** 让所有在途请求和待发请求失效，返回新版本号。 */
  private invalidate() {
    if (this.timer !== undefined) clearTimeout(this.timer);
    this.timer = undefined;
    this.abort?.abort();
    this.abort = null;
    this.paging = false;
    return ++this.version;
  }

  start = () => { this.started = true; void this.reload(); };
  stop = () => { this.started = false; this.invalidate(); };

  setQuery = (query: string) => {
    if (query !== this.state.query) this.change({ query }, query ? this.debounce : 0);
  };
  setArchived = (archived: boolean) => {
    if (archived !== this.state.archived) this.change({ archived }, 0);
  };
  private change(patch: Partial<ProjectHistoryState>, wait: number) {
    this.invalidate();
    this.set({ ...patch, stale: true, ready: false, failed: false, more: 'idle' });
    if (this.started) this.timer = setTimeout(() => { void this.reload(); }, wait);
  }

  /** 从头读取。归档、新增、改名之后也走这里。 */
  reload = async () => {
    const id = this.invalidate();
    const abort = this.abort = new AbortController();
    const { query, archived } = this.state;
    this.set({ ready: false, more: 'idle' });
    try {
      const page = await this.fetchPage({ query, archived, limit: this.limit, offset: 0, signal: abort.signal });
      if (id !== this.version) return;
      this.offset = page.items.length;
      this.set({
        projects: page.items, total: page.total, allTotal: page.all_total, archivedTotal: page.archived_total,
        loaded: true, failed: false, stale: false, ready: true, hasMore: page.items.length > 0 && this.offset < page.total,
      });
    } catch {
      if (id === this.version) this.set({ loaded: true, failed: true });
    }
  };

  loadMore = async () => {
    if (this.paging || !this.state.ready || !this.state.hasMore) return;
    this.paging = true;
    const id = this.version;
    const { query, archived } = this.state;
    const signal = (this.abort ??= new AbortController()).signal;
    this.set({ more: 'loading' });
    try {
      const page = await this.fetchPage({ query, archived, limit: this.limit, offset: this.offset, signal });
      if (id !== this.version) return;
      this.offset += page.items.length;
      const known = new Set(this.state.projects.map((p) => p.project_id));
      this.set({
        projects: [...this.state.projects, ...page.items.filter((p) => !known.has(p.project_id))],
        total: page.total, more: 'idle', hasMore: page.items.length > 0 && this.offset < page.total,
      });
    } catch {
      if (id === this.version) this.set({ more: 'error' });
    } finally {
      if (id === this.version) this.paging = false;
    }
  };
}
