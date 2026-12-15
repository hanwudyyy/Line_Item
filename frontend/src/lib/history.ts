/* Studies opened in this browser. The server keeps the data; we only remember the IDs. */

export interface HistoryItem {
  study_id: string;
  sample: string;
  title: string;
  /** 用户第一次提问的原话（侧栏优先显示它，而不是方案摘要）。 */
  question?: string;
  /** First step's plan, used to build a short title when the same dataset is open. */
  plan?: Record<string, unknown> | null;
  steps: number;
  updated_at: number;
}

const KEY = 'fl_study_history_v1';
const MAX = 20;

export function loadHistory(): HistoryItem[] {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || '[]');
    return Array.isArray(raw) ? raw.filter((x) => x && typeof x.study_id === 'string') : [];
  } catch {
    return [];
  }
}

function save(items: HistoryItem[]): HistoryItem[] {
  const out = items.sort((a, b) => b.updated_at - a.updated_at).slice(0, MAX);
  try {
    localStorage.setItem(KEY, JSON.stringify(out));
  } catch {
    /* storage may be unavailable */
  }
  return out;
}

export function upsertHistory(item: Omit<HistoryItem, 'updated_at'>): HistoryItem[] {
  const all = loadHistory();
  const prev = all.find((x) => x.study_id === item.study_id);
  const rest = all.filter((x) => x.study_id !== item.study_id);
  return save([{ ...item, question: prev?.question || item.question, updated_at: Date.now() }, ...rest]);
}

export function removeHistory(studyId: string): HistoryItem[] {
  return save(loadHistory().filter((x) => x.study_id !== studyId));
}
