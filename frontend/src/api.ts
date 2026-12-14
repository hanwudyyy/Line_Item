import type {
  AgentRun,
  Catalog,
  ConfirmResponse,
  ExportResponse,
  MandatoryBatch,
  ModelConfigStatus,
  ModelTestResponse,
  ParseResponse,
  SampleInfo,
  Workspace,
} from './types';

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(status: number, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url, {
      credentials: 'include',
      ...init,
      headers: { 'Content-Type': 'application/json', ...(init?.headers || {}) },
    });
  } catch {
    throw new ApiError(0, 'network', '无法连接到服务，请确认后端已启动（make api）。');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (data && data.detail) || {};
    const msg =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? '请求参数不合法'
          : String(detail.message || `请求失败（${res.status}）`);
    throw new ApiError(res.status, String(detail.code || 'http_error'), msg);
  }
  return data as T;
}

const post = <T>(url: string, body: unknown) => request<T>(url, { method: 'POST', body: JSON.stringify(body) });

export const api = {
  samples: () => request<{ default_sample: string; samples: SampleInfo[] }>('/api/v1/samples'),

  catalog: (sample: string) => request<Catalog>(`/api/v1/catalog?sample=${encodeURIComponent(sample)}`),

  workspace: (sample: string, studyId?: string | null) => {
    const qs = new URLSearchParams({ sample });
    if (studyId) qs.set('study_id', studyId);
    return request<Workspace>(`/api/v1/workspace?${qs}`);
  },

  reset: (sample: string) => post<Workspace>('/api/v1/workspace/reset', { sample }),

  parse: (p: { sample: string; question: string; mode: string; study_id?: string | null }) =>
    post<ParseResponse>('/api/v1/parse', p),

  confirm: (p: {
    sample: string;
    study_id?: string | null;
    candidate_digest: string;
    operation_id: string;
    expected_revision: number;
  }) => post<ConfirmResponse>('/api/v1/confirm', p),

  mandatory: (p: { sample: string; study_id: string; target_result_id?: string | null }) =>
    post<{ run: MandatoryBatch; mandatory_checks: MandatoryBatch[]; export_sig: unknown[] }>('/api/v1/mandatory-checks', p),

  agentRun: (p: {
    sample: string;
    study_id: string;
    enable_model_exploration: boolean;
    max_extra_rounds: number;
    target_result_id?: string | null;
  }) => post<{ agent_run: AgentRun; mandatory_checks: MandatoryBatch[]; export_sig: unknown[] }>('/api/v1/agent/run', p),

  agentCancel: (studyId: string) => post<{ cancelled: boolean }>('/api/v1/agent/cancel', { study_id: studyId }),

  agentStatus: (studyId: string) =>
    request<{ running: boolean; step_message: string }>(`/api/v1/agent/status?study_id=${encodeURIComponent(studyId)}`),

  exportStudy: (p: { sample: string; study_id: string }) => post<ExportResponse>('/api/v1/export', p),

  modelConfig: () => request<ModelConfigStatus>('/api/v1/model-config'),

  testModelConfig: (p: { base_url: string; model: string; api_key: string }) =>
    post<ModelTestResponse>('/api/v1/model-config/test', p),

  saveModelConfig: (p: { source: 'env' | 'custom'; base_url: string; model: string; api_key: string }) =>
    request<ModelConfigStatus>('/api/v1/model-config', { method: 'PUT', body: JSON.stringify(p) }),
};
