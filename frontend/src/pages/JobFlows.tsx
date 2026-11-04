import { Fragment, useEffect, useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, screenUrl, type Flow, type JobEvent, type Platform, type Run } from "../api/client";
import { GeneratedFlows } from "../components/GeneratedFlows";
import { RunPanel } from "../components/RunPanel";
import { Empty, ErrorNote, Spinner, duration, timeAgo } from "../components/ui";

const PLATFORM_LABEL: Record<Platform, string> = { ios: "iOS", android: "Android", web: "Web" };
const RUN_STYLE: Record<string, string> = {
  queued: "bg-slate-100 text-slate-600",
  running: "bg-indigo-50 text-indigo-700",
  passed: "bg-emerald-50 text-emerald-700",
  failed: "bg-red-50 text-red-700",
  error: "bg-red-50 text-red-700",
  cancelled: "bg-slate-100 text-slate-500",
};

export default function JobFlows({ jobId, events, jobRunning }: { jobId: string; events: JobEvent[]; jobRunning: boolean }) {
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
      <div className="grid gap-5 lg:grid-cols-[minmax(320px,380px)_1fr]">
        <RunPanel jobId={jobId} flows={flowData.flows} jobFlows={flowData.job_flows ?? []} jobRunning={jobRunning} />
        {live ? <LiveRun run={live} events={events} /> : (
          <Empty title="No runs yet">Pick a platform and device, then Run. The Simulator, emulator or Chrome window on your Mac shows the run live; each step ticks off here.</Empty>
        )}
      </div>
      <RunList runs={runs} onShow={setShown} shownId={live?.id} />
      <GeneratedFlows jobId={jobId} stepsBusy={jobRunning} />
      <FlowList flows={flowData.flows} suite={flowData.suite} />
    </div>
  );
}

// ---------------------------------------------------------------- live run
type StepRow = { text: string; status: string; depth: number; error: string };
type FlowRow = { name: string; status: string; steps: StepRow[]; error?: string };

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

function LiveRun({ run, events }: { run: Run; events: JobEvent[] }) {
  const tree = useMemo(() => buildTree(run, events), [run, events]);
  const [open, setOpen] = useState<string | null>(null);
  const cancel = useMutation({ mutationFn: () => api.cancelRun(run.id) });
  const active = run.status === "running" || run.status === "queued";
  const current = active ? tree[tree.length - 1]?.name : null;
  const total = run.flows.length || null; // null: the default suite, count unknown until it ends
  const finished = tree.filter((f) => f.status !== "running").length;
  const runningFlow = active ? tree.find((f) => f.status === "running") : undefined;
  const [screenOn, setScreenOn] = useState(true);
  const mobile = run.platform !== "web";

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
            {run.flows.length ? `${run.flows.length} flow(s)` : run.platform === "web" ? "all web flows" : "default suite"}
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
      {active && run.status === "running" && (
        <div className="border-b border-slate-100 px-4 py-2.5">
          <div className="flex items-baseline justify-between gap-3 text-sm">
            <p className="min-w-0 truncate">
              {runningFlow ? (
                <>
                  <span className="text-slate-500">Running {total ? `${Math.min(finished + 1, total)} of ${total}` : `flow ${finished + 1}`}:</span>{" "}
                  <span className="font-medium text-slate-900">{runningFlow.name}</span>
                </>
              ) : (
                <span className="text-slate-500">Starting{total ? ` (${total} flow${total === 1 ? "" : "s"})` : ""}…</span>
              )}
            </p>
            <span className="shrink-0 text-xs text-slate-500">
              {tree.filter((f) => f.status === "passed").length} passed · {tree.filter((f) => f.status === "failed").length} failed
            </span>
          </div>
          {total && (
            <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-100">
              <div className="h-full rounded-full bg-indigo-500 transition-all" style={{ width: `${(finished / total) * 100}%` }} />
            </div>
          )}
        </div>
      )}
      <div className="flex min-h-0 flex-1 flex-col md:flex-row">
      <div className="min-w-0 flex-1 overflow-y-auto px-4 py-3">
        {run.status === "queued" && <p className="text-sm text-slate-500">Waiting for the device: another run is using it.</p>}
        {run.status === "error" && <pre className="whitespace-pre-wrap rounded-lg bg-red-50 p-3 text-xs text-red-800">{run.error}</pre>}
        {active && !tree.length && run.status === "running" && (
          <p className="flex items-center gap-2 text-sm text-slate-500"><Spinner /> Starting Maestro… (the first iOS run installs its driver, about a minute)</p>
        )}
        <ul className="space-y-1">
          {tree.map((f) => {
            const expanded = open === f.name || (open === null && f.name === current);
            return (
              <li key={f.name}>
                <button className="flex w-full items-center gap-2 rounded px-1.5 py-1 text-left text-sm hover:bg-slate-50" onClick={() => setOpen(expanded ? "" : f.name)}>
                  <span className={`w-4 text-center font-bold ${ICON_STYLE[f.status] ?? "text-indigo-600"}`}>
                    {f.status === "running" ? <Spinner className="h-3.5 w-3.5" /> : ICON[f.status] ?? "·"}
                  </span>
                  <span className="flex-1 truncate font-medium text-slate-800">{f.name}</span>
                  <span className="text-xs text-slate-400">{f.steps.filter((s) => s.status !== "running").length} steps</span>
                </button>
                {expanded && (
                  <ol className="mb-2 ml-7 space-y-0.5 border-l border-slate-100 pl-3 font-mono text-[12px]">
                    {f.steps.map((s, i) => (
                      <li key={i} style={{ paddingLeft: s.depth * 14 }} className="flex gap-2">
                        <span className={`w-3 shrink-0 text-center ${ICON_STYLE[s.status] ?? "text-indigo-500"}`}>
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
      {mobile && (
        <div className="shrink-0 border-t border-slate-100 p-3 md:w-[280px] md:border-l md:border-t-0">
          <div className="mb-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>{run.device_name} {active ? "· live" : ""}</span>
            <button className="text-indigo-600 hover:underline" onClick={() => setScreenOn((v) => !v)}>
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
function RunList({ runs, onShow, shownId }: { runs: Run[]; onShow: (id: number) => void; shownId?: number }) {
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
                className={`cursor-pointer hover:bg-slate-50 ${shownId === r.id ? "bg-indigo-50/50" : ""}`}
                onClick={() => {
                  onShow(r.id);
                  setOpen(open === r.id ? null : r.id);
                }}
              >
                <td className="px-3 py-2 font-mono text-xs">#{r.id}{r.source === "s8_run" && <span className="ml-1 text-slate-400">step 8</span>}</td>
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
                      <a className="text-indigo-600 hover:underline" href={`/api/runs/${r.id}/files/evidence.html`} target="_blank" rel="noreferrer">evidence.html</a>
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
  if (!run) return <Spinner />;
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
