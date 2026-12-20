import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../api';
import type { QuestionLogItem, Workspace, Catalog, ModelConfigStatus, ResearchProjectItem } from '../types';

export function useRecordHistory(booting: boolean) {
  const [questions, setQuestions] = useState<QuestionLogItem[]>([]);
  const [questionsLoaded, setLoaded] = useState(false);
  const request = useRef(0);
  const loadQuestions = useCallback(async () => {
    const id = ++request.current;
    try {
      const list = await api.questions();
      if (id === request.current) setQuestions(list.questions);
    } catch {
      // 网络中断时保留已显示的列表。
    } finally {
      if (id === request.current) setLoaded(true);
    }
  }, []);
  useEffect(() => { if (!booting) void loadQuestions(); }, [booting, loadQuestions]);
  return {questions, questionsLoaded, loadQuestions};
}

export function useRecordUrl(booting: boolean, sample: string, study: string | null,
                             result: string | null, run?: string) {
  useEffect(() => {
    if (booting) return;
    const url = new URL(location.href);
    const keys = {sample, study_id: study, result_id: study ? result : null, run_id: run};
    for (const [key, value] of Object.entries(keys)) {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    }
    window.history.replaceState({}, '', url);
  }, [sample, study, result, run, booting]);
}

type Ready = (key: string, cat: Catalog, ws: Workspace, model: ModelConfigStatus | null, missing?: string) => void;
export function useSampleSwitch(onReady: Ready) {
  const [switching, setSwitching] = useState<string | null>(null);
  const switchId = useRef(0);
  const loadSample = useCallback(async (next: string, study?: string | null) => {
    const id = ++switchId.current;
    setSwitching(next);
    let missing: string | undefined;
    try {
      const [cat, ws, model] = await Promise.all([
        api.catalog(next),
        api.workspace(next, study).catch((e) => {
          if (!study || !(e instanceof ApiError) || ![403,404].includes(e.status)) throw e;
          missing = study;
          return api.workspace(next);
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
      if (id === switchId.current) setSwitching(null);
    }
  }, [onReady]);
  return { switching, switchId, loadSample };
}


export function useProjectHistory(booting: boolean) {
  const [projects, setProjects] = useState<ResearchProjectItem[]>([]);
  const [total, setTotal] = useState(0);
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
      }
    } finally {
      if (id === request.current) setLoaded(true);
    }
  }, [query, archived]);
  useEffect(() => {
    if (booting) return;
    const timer = window.setTimeout(() => { void loadProjects().catch(() => undefined); }, query ? 200 : 0);
    return () => window.clearTimeout(timer);
  }, [booting, query, archived, loadProjects]);
  const loadMore = useCallback(async () => {
    const list = await api.researchProjects({ query, archived, limit: 100, offset: projects.length });
    setProjects(current => {
      const known = new Set(current.map(x => x.project_id));
      return [...current, ...list.items.filter(x => !known.has(x.project_id))];
    });
    setTotal(list.total);
  }, [query, archived, projects.length]);
  return { projects, total, loaded, query, setQuery, archived, setArchived, loadProjects, loadMore };
}
