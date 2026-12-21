import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../api';
import type { Workspace, Catalog, ModelConfigStatus, ResearchProjectItem } from '../types';

/** 地址栏记住研究和正在看的那次结果：换研究或换结果进历史，其余只更新当前地址。 */
export function useRecordUrl(paused: boolean, sample: string, study: string | null, result: string | null,
                             run: string | undefined, project: string | null, entry: string | null) {
  useEffect(() => {
    if (paused) return;
    const url = new URL(location.href);
    const moved = url.searchParams.has('sample')
      && ((url.searchParams.get('project_id') || '') !== (project || '') || (url.searchParams.get('entry_id') || '') !== (entry || ''));
    const keys = { sample, study_id: study, result_id: study ? result : null, run_id: run, project_id: project, entry_id: entry };
    for (const [key, value] of Object.entries(keys)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    if (url.href === location.href) return;
    window.history[moved ? 'pushState' : 'replaceState']({}, '', url);
  }, [sample, study, result, run, project, entry, paused]);
}

type Ready = (key: string, cat: Catalog, ws: Workspace, model: ModelConfigStatus | null, missing?: string) => void;
export function useSampleSwitch(onReady: Ready) {
  const [switching, setSwitching] = useState<string | null>(null);
  const switchId = useRef(0);
  const pending = useRef(false);
  const loadSample = useCallback(async (next: string, study?: string | null, strict = false) => {
    const id = ++switchId.current;
    pending.current = true;
    setSwitching(next);
    let missing: string | undefined;
    try {
      const [cat, ws, model] = await Promise.all([
        api.catalog(next),
        (study ? api.workspace(next, study) : api.reset(next)).catch((e) => {
          if (strict || !study || !(e instanceof ApiError) || ![403,404].includes(e.status)) throw e;
          missing = study;
          return api.reset(next);
        }),
        api.modelConfig().catch(() => null),
      ]);
      if (id !== switchId.current) return false;
      onReady(next, cat, ws, model, missing);
      return !missing;
    } catch (e) {
      if (id !== switchId.current) return false;
      throw e;
    } finally {
      if (id === switchId.current) { pending.current = false; setSwitching(null); }
    }
  }, [onReady]);
  /** 作废还没完成的切换：后点的研究优先，先前那次不再落到页面上。 */
  const cancelLoad = useCallback(() => {
    if (!pending.current) return;
    switchId.current++;
    pending.current = false;
    setSwitching(null);
  }, []);
  return { switching, switchId, cancelLoad, loadSample };
}


export function useProjectHistory(booting: boolean) {
  const [projects, setProjects] = useState<ResearchProjectItem[]>([]);
  const [total, setTotal] = useState(0);
  const [allTotal, setAllTotal] = useState(0);
  const [archivedTotal, setArchivedTotal] = useState(0);
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [query, setQuery] = useState('');
  const [archived, setArchived] = useState(false);
  const request = useRef(0);
  const loadProjects = useCallback(async () => {
    const id = ++request.current;
    try {
      const list = await api.researchProjects({ query, archived, limit: 100 });
      if (id === request.current) {
        setProjects(list.items);
        setTotal(list.total);
        setAllTotal(list.all_total);
        setArchivedTotal(list.archived_total);
        setFailed(false);
      }
    } catch {
      if (id === request.current) setFailed(true); // 已显示的列表保留，由目录提示重试
    } finally {
      if (id === request.current) setLoaded(true);
    }
  }, [query, archived]);
  useEffect(() => {
    if (booting) return;
    const timer = window.setTimeout(() => { void loadProjects(); }, query ? 200 : 0);
    return () => window.clearTimeout(timer);
  }, [booting, query, archived, loadProjects]);
  const loadMore = useCallback(async () => {
    const id = request.current;
    const list = await api.researchProjects({ query, archived, limit: 100, offset: projects.length });
    if (id !== request.current) return; // 期间搜索或筛选已变化
    setProjects(current => {
      const known = new Set(current.map(x => x.project_id));
      return [...current, ...list.items.filter(x => !known.has(x.project_id))];
    });
    setTotal(list.total);
  }, [query, archived, projects.length]);
  return { projects, total, allTotal, archivedTotal, failed, loaded, query, setQuery, archived, setArchived, loadProjects, loadMore };
}
