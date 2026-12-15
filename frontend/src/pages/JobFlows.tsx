import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, screenUrl, type Flow, type Generated, type JobEvent, type JobFlow, type Platform, type Run } from "../api/client";
import { RunPanel } from "../components/RunPanel";
import { AdminSettings } from "../components/AdminSettings";
import { FixButton, FixQueue, useFixes } from "../components/FixQueue";
import { Link } from "react-router-dom";
import { RunYaml } from "../components/RunYaml";
import { PlainError } from "../components/PlainError";
import { Empty, ErrorNote, Spinner, duration, timeAgo } from "../components/ui";

const PLATFORM_LABEL: Record<Platform, string> = { ios: "iOS", android: "Android", web: "Web" };
const RUN_STYLE: Record<string, string> = {
  queued: "bg-slate-100 text-slate-600",
  running: "bg-brand-50 text-brand-700",
  passed: "bg-emerald-50 text-emerald-700",
  failed: "bg-red-50 text-red-700",
  error: "bg-red-50 text-red-700",
  cancelled: "bg-slate-100 text-slate-500",
};

export default function JobFlows({ jobId, events, jobRunning, onOpenFlow }: { jobId: string; events: JobEvent[]; jobRunning: boolean; onOpenFlow?: (path: string) => void }) {
  const { data: flowData, error } = useQuery({ queryKey: ["flows", jobId], queryFn: () => api.flows(jobId) });
  const { data: runs = [] } = useQuery({ queryKey: ["runs", jobId], queryFn: () => api.runs(jobId) });
  const [shown, setShown] = useState<number | null>(null);

  if (error) return <ErrorNote error={error} />;
  if (!flowData) return <div className="flex justify-center py-16 text-slate-400"><Spinner className="h-6 w-6" /></div>;
  if (!flowData.exists)
    return <Empty title="Maestro suite not found">Test Pilot looks for flows in {flowData.suite}. Fix app_repo_path in config.toml and restart.</Empty>;

  const live = runs.find((r) => r.status === "running") ?? runs.find((r) => r.status === "queued") ?? (shown ? runs.find((r) => r.id === shown) : runs[0]);

  return (
    <div className="space-y-5">
      <div className="grid gap-5 lg:grid-cols-[minmax(320px,380px)_1fr] [&>*]:min-w-0">
        <RunPanel jobId={jobId} flows={flowData.flows} jobFlows={flowData.job_flows ?? []} jobRunning={jobRunning} webOnly={flowData.web_only} />
        {live ? <LiveRun jobId={jobId} run={live} events={events} jobFlows={flowData.job_flows ?? []} jobRunning={jobRunning} onOpenFlow={onOpenFlow} /> : (
          <Empty title="No runs yet">{flowData.web_only ? "Pick flows, then Run." : "Pick a platform and device, then Run."} The Simulator, emulator or Chrome window on your Mac shows the run live; each step ticks off here.</Empty>
        )}
      </div>
      <DataStrip jobId={jobId} />
      {!flowData.web_only && <AdminSettings jobId={jobId} />}
      <FixQueue jobId={jobId} />
      <RunList runs={runs} onShow={setShown} shownId={live?.id} />
      {!flowData.web_only && <FlowList flows={flowData.flows} suite={flowData.suite} />}
    </div>
  );
}

// ---------------------------------------------------------------- live run
/** The run's first stage when its flows need admin settings: set in a headless browser before the app starts. */
function AdminStage({ run }: { run: Run }) {
  const a = run.admin!;
  const failed = a.status === "failed";
  const shot = a.shot && `/api/runs/${run.id}/files/${a.shot.split("/").map(encodeURIComponent).join("/")}`;
  return (
    <div className={`mb-3 rounded-lg border px-3 py-2 text-sm ${failed ? "border-red-200 bg-red-50 text-red-900" : "border-slate-200 bg-slate-50 text-slate-700"}`}>
      <p className="flex flex-wrap items-center gap-x-2 font-semibold">
        {a.status === "running" ? <Spinner className="h-3.5 w-3.5" /> : <span aria-hidden>{failed ? "✗" : "✓"}</span>}
        Admin setup{a.status === "running" ? ": changing settings in the admin panel" : failed ? " failed: the app test did not run" : ""}
        {a.seconds != null && <span className="font-normal text-slate-500">{a.seconds}s</span>}
        {a.has_evidence && <a className="font-normal text-brand-700 hover:underline" href={`/api/runs/${run.id}/files/admin/evidence.html`} target="_blank" rel="noreferrer">evidence</a>}
      </p>
      <p className="mt-0.5 break-words text-xs">Needs: {a.needs || "the normal values"}{a.applied ? ` · ${a.status === "running" ? "changing" : "changed"}: ${a.applied}` : a.status === "ready" ? " · already set" : ""}</p>
      {a.error && <p className="mt-1 whitespace-pre-wrap break-words text-xs">{a.error}</p>}
      {shot && <a href={shot} target="_blank" rel="noreferrer"><img src={shot} alt="The admin panel when the setup failed" className="mt-2 max-h-48 rounded border border-red-200" /></a>}
    </div>
  );
}

type StepRow = { text: string; status: string; depth: number; error: string };
type FlowRow = { name: string; status: string; steps: StepRow[]; error?: string; seconds?: number };

function buildTree(run: Run, events: JobEvent[]): FlowRow[] {
  const flows: FlowRow[] = [];
  const byName = new Map<string, FlowRow>();
  const get = (name: string) => {
    let f = byName.get(name);
    if (!f) {
      f = { name, status: "running", steps: [] };
      byName.set(name, f);
      flows.push(f);
    }
    return f;
  };
  for (const e of events) {
    const d = e.data as Record<string, unknown> | null;
    if (!d || d.run_id !== run.id) continue;
    if (e.type === "run.step") {
      const f = get(String(d.flow));
      if (d.kind !== "step") continue;
      const text = String(d.text), status = String(d.status), depth = Number(d.depth ?? 0);
      if (status === "running") f.steps.push({ text, status, depth, error: "" });
      else {
        const open = [...f.steps].reverse().find((s) => s.text === text && s.depth === depth && s.status === "running");
        if (open) Object.assign(open, { status, error: String(d.error ?? "") });
        else f.steps.push({ text, status, depth, error: String(d.error ?? "") });
      }
    } else if (e.type === "run.flow") {
      const f = get(String(d.flow));
      f.status = String(d.status);
      f.error = String(d.error ?? "");
      if (typeof d.seconds === "number") f.seconds = d.seconds;
    }
  }
  // flows the log knows but stdout hasn't finished: done when the run is done
  if (!["running", "queued"].includes(run.status))
    for (const f of flows)
      if (f.status === "running") f.status = run.status === "passed" ? "passed" : f.steps.some((s) => s.status === "failed") || run.status === "error" ? "failed" : "passed";
  return flows;
}

const ICON: Record<string, string> = { completed: "✓", passed: "✓", failed: "✗", warned: "!", skipped: "–" };
const ICON_STYLE: Record<string, string> = {
  completed: "text-emerald-600",
  passed: "text-emerald-600",
  failed: "text-red-600",
  warned: "text-amber-600",
  skipped: "text-slate-400",
};

export function LiveRun({ jobId, run, events, jobFlows, jobRunning, onOpenFlow }: { jobId: string; run: Run; events: JobEvent[]; jobFlows: JobFlow[]; jobRunning: boolean; onOpenFlow?: (path: string) => void }) {
  const tree = useMemo(() => buildTree(run, events), [run, events]);
  const [open, setOpen] = useState<string | null>(null);
  const cancel = useMutation({ mutationFn: () => api.cancelRun(run.id) });
  const active = run.status === "running" || run.status === "queued";
  const current = active ? tree[tree.length - 1]?.name : null;
  const step7 = run.source === "s7_verify";
  const suiteRun = run.source === "s7_suite" || run.source === "s8_run";
  const { data: gen } = useQuery({ queryKey: ["generated", jobId], queryFn: () => api.generated(jobId), enabled: step7 });
  const cases = useMemo(
    () => (step7 ? (gen ? verifyCases(gen) : null) : runCases(run, tree, jobFlows)),
    [step7, gen, run, tree, jobFlows],
  );
  const [screenOn, setScreenOn] = useState(true);
  const [yamlOf, setYamlOf] = useState<{ file: string; label: string } | null>(null);
  const qc = useQueryClient();
  // Re-run one case of this run on the same device: a new run of just that flow (Test Pilot's job flows only)
  const canRerun = jobId !== "suite" && !!run.suite_dir;
  const rerun = useMutation({
    mutationFn: (file: string) => api.startRun(jobId, {
      platform: run.platform, device_id: run.device_id, flows: [file], install_build: false, headless: !!run.headless, source: "job",
    }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["runs", jobId] }),
  });
  const rerunButton = (file?: string) => canRerun && file && (
    <button className="shrink-0 rounded border border-slate-200 px-1.5 py-0.5 text-[10px] text-slate-600 hover:border-brand-300 hover:text-brand-700 disabled:opacity-50"
      disabled={rerun.isPending} onClick={() => rerun.mutate(file)} title={`Run just this case again on ${run.device_name}`}>
      ↻ Re-run
    </button>
  );
  const mobile = run.platform !== "web";
  // a log row's flow file: the run's file whose name matches the case ID at the start of the flow's name
  const fileFor = (name: string): string | undefined => {
    const id = name.split(":")[0].trim().toLowerCase();
    return run.flows.find((f) => stemOf(f).toLowerCase() === id) ?? run.flows.find((f) => tcOf(f) && tcOf(f) === tcOf(name)) ?? undefined;
  };

  return (
    <div className="card flex min-h-[420px] flex-col">
      <div className="flex items-center justify-between gap-3 border-b border-slate-100 px-4 py-2.5">
        <div className="min-w-0">
          <h3 className="flex items-center gap-2 text-sm font-semibold">
            Run {run.id} · {PLATFORM_LABEL[run.platform]} · {run.device_name}
            <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${RUN_STYLE[run.status]}`}>
              {active && <Spinner className="mr-1 inline h-3 w-3" />}
              {run.status}
            </span>
          </h3>
          <p className="text-xs text-slate-500">
            {suiteRun ? `Step 7 suite run · ${run.flows.length || "default"} flow(s)` : step7 ? `Step 7 re-run on its own · ${run.flows.map((f) => tcOf(f) ?? f).join(", ")}` : run.flows.length ? `${run.flows.length} flow(s)` : run.platform === "web" ? "all web flows" : "default suite"}
            {run.app_id && ` · ${run.app_id}`}
            {run.started_at && ` · ${duration(run.started_at, run.ended_at)}`}
            {!active && ` · ${run.passed} passed, ${run.failed} failed`}
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          {run.has_evidence && (
            <a className="btn-secondary py-1.5 text-xs" href={`/api/runs/${run.id}/files/evidence.html`} target="_blank" rel="noreferrer">
              Evidence report
            </a>
          )}
          {active && (
            <button className="btn-danger py-1.5 text-xs" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
              Cancel run
            </button>
          )}
        </div>
      </div>
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
      <div className="min-w-0 flex-1">
      {cases && <CaseProgress cases={cases} active={step7 ? jobRunning : active} step7={step7} gen={gen} runId={step7 ? null : run.id} jobId={jobId} onOpenFlow={onOpenFlow} rerunButton={step7 ? undefined : rerunButton} />}
        <ErrorNote error={rerun.error} />
      <div className="overflow-y-auto px-4 py-3">
        {(tree.length > 0 || active) && (
          <p className="mb-1.5 text-xs font-medium uppercase tracking-wide text-slate-400">
            Steps{step7 ? ` · run ${run.id}` : ""} (click a case to open its steps)
          </p>
        )}
        {run.admin && <AdminStage run={run} />}
        {run.status === "queued" && <p className="text-sm text-slate-500">Waiting for the device: another run is using it.</p>}
        {run.status === "error" && run.admin?.status !== "failed" && <pre className="whitespace-pre-wrap rounded-lg bg-red-50 p-3 text-xs text-red-800">{run.error}</pre>}
        {active && !tree.length && run.status === "running" && run.admin?.status !== "running" && (
          <p className="flex items-center gap-2 text-sm text-slate-500"><Spinner /> Starting Maestro… (the first iOS run installs its driver, about a minute)</p>
        )}
        <ul className="space-y-1">
          {tree.map((f) => {
            const expanded = open === f.name || (open === null && f.name === current);
            return (
              <li key={f.name}>
                <div className="flex items-center gap-1">
                <button className="flex min-w-0 flex-1 items-center gap-2 rounded px-1.5 py-1 text-left text-sm hover:bg-slate-50" onClick={() => setOpen(expanded ? "" : f.name)}>
                  <span className={`w-4 text-center font-bold ${ICON_STYLE[f.status] ?? "text-brand-600"}`}>
                    {f.status === "running" ? <Spinner className="h-3.5 w-3.5" /> : ICON[f.status] ?? "·"}
                  </span>
                  <span className="flex-1 truncate font-medium text-slate-800">{f.name}</span>
                  <span className="text-xs text-slate-400">{f.steps.filter((s) => s.status !== "running").length} steps</span>
                </button>
                {rerunButton(fileFor(f.name))}
                {fileFor(f.name) && (
                  <button className="shrink-0 rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-600 hover:border-brand-300 hover:text-brand-700"
                    onClick={() => setYamlOf({ file: fileFor(f.name)!, label: f.name })} title="See or edit this case's Maestro YAML">YAML</button>
                )}
                </div>
                {expanded && (
                  <ol className="mb-2 ml-7 space-y-0.5 border-l border-slate-100 pl-3 font-mono text-[12px]">
                    {f.steps.map((s, i) => (
                      <li key={i} style={{ paddingLeft: s.depth * 14 }} className="flex gap-2">
                        <span className={`w-3 shrink-0 text-center ${ICON_STYLE[s.status] ?? "text-brand-500"}`}>
                          {s.status === "running" ? "›" : ICON[s.status] ?? "·"}
                        </span>
                        <span className={s.status === "failed" ? "text-red-700" : "text-slate-700"}>
                          {s.text}
                          {s.error && <span className="block text-red-600">{s.error}</span>}
                        </span>
                      </li>
                    ))}
                  </ol>
                )}
              </li>
            );
          })}
        </ul>
      </div>
      </div>
      {yamlOf && (
        <RunYaml runId={run.id} jobId={jobId} file={yamlOf.file} label={yamlOf.label} onClose={() => setYamlOf(null)}
          onOpenFlow={onOpenFlow && ((p) => { setYamlOf(null); onOpenFlow(p); })} />
      )}
      {mobile && (
        <div className="shrink-0 border-t border-slate-100 p-3 md:w-[280px] md:border-l md:border-t-0">
          <div className="mb-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>{run.device_name} {active ? "· live" : ""}</span>
            <button className="text-brand-600 hover:underline" onClick={() => setScreenOn((v) => !v)}>
              {screenOn ? "Hide screen" : "Show screen"}
            </button>
          </div>
          {screenOn && <DeviceScreen platform={run.platform} deviceId={run.device_id} live={active} />}
        </div>
      )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- cases in the run
type CaseStatus = "pending" | "running" | "passed" | "failed";
type CaseRow = {
  id: string; title: string; status: CaseStatus; note: string; reason: string; seconds?: number; rank: string; file?: string;
  error?: string; at?: string; cause?: string; // a failure: Maestro's message, the command it failed at, Test Pilot's label
};

const CAUSE_LABEL: Record<string, string> = {
  missing_id: "missing ID",
  app_bug: "app bug",
  test_data: "test data",
  environment: "environment",
  lint: "broke a flow rule",
  admin_setup: "admin setup failed",
};
const TC = /tc[_-]?([a-z0-9]+)[_-](\d+)/i;

function tcOf(s: string): string | null {
  const m = s.match(TC);
  return m ? `TC-${m[1].toUpperCase()}-${m[2]}` : null;
}
const stemOf = (file: string) => (file.split("/").pop() ?? file).replace(/\.ya?ml$/, "");
/** Maestro names files by absolute path; inside the suite the relative path says the same. */
const shortPaths = (text: string) => text.replace(/\/\S*?\/suite\//g, "");
const nameTitle = (name: string) => name.replace(/^TC-[A-Z0-9]+-\d+:?\s*/, "");

/** A run's cases: the flows it was given, with what the log says about each so far. */
function runCases(run: Run, tree: FlowRow[], jobFlows: JobFlow[]): CaseRow[] {
  const titles = new Map(jobFlows.map((f) => [f.tc_id, f.title]));
  const seen = new Set<FlowRow>();
  const row = (id: string, title: string, t?: FlowRow, file?: string): CaseRow => {
    const status: CaseStatus = !t ? "pending" : t.status === "running" ? "running" : t.status === "passed" ? "passed" : "failed";
    const failed = t?.steps.find((s) => s.status === "failed");
    const last = t?.steps[t.steps.length - 1];
    return {
      id, title, status, seconds: t?.seconds, rank: t ? String(tree.indexOf(t)).padStart(5, "0") : "", file,
      note: status === "running" ? `Step ${t!.steps.length || 1}: ${last?.text ?? "starting"}` : "",
      reason: status === "failed" ? [failed && `At "${failed.text}"`, shortPaths(t?.error || failed?.error || "")].filter(Boolean).join(": ") || "Failed (no message in the log)" : "",
      error: status === "failed" ? shortPaths(t?.error || failed?.error || "") : undefined,
      at: status === "failed" ? failed?.text : undefined,
    };
  };
  const rows = run.flows.map((file) => {
    const tc = tcOf(file);
    const stem = stemOf(file).toLowerCase();
    const t = tree.find((x) => !seen.has(x) && ((tc && tcOf(x.name) === tc) || x.name.toLowerCase() === stem || x.name.split(":")[0].trim().toLowerCase() === stem));
    if (t) seen.add(t);
    const named = t && t.name.includes(":") ? t.name.split(":")[0].trim() : "";
    return row(tc ?? named, (tc && titles.get(tc)) || (t ? nameTitle(named ? t.name.slice(named.length + 1).trim() : t.name) : stemOf(file)), t, file);
  });
  // a run without a list (default suite, all web flows): the cases the log has shown so far
  for (const t of tree) if (!seen.has(t)) rows.push(row(tcOf(t.name) ?? "", nameTitle(t.name), t));
  return rows;
}

/** Step 7's cases: every picked case with a flow, and how far the suite run and fixes have got with each. */
function verifyCases(gen: Generated): CaseRow[] {
  const picked = new Set(gen.candidates.filter((c) => c.selected).map((c) => c.tc_id));
  const { passes, tries } = gen.defaults;
  return gen.flows
    .filter((f) => picked.has(f.tc_id))
    .map((f) => {
      const busy = f.state === "running" || f.state === "fixing";
      const status: CaseStatus = f.state === "passed" ? "passed" : f.state === "blocked" ? "failed" : busy ? "running" : "pending";
      const fixes = f.attempts ? ` after ${f.attempts} fix${f.attempts === 1 ? "" : "es"}` : "";
      const error = shortPaths(f.last_error ?? "").replace(/^(Android|iOS|Web): /, "");
      return {
        id: f.tc_id, title: f.title, status, rank: f.updated_at, file: f.path,
        note:
          f.state === "fixing" ? `A run failed: the AI is fixing the flow (fix ${f.attempts} of up to ${tries})`
          : f.state === "running" ? `Running${fixes}${fixes ? `; a fixed flow needs ${passes} passes on its own` : ""}`
          : f.state === "drafting" ? "The flow is still being written"
          : f.state === "passed" ? `Passed${fixes ? `${fixes}, then ${passes} runs on its own` : " in the suite run"}`
          : "",
        reason:
          status === "failed" ? `${CAUSE_LABEL[f.blocked_reason ?? ""] ?? f.blocked_reason ?? "Couldn't pass"}${fixes}: ${error}`
          : busy && error ? `Last failure: ${error}`
          : "",
        error: status === "failed" ? error : undefined,
        cause: status === "failed" ? `${CAUSE_LABEL[f.blocked_reason ?? ""] ?? f.blocked_reason ?? "Couldn't pass"}${fixes}` : undefined,
      };
    });
}

type CaseFilter = "all" | "done" | "passed" | "failed" | "pending";

/** Totals, the case running now, the last one to finish (and why it failed), and every case with its status. */
function CaseProgress({ cases, active, step7, gen, runId, jobId, onOpenFlow, rerunButton }: {
  cases: CaseRow[]; active: boolean; step7: boolean; gen?: Generated; runId: number | null; jobId: string; onOpenFlow?: (path: string) => void;
  rerunButton?: (file?: string) => ReactNode;
}) {
  const [filter, setFilter] = useState<CaseFilter>("all");
  const [yaml, setYaml] = useState<CaseRow | null>(null);
  const yamlButton = (c: CaseRow) => c.file && (
    <button className="shrink-0 rounded border border-slate-200 px-1.5 py-0.5 font-mono text-[10px] text-slate-600 hover:border-brand-300 hover:text-brand-700"
      onClick={() => setYaml(c)} title="See this case's Maestro YAML">YAML</button>
  );
  const n = (s: CaseStatus) => cases.filter((c) => c.status === s).length;
  const passed = n("passed"), failed = n("failed"), pending = n("pending");
  const done = passed + failed;
  const now = cases.filter((c) => c.status === "running");
  const last = cases.filter((c) => c.status === "passed" || c.status === "failed").sort((a, b) => b.rank.localeCompare(a.rank))[0];
  const failLabel = step7 ? "Couldn't pass" : "Failed";
  const tiles: [CaseFilter, string, number, string][] = [
    ["all", "Cases", cases.length, "text-slate-900"],
    ["done", step7 ? "Checked" : "Ran", done, "text-slate-900"],
    ["passed", "Passed", passed, "text-emerald-700"],
    ["failed", failLabel, failed, "text-red-700"],
    ["pending", active ? "Pending" : "Not run", pending, "text-slate-500"],
  ];
  const shown = cases.filter((c) =>
    filter === "all" ? true : filter === "done" ? c.status === "passed" || c.status === "failed" : c.status === filter);

  return (
    <div className="space-y-3 border-b border-slate-100 px-4 py-3">
      {step7 && gen && (
        <p className="text-xs text-slate-500">
          Step 7 runs the suite (one run per feature group). A flow that fails runs again on its own; only if it fails again does the AI fix it, and a fixed flow must pass {gen.defaults.passes} runs on its own
          (up to {gen.defaults.tries} fixes) or gives up and says why.
        </p>
      )}
      <div className="grid grid-cols-5 gap-2">
        {tiles.map(([key, label, value, color]) => (
          <button
            key={key}
            onClick={() => setFilter(key)}
            className={`rounded-lg border px-2 py-1.5 text-left ${filter === key ? "border-brand-300 bg-brand-50" : "border-slate-200 hover:bg-slate-50"}`}
          >
            <span className="block text-[11px] text-slate-500">{label}</span>
            <span className={`text-lg font-semibold tabular-nums ${color}`}>{value}</span>
          </button>
        ))}
      </div>
      {cases.length > 0 && (
        <div className="flex h-1.5 overflow-hidden rounded-full bg-slate-100">
          <div className="h-full bg-emerald-500 transition-all" style={{ width: `${(passed / cases.length) * 100}%` }} />
          <div className="h-full bg-red-400 transition-all" style={{ width: `${(failed / cases.length) * 100}%` }} />
        </div>
      )}

      {active && (
        <div className="rounded-lg bg-brand-50 px-3 py-2 text-sm">
          <p className="text-[11px] font-medium uppercase tracking-wide text-brand-500">Running now</p>
          {now.length ? (
            now.map((c) => (
              <div key={c.id + c.title}>
                <p className="flex items-center gap-2">
                  <Spinner className="h-3.5 w-3.5 shrink-0 text-brand-600" />
                  {c.id && <span className="font-mono text-xs text-brand-700">{c.id}</span>}
                  <span className="truncate font-medium text-slate-900">{c.title}</span>
                </p>
                {c.note && <p className="ml-[22px] text-xs text-slate-600">{c.note}</p>}
                {c.reason && <p className="ml-[22px] line-clamp-2 text-xs text-amber-700" title={c.reason}>{c.reason}</p>}
              </div>
            ))
          ) : (
            <p className="text-slate-500">{pending ? "Starting the next case…" : "Finishing up…"}</p>
          )}
        </div>
      )}

      {last && (
        <div className={`rounded-lg px-3 py-2 text-sm ${last.status === "passed" ? "bg-emerald-50" : "bg-red-50"}`}>
          <p className={`text-[11px] font-medium uppercase tracking-wide ${last.status === "passed" ? "text-emerald-600" : "text-red-600"}`}>
            Last finished: {last.status === "passed" ? "passed" : failLabel.toLowerCase()}
            {last.seconds != null && ` in ${Math.round(last.seconds)}s`}
          </p>
          <p className="flex items-center gap-2">
            {last.id && <span className="shrink-0 font-mono text-xs text-slate-600">{last.id}</span>}
            <span className="min-w-0 flex-1 truncate font-medium text-slate-900">{last.title}</span>
            {rerunButton?.(last.file)}
            {yamlButton(last)}
          </p>
          {last.status === "failed" ? (
            <div className="mt-1"><PlainError error={last.error ?? last.reason} at={last.at} cause={last.cause} runId={runId} jobId={jobId} file={last.file} /></div>
          ) : (
            last.note && <p className="text-xs text-emerald-700">{last.note}</p>
          )}
        </div>
      )}

      <ul className="max-h-64 divide-y divide-slate-100 overflow-y-auto rounded-lg border border-slate-200 text-sm">
        {shown.map((c, i) => (
          <li key={`${c.id}-${i}`} className="px-2.5 py-1.5">
            <p className="flex items-center gap-2">
              <span className={`w-4 shrink-0 text-center font-bold ${ICON_STYLE[c.status] ?? "text-slate-300"}`}>
                {c.status === "running" ? <Spinner className="h-3.5 w-3.5 text-brand-600" /> : c.status === "pending" ? "○" : ICON[c.status]}
              </span>
              {c.id && <span className="shrink-0 font-mono text-xs text-brand-600">{c.id}</span>}
              <span className="min-w-0 flex-1 truncate text-slate-800">{c.title}</span>
              {c.status !== "running" && rerunButton?.(c.file)}
              {yamlButton(c)}
              <span className="shrink-0 text-xs text-slate-400">
                {c.status === "pending" ? (active ? "pending" : "not run") : c.status === "failed" ? failLabel.toLowerCase() : c.status}
                {c.seconds != null && ` · ${Math.round(c.seconds)}s`}
              </span>
            </p>
            {c.status === "failed" && c.reason && (
              <div className="ml-6"><PlainError compact error={c.error ?? c.reason} at={c.at} cause={c.cause} /></div>
            )}
          </li>
        ))}
        {!shown.length && <li className="px-2.5 py-2 text-xs text-slate-400">No cases here.</li>}
      </ul>
      {yaml?.file && (
        <RunYaml runId={runId} jobId={jobId} file={yaml.file} label={`${yaml.id} ${yaml.title}`} onClose={() => setYaml(null)}
          onOpenFlow={onOpenFlow && ((p) => { setYaml(null); onOpenFlow(p); })} />
      )}
    </div>
  );
}

/** The device's screen, refreshed about once a second while `live` (a picture each time the last one has loaded). */
function DeviceScreen({ platform, deviceId, live }: { platform: Platform; deviceId: string; live: boolean }) {
  const [tick, setTick] = useState(0);
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    setTick(Date.now());
  }, [platform, deviceId, live]);
  const next = (delay: number) => {
    if (live) window.setTimeout(() => setTick(Date.now()), delay);
  };
  return (
    <div className="relative flex min-h-[200px] items-center justify-center overflow-hidden rounded-xl bg-slate-900">
      {tick > 0 && (
        <img
          src={`${screenUrl(platform, deviceId)}?t=${tick}`}
          alt={`Screen of ${deviceId}`}
          className={`max-h-[560px] w-full object-contain ${failed ? "hidden" : ""}`}
          onLoad={() => {
            setFailed(false);
            setLoaded(true);
            next(700);
          }}
          onError={() => {
            setFailed(true);
            next(3000);
          }}
        />
      )}
      {(failed || !loaded) && (
        <p className="absolute px-4 text-center text-xs text-slate-400">
          {failed ? "No picture: the device isn't running." : <Spinner className="mx-auto h-4 w-4" />}
        </p>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- results
export function RunList({ runs, onShow, shownId }: { runs: Run[]; onShow: (id: number) => void; shownId?: number }) {
  const [open, setOpen] = useState<number | null>(null);
  if (!runs.length) return null;
  return (
    <div className="card overflow-x-auto">
      <h3 className="border-b border-slate-100 px-4 py-2.5 text-sm font-semibold">Results</h3>
      <table className="w-full min-w-[760px] text-left text-sm">
        <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
          <tr>
            <th className="px-3 py-2">Run</th>
            <th className="px-3 py-2">When</th>
            <th className="px-3 py-2">Platform · device</th>
            <th className="px-3 py-2">Flows</th>
            <th className="px-3 py-2">Result</th>
            <th className="px-3 py-2">Time</th>
            <th className="px-3 py-2">Evidence</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {runs.map((r) => (
            <Fragment key={r.id}>
              <tr
                className={`cursor-pointer hover:bg-slate-50 ${shownId === r.id ? "bg-brand-50/50" : ""}`}
                onClick={() => {
                  onShow(r.id);
                  setOpen(open === r.id ? null : r.id);
                }}
              >
                <td className="px-3 py-2 font-mono text-xs">#{r.id}{(r.source === "s7_suite" || r.source === "s8_run") && <span className="ml-1 text-slate-400">suite run</span>}</td>
                <td className="px-3 py-2 text-xs text-slate-500">{timeAgo(r.created_at)}</td>
                <td className="px-3 py-2">{PLATFORM_LABEL[r.platform]} · {r.device_name}</td>
                <td className="px-3 py-2 text-xs text-slate-600">{r.flows.length ? `${r.flows.length} picked` : r.platform === "web" ? "web/" : "default suite"}</td>
                <td className="px-3 py-2">
                  <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${RUN_STYLE[r.status]}`}>{r.status}</span>
                  {r.passed + r.failed > 0 && <span className="ml-2 text-xs text-slate-600">{r.passed}/{r.passed + r.failed} passed</span>}
                </td>
                <td className="px-3 py-2 text-xs text-slate-500">{duration(r.started_at, r.ended_at)}</td>
                <td className="px-3 py-2 text-xs" onClick={(e) => e.stopPropagation()}>
                  {r.has_evidence ? (
                    <>
                      <a className="text-brand-600 hover:underline" href={`/api/runs/${r.id}/files/evidence.html`} target="_blank" rel="noreferrer">evidence.html</a>
                      <a className="ml-2 text-slate-500 hover:underline" href={`/api/runs/${r.id}/files/report.html`} target="_blank" rel="noreferrer">steps</a>
                    </>
                  ) : "–"}
                </td>
              </tr>
              {open === r.id && (
                <tr>
                  <td colSpan={7} className="bg-slate-50 px-3 py-3">
                    <RunResults runId={r.id} />
                  </td>
                </tr>
              )}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RunResults({ runId }: { runId: number }) {
  const { data: run } = useQuery({ queryKey: ["run", runId], queryFn: () => api.run(runId) });
  const { data: fixItems = [] } = useFixes();
  if (!run) return <Spinner />;
  // Test Pilot's own flows (a job's draft suite, or the shared suite) can be fixed; the app repo's own suite can't
  const fixable = (run.job_id === "suite" || !!run.suite_dir) && run.status !== "running" && run.status !== "queued";
  if (run.error) return <pre className="whitespace-pre-wrap text-xs text-red-700">{run.error}</pre>;
  if (!run.results?.length) return <p className="text-sm text-slate-500">No flow results yet.</p>;
  return (
    <ul className="space-y-2">
      {run.results.map((x) => (
        <li key={x.id} className="flex gap-3 rounded-lg bg-white p-2.5 ring-1 ring-slate-200">
          {x.has_screenshot && (
            <a href={`/api/run-results/${x.id}/screenshot`} target="_blank" rel="noreferrer" className="shrink-0">
              <img src={`/api/run-results/${x.id}/screenshot`} alt="" className="h-24 w-14 rounded border border-slate-200 object-cover object-top" loading="lazy" />
            </a>
          )}
          <div className="min-w-0 text-sm">
            <p className="font-medium">
              <span className={x.status === "passed" ? "text-emerald-600" : "text-red-600"}>{x.status === "passed" ? "✓" : "✗"}</span> {x.flow_name}
              <span className="ml-2 font-mono text-xs text-slate-400">{x.flow_file} · {x.duration_s.toFixed(0)}s</span>
            </p>
            {x.failed_step && <p className="mt-0.5 font-mono text-xs text-slate-600">{x.failed_step}</p>}
            {x.error && <p className="mt-0.5 text-xs text-red-700">{x.error}</p>}
            {x.status === "failed" && fixable && <FixButton resultId={x.id} items={fixItems} />}
          </div>
        </li>
      ))}
    </ul>
  );
}

// ---------------------------------------------------------------- flows
function FlowList({ flows, suite }: { flows: Flow[]; suite: string }) {
  const [yamlFor, setYamlFor] = useState<string | null>(null);
  const { data: yaml } = useQuery({ queryKey: ["flow-yaml", yamlFor], queryFn: () => api.flowYaml(yamlFor!), enabled: !!yamlFor });
  const chip = (r?: { status: string }) =>
    r ? <span className={r.status === "passed" ? "text-emerald-600" : "text-red-600"}>{r.status === "passed" ? "✓ passed" : "✗ failed"}</span> : <span className="text-slate-300">–</span>;
  return (
    <div className="card overflow-x-auto">
      <div className="flex items-baseline justify-between border-b border-slate-100 px-4 py-2.5">
        <h3 className="text-sm font-semibold">Suite flows in the app repo ({flows.length})</h3>
        <span className="truncate pl-4 font-mono text-xs text-slate-400">{suite}</span>
      </div>
      <table className="w-full min-w-[760px] text-left text-sm">
        <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
          <tr>
            <th className="px-3 py-2">Flow</th>
            <th className="px-3 py-2">Test cases</th>
            <th className="px-3 py-2">iOS</th>
            <th className="px-3 py-2">Android</th>
            <th className="px-3 py-2">Web</th>
            <th className="px-3 py-2">Tags</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {flows.map((f) => (
            <tr key={f.file} className="cursor-pointer align-top hover:bg-slate-50" onClick={() => setYamlFor(f.file)}>
              <td className="px-3 py-2">
                <span className="block text-slate-800">{f.name}</span>
                <span className="font-mono text-[11px] text-slate-400">{f.file}</span>
              </td>
              <td className="px-3 py-2 font-mono text-xs text-slate-600">{f.tc_ids.join(", ") || "–"}</td>
              <td className="px-3 py-2 text-xs">{f.platform === "mobile" ? chip(f.results.ios) : ""}</td>
              <td className="px-3 py-2 text-xs">{f.platform === "mobile" ? chip(f.results.android) : ""}</td>
              <td className="px-3 py-2 text-xs">{f.platform === "web" ? chip(f.results.web) : ""}</td>
              <td className="px-3 py-2">
                <div className="flex flex-wrap gap-1">
                  {f.tags.map((t) => (
                    <span key={t} className={`rounded px-1.5 py-0.5 text-[11px] ${f.excluded_by.includes(t) ? "bg-amber-50 text-amber-800" : "bg-slate-100 text-slate-600"}`}>{t}</span>
                  ))}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {yamlFor && (
        <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/20" onClick={() => setYamlFor(null)}>
          <aside className="flex h-full w-full max-w-[640px] flex-col bg-white shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <header className="flex items-center justify-between border-b border-slate-100 px-5 py-3">
              <p className="font-mono text-sm">{yamlFor}</p>
              <button className="text-slate-400 hover:text-slate-700" onClick={() => setYamlFor(null)} aria-label="Close">✕</button>
            </header>
            <pre className="flex-1 overflow-auto bg-slate-50 p-4 font-mono text-[12px] leading-relaxed text-slate-800">{yaml?.yaml ?? "Loading…"}</pre>
            <p className="border-t border-slate-100 px-5 py-2 text-xs text-slate-500">Read-only in v1. Edit flows in the app repo or Maestro Studio.</p>
          </aside>
        </div>
      )}
    </div>
  );
}

/** Test data lives on its own stage now: here only whether any case is skipped for lack of it. */
function DataStrip({ jobId }: { jobId: string }) {
  const { data } = useQuery({ queryKey: ["testdata", jobId], queryFn: () => api.testData(jobId) });
  if (!data?.vars.length) return null;
  const n = new Set(data.vars.flatMap((v) => v.unset)).size;
  return (
    <div className={`flex flex-wrap items-center justify-between gap-3 rounded-2xl border px-4 py-3 text-sm ${n ? "border-sun-300 bg-sun-50 text-amber-950" : "border-emerald-200 bg-emerald-50 text-emerald-900"}`}>
      <span>
        <b>Test data · {data.env.toUpperCase()}:</b>{" "}
        {n ? `${n} case${n === 1 ? "" : "s"} have no value for something they type, so they are skipped in runs.` : "every case has its values."}
      </span>
      <Link to={`/jobs/${jobId}/data`} className="font-semibold text-brand-700 hover:underline">{n ? "Enter test data →" : "Edit test data →"}</Link>
    </div>
  );
}
