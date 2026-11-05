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
  results?: { cases: number; passed: number; failed: number }; // jobs list: each case's newest run result
  ai: JobAi;
}

export type AiProvider = "claude" | "local";
export type ModelKind = "plan" | "write" | "fast";

export interface JobAi {
  choice: AiProvider | null; // null = config [ai] per kind
  routing: Record<ModelKind, AiProvider>;
  models: Record<ModelKind, string>;
}

export interface AiStatus {
  claude_key: boolean;
  claude_models: Record<ModelKind, string>;
  routing: Record<ModelKind, AiProvider>;
  local: { base_url: string; reachable: boolean; installed: string[]; configured: Record<ModelKind, string>; missing: string[]; vision: boolean };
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
  checks: {
    anthropic_key: boolean;
    figma_token: boolean;
    notion_token?: boolean;
    app_repo: boolean;
    app_repo_path: string;
    fake_ai?: boolean;
    maestro_version?: string | null;
    maestro_pinned?: string | null;
    maestro_mismatch?: boolean;
    maestro_suite?: boolean;
  };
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
  group: string; // feature group: its folder in the shared Maestro suite
  origin: "uploaded" | "suggested" | "";
}

export type CaseFields = Omit<TestCase, "id" | "version_id" | "source_tc_id" | "origin">;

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

export type Platform = "ios" | "android" | "web";

/** The shared Test Pilot suite: passed flows from every job, grouped by feature. */
export interface SuiteFlow {
  tc_id: string;
  title: string;
  priority: string;
  platforms: string[];
  file: string;
  web_file: string | null;
  name: string;
  tags: string[];
  fresh_app: boolean;
  sends: boolean;
  job_id: string;
  job_name: string;
  verified_at: string;
}
export interface SuiteGroup {
  slug: string;
  name: string;
  flows: SuiteFlow[];
  jobs: string[];
}
export interface Suite {
  built_at: string;
  groups: SuiteGroup[];
  job_id: string;
  branch: string;
  root: string;
  maestro_suite: string;
}

export interface Device {
  id: string;
  name: string;
  platform: Platform;
  state: "booted" | "booting" | "off";
  os: string;
}

// ---------------------------------------------------------------- steps 5-7 (M5)
export interface IdElement {
  semantics_id: string;
  screen: string;
  element: string;
  exists_in_code: boolean;
  used_in_code: boolean;
  code_path: string | null;
  test_cases: string[];
  proposed_constant: string | null;
}

/** Where the app's semantics IDs come from: its code (when the app repo is on this Mac) and an uploaded list. */
export interface IdSources {
  repo_found: boolean;
  total: number;
  code: number;
  uploaded: number;
  uploaded_file: string | null;
}

/** Step 5's elements for one case: IDs the app has, and elements it has no ID for. */
export interface CaseIds {
  ok: string[];
  missing: { screen: string; element: string; suggested: string }[];
}

export interface IdContract {
  code_path: string;
  code_path_from: "job" | "config";
  elements: IdElement[];
  missing: number;
  unused: number;
  has_patch: boolean;
  sources: IdSources;
}

export type GenState = "drafting" | "ready" | "running" | "fixing" | "passed" | "blocked";

export interface PlatformResult {
  status: "passed" | "blocked";
  passes?: number;
  tries: number;
  run_id: number;
  cause?: string;
  reason?: string;
}

export interface LintIssue {
  rule: number;
  level: "error" | "warning";
  message: string;
  line: number | null;
}

export interface GenFlow {
  id: number;
  tc_id: string;
  title: string;
  priority: string;
  platforms: string[];
  path: string;
  web_path: string | null;
  state: GenState;
  attempts: number;
  last_error: string | null;
  blocked_reason: string | null;
  platform_results: Partial<Record<Platform, PlatformResult>>;
  lint: LintIssue[];
  updated_at: string;
  approved_at: string | null;
  ids: CaseIds | null;
  unknown_ids: string[]; // IDs its YAML uses that the app doesn't have
}

export interface GenFlowDetail extends GenFlow {
  yaml: string | null;
  web_yaml: string | null;
  runs: { id: number; platform: Platform; status: string; source: string; error: string; started_at: string | null }[];
}

export interface Generated {
  candidates: { tc_id: string; title: string; priority: string; platforms: string[]; selected: boolean; state: GenState | null; ids: CaseIds | null }[];
  review: { required: boolean; waiting: boolean };
  flows: GenFlow[];
  defaults: { priorities: string[]; max_cases: number; tries: number; passes: number };
  custom_selection: boolean;
  plan_approved: boolean;
  metrics: { flows: number; passed: number; blocked: Record<string, number>; first_run_pass_rate_pct: number | null; fix_attempts: number } | null;
}

export interface Flow {
  file: string;
  stem: string;
  name: string;
  tags: string[];
  tc_ids: string[];
  platform: "mobile" | "web";
  default: boolean;
  excluded_by: string[];
  results: Partial<Record<Platform, { status: string; run_id: number; error: string | null }>>;
  priority: string | null; // from this job's plan, when the flow has one of its case IDs
}

/** A flow Test Pilot wrote for this job (steps 6-7), in the job's draft suite. */
export interface JobFlow {
  tc_id: string;
  title: string;
  priority: string | null;
  state: GenState;
  blocked_reason: string | null;
  file: string;
  web_file: string | null;
  tags: string[];
  results: Partial<Record<Platform, { status: string; run_id: number; error: string | null }>>;
}

export interface RunResult {
  id: number;
  run_id: number;
  flow_file: string;
  flow_name: string;
  status: "passed" | "failed";
  steps: number;
  duration_s: number;
  failed_step: string | null;
  error: string | null;
  has_screenshot: boolean;
}

export interface Run {
  id: number;
  job_id: string;
  platform: Platform;
  device_id: string;
  device_name: string;
  status: "queued" | "running" | "passed" | "failed" | "error" | "cancelled";
  flows: string[];
  include_tags: string;
  exclude_tags: string;
  app_id: string;
  source: string;
  passed: number;
  failed: number;
  exit_code: number | null;
  error: string | null;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  has_evidence: boolean;
  active: boolean;
  results?: RunResult[];
}

export interface ReportFlow {
  tc_id: string;
  title?: string;
  state: GenState;
  path: string;
  blocked_reason: string | null;
  fixes: number;
  last_error: string | null;
  platforms?: Partial<Record<Platform, { status: string; cause?: string | null; reason?: string | null; run_id?: number | null }>>;
}

export interface Report {
  job: string;
  plan_version: number;
  cases: number;
  by_type: Record<string, number>;
  coverage: { requirements: number; covered: number; uncovered: string[] };
  runs: { run_id: number; platform: Platform; device: string; passed: number; failed: number }[];
  flows: ReportFlow[];
  manual: { id: string; title: string; type: string; reason: string; automation_path: string | null }[];
  branch?: { name: string; commit: string | null; flows: string[] };
  generated_at?: string;
  evidence: Record<string, boolean>; // run id -> has evidence.html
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

export const screenUrl = (platform: Platform, deviceId: string) =>
  `/api/devices/${platform}/${encodeURIComponent(deviceId)}/screen`;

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
  report: (id: string) => request<Report>(`/api/jobs/${id}/report`),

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
  devices: () => request<Device[]>("/api/devices"),
  suite: () => request<Suite>("/api/suite"),
  rebuildSuite: () => request<Suite>("/api/suite/rebuild", { method: "POST" }),
  suiteRuns: () => request<Run[]>("/api/suite/runs"),
  runSuite: (body: { platform: Platform; device_id: string; groups: string[]; include_sends: boolean; headless?: boolean }) =>
    request<Run>("/api/suite/runs", json("POST", body)),
  commitSuite: () => request<{ branch: string; commit: string; new_commit: boolean; files: number }>("/api/suite/commit", { method: "POST" }),
  bootDevice: (platform: Platform, id: string) => request<{ message: string }>("/api/devices/boot", json("POST", { platform, id })),
  flows: (id: string) => request<{ suite: string; exists: boolean; flows: Flow[]; job_flows: JobFlow[] }>(`/api/jobs/${id}/flows`),
  flowYaml: (file: string) => request<{ file: string; yaml: string }>(`/api/flows/${file}`),
  builds: (id: string) =>
    request<Record<"ios" | "android", { app_id: string; has_build: boolean; file: string | null; version: string | null }>>(`/api/jobs/${id}/builds`),
  addBuild: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<{ platform: string; app_id: string | null; version: string | null; note: string | null; warning: boolean }>(
      `/api/jobs/${id}/builds`, { method: "POST", body: form });
  },
  runs: (id: string) => request<Run[]>(`/api/jobs/${id}/runs`),
  run: (runId: number) => request<Run>(`/api/runs/${runId}`),
  startRun: (
    id: string,
    body: { platform: Platform; device_id: string; flows: string[]; install_build: boolean; headless: boolean; source?: "job" },
  ) =>
    request<Run>(`/api/jobs/${id}/runs`, json("POST", body)),
  cancelRun: (runId: number) => request<{ ok: boolean }>(`/api/runs/${runId}/cancel`, { method: "POST" }),
  maestroStudio: () => request<{ ok: boolean; message: string }>("/api/tools/maestro-studio", { method: "POST" }),
  aiStatus: () => request<AiStatus>("/api/ai/status"),
  setJobAi: (id: string, provider: AiProvider | null) => request<JobAi>(`/api/jobs/${id}/ai`, json("PATCH", { provider })),
  ids: (id: string) => request<IdContract>(`/api/jobs/${id}/ids`),
  idPatchUrl: (id: string) => `/api/jobs/${id}/ids/patch`,
  idTemplateUrl: "/api/semantics-ids/template",
  uploadIds: (id: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return request<IdSources & { ok: boolean }>(`/api/jobs/${id}/semantics-ids`, { method: "POST", body: form });
  },
  approveFlows: (id: string, tc_ids: string[]) =>
    request<{ approved: string[]; dropped: string[]; resumed: boolean }>(`/api/jobs/${id}/generated/approve`, json("POST", { tc_ids })),
  setCodePath: (id: string, code_path: string | null) =>
    request<{ ok: boolean; code_path: string | null }>(`/api/jobs/${id}/code-path`, json("PATCH", { code_path })),
  generated: (id: string) => request<Generated>(`/api/jobs/${id}/generated`),
  setSelection: (id: string, tc_ids: string[], write: boolean) =>
    request<{ tc_ids: string[]; started: boolean }>(`/api/jobs/${id}/generated/selection`, json("PUT", { tc_ids, write })),
  generatedFlow: (flowId: number) => request<GenFlowDetail>(`/api/generated-flows/${flowId}`),
  exportUrl: (id: string, format: "xlsx" | "csv", version: string, compare?: string) =>
    `/api/jobs/${id}/testcases/export?format=${format}&version=${version}${compare ? `&compare=${compare}` : ""}`,
};
