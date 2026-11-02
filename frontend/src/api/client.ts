export type StepStatus = "pending" | "running" | "waiting" | "done" | "failed" | "skipped";
export type JobStatus = "running" | "waiting" | "done" | "failed" | "cancelled";

export interface Step {
  key: string;
  label: string;
  milestone: string;
  built: boolean;
  order: number;
  status: StepStatus;
  summary: string | null;
  error: string | null;
  started_at: string | null;
  ended_at: string | null;
}

export interface Job {
  id: string;
  name: string;
  feature_key: string;
  app: string;
  environment: string;
  dry_run: boolean;
  status: JobStatus;
  current_step: string | null;
  current_step_label: string | null;
  created_at: string;
  updated_at: string;
  running: boolean;
  steps?: Step[];
  inputs?: { id: number; kind: string; filename: string | null; url: string | null }[];
  counts?: { requirements: number; open_gaps: number; screens: number };
  ai_usage?: { calls: number; input_tokens: number; output_tokens: number };
  plan?: { version: number; source: string; approved: boolean; cases: number } | null;
}

export interface JobEvent {
  id: number;
  job_id: string;
  type: string;
  step: string | null;
  status: string | null;
  level: "info" | "warn" | "error";
  message: string;
  data: Record<string, unknown> | null;
  at: string;
}

export interface Requirement {
  id: number;
  req_id: string;
  title: string;
  text: string;
  acceptance_criteria: string[];
  source_ref: string;
  screens: string[];
}

export interface Gap {
  id: number;
  job_id: string;
  question: string;
  why: string;
  severity: "high" | "medium" | "low";
  source_ref: string;
  answer: string | null;
  status: "open" | "answered" | "ignored";
}

export interface Screen {
  id: number;
  name: string;
  page: string | null;
  figma_node_id: string | null;
  has_image: boolean;
  texts: string[];
}

export interface Meta {
  apps: { key: string; label: string; environments: string[] }[];
  steps: { key: string; label: string; milestone: string; built: boolean }[];
  checks: { anthropic_key: boolean; figma_token: boolean; notion_token?: boolean; app_repo: boolean; app_repo_path: string; fake_ai?: boolean };
  models: Record<string, string>;
}

export type CaseType = "auto_e2e" | "auto_lower" | "auto_stubbed" | "manual_assisted" | "manual_exploratory";

export interface TestCase {
  id: number;
  version_id: number;
  tc_id: string;
  title: string;
  requirement_ids: string[];
  priority: string;
  type: CaseType | "";
  reason: string;
  platforms: string[];
  preconditions: string;
  steps: string[];
  expected: string;
  test_data: string;
  fixtures: string;
  automation_path: string;
  notes: string;
  source_tc_id: string | null;
}

export type CaseFields = Omit<TestCase, "id" | "version_id" | "source_tc_id">;

export interface PlanVersion {
  id: number;
  version_no: number;
  label: string;
  source: "uploaded" | "ai" | "edited";
  note: string;
  created_at: string;
  approved_at: string | null;
  locked: boolean;
  n_cases: number | null;
  is_latest: boolean;
}

export interface Coverage {
  requirements: number;
  covered: number;
  uncovered: string[];
  by_requirement: Record<string, string[]>;
}

export interface Plan {
  version: PlanVersion | null;
  cases: TestCase[];
  coverage: Coverage;
}

export interface DiffRow {
  group: "added" | "removed" | "changed" | "unchanged";
  tc_id: string;
  old: TestCase | null;
  new: TestCase | null;
  changed_fields: string[];
}

export interface PlanDiff {
  from: PlanVersion;
  to: PlanVersion;
  summary: Record<DiffRow["group"], number>;
  rows: DiffRow[];
  coverage: {
    gained: string[];
    lost: string[];
    from_uncovered: string[];
    to_uncovered: string[];
    by_requirement: Record<string, { from: string[]; to: string[] }>;
  };
}

export interface UploadResult {
  version: PlanVersion;
  warnings: string[];
  summary: Record<DiffRow["group"], number> | null;
  base: number | null;
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export const api = {
  meta: () => request<Meta>("/api/meta"),
  jobs: () => request<Job[]>("/api/jobs"),
  job: (id: string) => request<Job>(`/api/jobs/${id}`),
  createJob: (form: FormData) => request<Job>("/api/jobs", { method: "POST", body: form }),
  cancel: (id: string) => request<{ ok: boolean }>(`/api/jobs/${id}/cancel`, { method: "POST" }),
  retry: (id: string, step: string) =>
    request<{ ok: boolean }>(`/api/jobs/${id}/steps/${step}/retry`, { method: "POST" }),
  events: (id: string, after = 0) => request<JobEvent[]>(`/api/jobs/${id}/events?after=${after}`),
  requirements: (id: string) => request<Requirement[]>(`/api/jobs/${id}/requirements`),
  gaps: (id: string) => request<Gap[]>(`/api/jobs/${id}/gaps`),
  updateGap: (gapId: number, body: Partial<Pick<Gap, "answer" | "status">>) =>
    request<Gap>(`/api/gaps/${gapId}`, json("PATCH", body)),
  screens: (id: string) => request<Screen[]>(`/api/jobs/${id}/screens`),

  versions: (id: string) => request<PlanVersion[]>(`/api/jobs/${id}/testcases/versions`),
  plan: (id: string, version = "latest") => request<Plan>(`/api/jobs/${id}/testcases?version=${version}`),
  addCase: (id: string, body: Partial<CaseFields>) => request<TestCase>(`/api/jobs/${id}/testcases`, json("POST", body)),
  editCase: (caseId: number, body: Partial<CaseFields>) => request<TestCase>(`/api/testcases/${caseId}`, json("PATCH", body)),
  deleteCase: (caseId: number) => request<{ ok: boolean; version: number }>(`/api/testcases/${caseId}`, { method: "DELETE" }),
  approve: (id: string) =>
    request<{ version: PlanVersion; resumed: boolean; uncovered: string[] }>(`/api/jobs/${id}/testcases/approve`, { method: "POST" }),
  diff: (id: string, from: string, to: string) => request<PlanDiff>(`/api/jobs/${id}/testcases/diff?from=${from}&to=${to}`),
  uploadCases: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<UploadResult>(`/api/jobs/${id}/testcases/upload`, { method: "POST", body: form });
  },
  exportUrl: (id: string, format: "xlsx" | "csv", version: string, compare?: string) =>
    `/api/jobs/${id}/testcases/export?format=${format}&version=${version}${compare ? `&compare=${compare}` : ""}`,
};
