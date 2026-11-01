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
  checks: { anthropic_key: boolean; figma_token: boolean; app_repo: boolean; app_repo_path: string };
  models: Record<string, string>;
}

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
    request<Gap>(`/api/gaps/${gapId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  screens: (id: string) => request<Screen[]>(`/api/jobs/${id}/screens`),
};
