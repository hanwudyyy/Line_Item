/* Types mirror the FastAPI adapter (finance_lab/api.py) over StudyService v1. */

export type Dict = Record<string, any>;

export interface SampleInfo {
  key: string;
  title: string;
  description: string;
}

export interface MetricInfo {
  metric_id: string;
  zh_name: string;
  unit: string;
  category: string;
  formula: string;
  kind: string;
  available: boolean;
  missing_fields: string[];
}

export interface TaskInfo {
  task: TaskId;
  title: string;
  tagline: string;
  description: string;
  available: boolean;
}

export interface CompanyInfo {
  code: string;
  name: string;
  sub_industry: string | null;
  years: number[];
}

export interface Catalog {
  sample: string;
  title: string;
  description: string;
  coverage: {
    years: number[];
    adjacent_years: number[];
    company_count: number;
    industries: string[];
    unit: string | null;
    scope: string | null;
    industry_standard: string | null;
    source_summary: string | null;
    field_count: number;
  };
  companies: CompanyInfo[];
  metrics: MetricInfo[];
  fields: Record<string, string>;
  tasks: TaskInfo[];
  examples: Array<{ task: TaskId; question: string }>;
  boundaries: string[];
  model: { configured: boolean; model: string | null; source?: 'env' | 'custom' };
}

export interface ModelPreset {
  id: string;
  label: string;
  base_url: string;
  docs_url?: string;
}

export interface ModelConfigStatus {
  source: 'env' | 'custom';
  configured: boolean;
  model: string | null;
  base_url: string | null;
  env_configured: boolean;
  env_model: string | null;
  custom_configured: boolean;
  custom_model: string | null;
  custom_base_url: string | null;
  presets: ModelPreset[];
}

export interface ModelTestResponse {
  ok: boolean;
  code: string;
  message: string;
  latency_ms: number | null;
  final_url: string;
  model: string | null;
}

export type TaskId = 'compare' | 'peer_compare' | 'screen' | 'dupont' | 'company_lookup';

export type CandidateStatus =
  | 'executable'
  | 'executable_with_defaults'
  | 'clarify'
  | 'missing_data'
  | 'rejected'
  | 'invalid_plan'
  | 'backend_error'
  | string;

export interface ClarificationInfo {
  kind?: string;
  question: string;
  options?: string[];
  original_question?: string;
}

export interface DiffItem {
  field: string;
  old: unknown;
  new: unknown;
}

export interface Candidate {
  status: CandidateStatus;
  mode: string;
  summary_zh: string;
  explanation?: {
    formulas?: Record<string, string>;
    defaults_used?: string[];
    editable_fields?: string[];
    field_sources?: Record<string, string>;
  };
  plan?: Dict | null;
  diff?: DiffItem[];
  clarification?: ClarificationInfo | null;
  missing?: { reason: string; missing_fields?: string[]; missing_years?: number[]; available_years?: number[] } | null;
  rejection?: { code?: string; reason: string } | null;
  error?: string;
  requires_confirmation: boolean;
  validation?: { ok: boolean; status: string; error?: string };
  model_version?: string | null;
}

export interface ParseResponse {
  study_id: string | null;
  revision: number;
  expected_revision: number;
  candidate_digest: string | null;
  operation_id: string | null;
  candidate: Candidate;
  pending_clarification: ClarificationInfo | null;
  parent_result_id?: string | null;
}

export interface StatTest {
  method: 'fisher_exact' | 'permutation_mean_diff' | string;
  suppressed?: boolean;
  p_suppressed_reason?: string | null;
  p_value?: number | null;
  p_value_fraction?: string | null;
  disclaimer?: string;
  n_permutations?: number;
  permutation_seed?: number;
}

export interface Execution {
  plan: Dict;
  mode: string;
  origin: 'user' | 'check';
  summary_zh: string;
  parent_plan_id: string | null;
  diff: DiffItem[];
  snapshot_id: string;
  result: Dict;
  moved_companies?: Array<{ code: string; name: string; from_observed?: boolean; to_observed?: boolean }>;
  universe_changes?: { added: string[]; removed: string[] };
  group_diff_pp?: number | null;
  display_stat_test?: StatTest;
  step_comparison?: StepComparison | null;
  e1: { study_id: string; plan_id: string; call_id?: string; result_id: string; member_count?: number };
}

export interface MandatoryCheck {
  check_id: string;
  task_id: string;
  check_type?: string;
  status: 'completed' | 'skipped' | 'failed' | string;
  ref_result_id: string;
  result_id?: string | null;
  reason?: string;
  reason_code?: string;
  summary_zh?: string;
  details?: Dict;
}

export interface MandatoryBatch {
  run_id: string;
  batch_no: number;
  checks_version?: string;
  primary_result_id: string;
  completed_count: number;
  skipped_count: number;
  failed_count: number;
  checks: MandatoryCheck[];
}

export interface AgentRun {
  run_id?: string;
  primary_result_id?: string;
  run_mode: string;
  degraded_mode?: boolean;
  stop_reason: string;
  stop_explanation: string;
  steps?: Dict[];
  supporting_evidence?: Dict[];
  contrary_evidence?: Dict[];
  alternative_perspective_evidence?: Dict[];
  inconclusive_evidence?: Dict[];
  mandatory_checks?: MandatoryBatch;
  budget?: { used_calls: number; max_calls: number; remaining_calls?: number };
  run_metrics?: {
    model_requests?: number;
    valid_proposals?: number;
    rejected_requests?: number;
    skipped_requests?: number;
    executed_checks?: number;
    completed_comparisons?: number;
  };
  open_questions?: Array<string | Dict>;
  created_at?: string;
}

export interface Workspace {
  study_id: string | null;
  snapshot_id: string;
  sample: string;
  revision: number;
  last_result_id: string | null;
  executions: Execution[];
  parent_execution?: Execution | null;
  pending_clarification?: ClarificationInfo | null;
  mandatory_checks: MandatoryBatch[];
  latest_agent_run: AgentRun | null;
  export_sig: unknown[];
}

export interface ConfirmResponse {
  status: string;
  study_id: string;
  revision: number;
  execution: Execution;
  executions: Execution[];
  export_sig: unknown[];
}

export interface ExportResponse {
  study_id: string;
  snapshot_id: string;
  export_sig: unknown[];
  report_md: string;
  shareable: boolean;
  provenance_company_count: number;
  mandatory_checks_version?: string | null;
  download_zip_url: string;
  download_md_url: string;
}

export interface ComparisonItem {
  label: string;
  unit: string;
  kind: 'number' | 'rank' | 'count' | string;
  base: number | null;
  base_fraction: string | null;
  target: number | null;
  target_fraction: string | null;
  delta: number | null;
  delta_fraction: string | null;
  base_total?: number;
  target_total?: number;
}

export interface StepComparison {
  version: string;
  task: TaskId;
  changed_fields: string[];
  base_label: string;
  target_label: string;
  base_result_id: string;
  target_result_id: string;
  snapshot_id: string;
  summary_zh: string;
  items: ComparisonItem[];
  method: string;
}
