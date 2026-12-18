import { useCallback, useEffect, useRef, useState } from 'react';
import { api, ApiError } from '../api';
import type { QuestionLogItem, Workspace, Catalog, ModelConfigStatus } from '../types';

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
