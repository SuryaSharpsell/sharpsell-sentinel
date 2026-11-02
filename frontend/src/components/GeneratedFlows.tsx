import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type GenFlow, type GenState, type Platform } from "../api/client";
import { ErrorNote, Spinner, timeAgo } from "./ui";

const PLATFORM_LABEL: Record<Platform, string> = { ios: "iOS", android: "Android", web: "Web" };
const STATE_STYLE: Record<GenState, string> = {
  drafting: "bg-slate-100 text-slate-600",
  ready: "bg-sky-50 text-sky-700",
  running: "bg-indigo-50 text-indigo-700",
  fixing: "bg-amber-50 text-amber-800",
  passed: "bg-emerald-50 text-emerald-700",
  blocked: "bg-red-50 text-red-700",
};
const CAUSE_LABEL: Record<string, string> = {
  missing_id: "missing ID",
  app_bug: "app bug",
  test_data: "test data",
  environment: "environment",
  lint: "lint",
};

function StateChip({ state }: { state: GenState }) {
  return (
    <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${STATE_STYLE[state]}`}>
      {(state === "running" || state === "fixing" || state === "drafting") && <Spinner className="h-3 w-3" />}
      {state}
    </span>
  );
}

/** Steps 5-7 on the Flows tab: element IDs, the flows Test Pilot wrote, and which cases get flows. */
export function GeneratedFlows({ jobId, stepsBusy }: { jobId: string; stepsBusy: boolean }) {
  const { data: gen, error } = useQuery({ queryKey: ["generated", jobId], queryFn: () => api.generated(jobId) });
  const [open, setOpen] = useState<number | null>(null);
  const [picking, setPicking] = useState(false);
  if (error) return <ErrorNote error={error} />;
  if (!gen) return null;
  if (!gen.candidates.length && !gen.flows.length) return null;
  const m = gen.metrics;
  const nPass = gen.flows.filter((f) => f.state === "passed").length;
  const picked = gen.candidates.filter((c) => c.selected).length;

  return (
    <div className="space-y-5">
      <IdsCard jobId={jobId} />
      <div className="card overflow-x-auto">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
          <div>
            <h3 className="text-sm font-semibold">
              Flows Test Pilot wrote {gen.flows.length > 0 && <span className="font-normal text-slate-500">· {nPass} of {gen.flows.length} passed</span>}
            </h3>
            <p className="text-xs text-slate-500">
              {picked} of {gen.candidates.length} automated (auto_e2e) cases picked
              {!gen.custom_selection && ` (default: ${gen.defaults.priorities.join(", ")}, up to ${gen.defaults.max_cases})`}
              {m && m.first_run_pass_rate_pct !== null && ` · first-run pass rate ${m.first_run_pass_rate_pct}% · ${m.fix_attempts} fix${m.fix_attempts === 1 ? "" : "es"}`}
            </p>
          </div>
          <button className="btn-secondary py-1.5 text-xs" onClick={() => setPicking(true)}>Pick cases</button>
        </div>
        {gen.flows.length === 0 ? (
          <p className="px-4 py-6 text-sm text-slate-500">
            No flows yet. Step 6 writes one flow per picked case after the plan is approved; step 7 then runs each one until it passes{" "}
            {gen.defaults.passes} times in a row.
          </p>
        ) : (
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2">Case</th>
                <th className="px-3 py-2">State</th>
                {(["ios", "android", "web"] as Platform[]).map((p) => <th key={p} className="px-3 py-2">{PLATFORM_LABEL[p]}</th>)}
                <th className="px-3 py-2">Fixes</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {gen.flows.map((f) => (
                <tr key={f.id} className="cursor-pointer align-top hover:bg-slate-50" onClick={() => setOpen(f.id)}>
                  <td className="px-3 py-2">
                    <span className="block text-slate-800"><span className="font-mono text-xs text-slate-500">{f.tc_id}</span> {f.title}</span>
                    <span className="font-mono text-[11px] text-slate-400">{f.path}</span>
                  </td>
                  <td className="px-3 py-2">
                    <StateChip state={f.state} />
                    {f.state === "blocked" && f.blocked_reason && <span className="ml-1.5 text-xs text-red-700">{CAUSE_LABEL[f.blocked_reason] ?? f.blocked_reason}</span>}
                  </td>
                  {(["ios", "android", "web"] as Platform[]).map((p) => <td key={p} className="px-3 py-2 text-xs"><PlatformCell flow={f} p={p} /></td>)}
                  <td className="px-3 py-2 text-xs text-slate-600">{f.attempts || "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      {open !== null && <FlowPanel flowId={open} onClose={() => setOpen(null)} />}
      {picking && <CasePicker jobId={jobId} busy={stepsBusy} onClose={() => setPicking(false)} />}
    </div>
  );
}

function PlatformCell({ flow, p }: { flow: GenFlow; p: Platform }) {
  const r = flow.platform_results[p];
  if (!flow.platforms.includes(p)) return <span className="text-slate-300">n/a</span>;
  if (!r) return <span className="text-slate-300">–</span>;
  if (r.status === "passed") return <span className="text-emerald-600">✓ {r.passes ?? ""}×</span>;
  return <span className="text-red-600" title={r.reason}>✗ {CAUSE_LABEL[r.cause ?? ""] ?? r.cause}</span>;
}

// ---------------------------------------------------------------- step 5
function IdsCard({ jobId }: { jobId: string }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["ids", jobId], queryFn: () => api.ids(jobId) });
  const [show, setShow] = useState(false);
  const [editing, setEditing] = useState(false);
  const [path, setPath] = useState("");
  useEffect(() => setPath(data?.code_path ?? ""), [data?.code_path]);
  const save = useMutation({
    mutationFn: () => api.setCodePath(jobId, path),
    onSuccess: () => {
      setEditing(false);
      qc.invalidateQueries({ queryKey: ["ids", jobId] });
    },
  });
  if (!data) return null;
  const n = data.elements.length;
  return (
    <div className="card">
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">
            Element IDs{" "}
            {n > 0 && (
              <span className="font-normal text-slate-500">
                · {n} elements · <span className={data.missing ? "text-amber-700" : ""}>{data.missing} missing in the app</span>
                {data.unused > 0 && <> · <span className="text-amber-700">{data.unused} defined but unused</span></>}
              </span>
            )}
          </h3>
          {editing ? (
            <form className="mt-1 flex gap-2" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
              <input className="input py-1 font-mono text-xs" value={path} onChange={(e) => setPath(e.target.value)} placeholder="folder in the app repo, e.g. sharpsell/lib/features/share" />
              <button className="btn-secondary py-1 text-xs" disabled={save.isPending}>Save</button>
            </form>
          ) : (
            <p className="text-xs text-slate-500">
              Code searched: <span className="font-mono">{data.code_path || "whole app repo"}</span>{" "}
              <button className="text-indigo-600 hover:underline" onClick={() => setEditing(true)}>change</button>
              {data.code_path_from === "config" && " (from config.toml)"} · used the next time step 5 runs
            </p>
          )}
          <ErrorNote error={save.error} />
        </div>
        <div className="flex gap-2">
          {data.has_patch && <a className="btn-secondary py-1.5 text-xs" href={api.idPatchUrl(jobId)}>Download IDs patch</a>}
          {n > 0 && <button className="btn-secondary py-1.5 text-xs" onClick={() => setShow((s) => !s)}>{show ? "Hide" : "Show"} list</button>}
        </div>
      </div>
      {n === 0 && <p className="border-t border-slate-100 px-4 py-3 text-sm text-slate-500">Step 5 lists the elements each automated case needs once the plan is approved.</p>}
      {show && (
        <div className="max-h-96 overflow-auto border-t border-slate-100">
          <table className="w-full text-left text-sm">
            <thead className="sticky top-0 bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2">Semantics ID</th>
                <th className="px-3 py-2">Element</th>
                <th className="px-3 py-2">In the app</th>
                <th className="px-3 py-2">Cases</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {data.elements.map((e) => (
                <tr key={e.semantics_id} className="align-top">
                  <td className="px-3 py-1.5 font-mono text-xs">{e.semantics_id}</td>
                  <td className="px-3 py-1.5 text-xs text-slate-700">{e.screen && <span className="text-slate-400">{e.screen} · </span>}{e.element}</td>
                  <td className="px-3 py-1.5 text-xs">
                    {e.exists_in_code ? (
                      <span className={e.used_in_code ? "text-emerald-700" : "text-amber-700"} title={e.code_path ?? ""}>
                        {e.used_in_code ? "✓ " : "defined, unused · "}<span className="font-mono text-[11px] text-slate-400">{e.code_path?.split("/").pop()}</span>
                      </span>
                    ) : (
                      <span className="text-amber-700">missing → <span className="font-mono">{e.proposed_constant}</span></span>
                    )}
                  </td>
                  <td className="px-3 py-1.5 font-mono text-[11px] text-slate-500">{e.test_cases.join(", ")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- one flow
function FlowPanel({ flowId, onClose }: { flowId: number; onClose: () => void }) {
  const { data: f } = useQuery({ queryKey: ["genflow", flowId], queryFn: () => api.generatedFlow(flowId) });
  const [tab, setTab] = useState<"flow" | "web">("flow");
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/20" onClick={onClose}>
      <aside className="flex h-full w-full max-w-[720px] flex-col bg-white shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <header className="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-3">
          <div className="min-w-0">
            <p className="text-sm font-semibold">{f ? <><span className="font-mono text-slate-500">{f.tc_id}</span> {f.title}</> : "Loading…"}</p>
            {f && <p className="mt-0.5 font-mono text-xs text-slate-400">{f.path} · updated {timeAgo(f.updated_at)}</p>}
          </div>
          <button className="text-slate-400 hover:text-slate-700" onClick={onClose} aria-label="Close">✕</button>
        </header>
        {!f ? <div className="flex flex-1 justify-center pt-16 text-slate-400"><Spinner className="h-6 w-6" /></div> : (
          <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
            <div className="flex flex-wrap items-center gap-3 text-sm">
              <StateChip state={f.state} />
              {(["ios", "android", "web"] as Platform[]).filter((p) => f.platform_results[p]).map((p) => (
                <span key={p} className="text-xs text-slate-600">{PLATFORM_LABEL[p]}: <PlatformCell flow={f} p={p} /></span>
              ))}
              {f.attempts > 0 && <span className="text-xs text-slate-500">{f.attempts} fix{f.attempts === 1 ? "" : "es"} by the AI</span>}
            </div>
            {f.last_error && (
              <div className="rounded-lg bg-red-50 px-3 py-2">
                <p className="text-xs font-medium text-red-800">{f.state === "blocked" ? `Blocked${f.blocked_reason ? ` (${CAUSE_LABEL[f.blocked_reason] ?? f.blocked_reason})` : ""}` : "Last error"}</p>
                <pre className="mt-1 whitespace-pre-wrap font-mono text-xs text-red-800">{f.last_error}</pre>
                {f.blocked_reason === "missing_id" && <p className="mt-1 text-xs text-red-800">Apply the IDs patch in the app, rebuild, then Retry step 7.</p>}
              </div>
            )}
            {f.lint.length > 0 && (
              <div>
                <p className="label">Lint</p>
                <ul className="space-y-0.5 text-xs">
                  {f.lint.map((i, n) => (
                    <li key={n} className={i.level === "error" ? "text-red-700" : "text-amber-700"}>
                      {i.level} · rule {i.rule}{i.line ? ` · line ${i.line}` : ""}: {i.message}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div>
              <div className="mb-1.5 flex gap-1 text-xs">
                <button className={`rounded px-2 py-1 ${tab === "flow" ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-600"}`} onClick={() => setTab("flow")}>Flow</button>
                {f.web_yaml && <button className={`rounded px-2 py-1 ${tab === "web" ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-600"}`} onClick={() => setTab("web")}>Web wrapper</button>}
              </div>
              <pre className="max-h-[50vh] overflow-auto rounded-lg bg-slate-50 p-3 font-mono text-[12px] leading-relaxed text-slate-800">
                {(tab === "web" ? f.web_yaml : f.yaml) ?? "Not written yet"}
              </pre>
            </div>
            {f.runs.length > 0 && (
              <div>
                <p className="label">Runs of this flow</p>
                <ul className="space-y-1 text-xs">
                  {f.runs.map((r) => (
                    <li key={r.id} className="flex gap-2">
                      <span className={r.status === "passed" ? "text-emerald-600" : r.status === "running" ? "text-indigo-600" : "text-red-600"}>
                        {r.status === "passed" ? "✓" : r.status === "running" ? "…" : "✗"}
                      </span>
                      <span className="text-slate-700">Run {r.id} · {PLATFORM_LABEL[r.platform]} · {r.source === "s7_verify" ? "step 7" : r.source === "s8_run" ? "step 8" : "manual"}</span>
                      {r.started_at && <span className="text-slate-400">{timeAgo(r.started_at)}</span>}
                    </li>
                  ))}
                </ul>
                <p className="mt-1 text-xs text-slate-400">Each run's steps, screenshots and evidence are in the run list above.</p>
              </div>
            )}
          </div>
        )}
        <p className="border-t border-slate-100 px-5 py-2 text-xs text-slate-500">
          Read-only in v1. Passed flows are committed to the testpilot/ branch in step 9.
        </p>
      </aside>
    </div>
  );
}

// ---------------------------------------------------------------- which cases get flows
function CasePicker({ jobId, busy, onClose }: { jobId: string; busy: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { data: gen } = useQuery({ queryKey: ["generated", jobId], queryFn: () => api.generated(jobId) });
  const [sel, setSel] = useState<Set<string> | null>(null);
  const chosen = useMemo(() => sel ?? new Set(gen?.candidates.filter((c) => c.selected).map((c) => c.tc_id)), [sel, gen]);
  const save = useMutation({
    mutationFn: (write: boolean) => api.setSelection(jobId, [...chosen], write),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["generated", jobId] });
      qc.invalidateQueries({ queryKey: ["job", jobId] });
      onClose();
    },
  });
  const toggle = (id: string) => setSel(() => {
    const n = new Set(chosen);
    if (n.has(id)) n.delete(id);
    else n.add(id);
    return n;
  });
  const byPriority = (p: string) => setSel(new Set(gen!.candidates.filter((c) => c.priority === p).map((c) => c.tc_id)));
  if (!gen) return null;
  const priorities = [...new Set(gen.candidates.map((c) => c.priority))];
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/20" onClick={onClose}>
      <aside className="flex h-full w-full max-w-[560px] flex-col bg-white shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <header className="border-b border-slate-100 px-5 py-3">
          <div className="flex items-center justify-between">
            <p className="text-sm font-semibold">Which cases get Maestro flows</p>
            <button className="text-slate-400 hover:text-slate-700" onClick={onClose} aria-label="Close">✕</button>
          </div>
          <p className="mt-1 text-xs text-slate-500">
            Each picked case gets one flow (AI-written, about a minute) and at least {gen.defaults.passes} runs per platform in step 7. Start small.
          </p>
          <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
            {priorities.map((p) => <button key={p} className="rounded bg-slate-100 px-2 py-1 text-slate-700 hover:bg-slate-200" onClick={() => byPriority(p)}>Only {p}</button>)}
            <button className="rounded bg-slate-100 px-2 py-1 text-slate-700 hover:bg-slate-200" onClick={() => setSel(new Set())}>None</button>
          </div>
        </header>
        <ul className="flex-1 divide-y divide-slate-100 overflow-y-auto">
          {gen.candidates.map((c) => (
            <li key={c.tc_id}>
              <label className="flex cursor-pointer items-start gap-2.5 px-5 py-2 text-sm hover:bg-slate-50">
                <input type="checkbox" className="mt-1" checked={chosen.has(c.tc_id)} onChange={() => toggle(c.tc_id)} />
                <span className="min-w-0 flex-1">
                  <span className="text-slate-800"><span className="font-mono text-xs text-slate-500">{c.tc_id}</span> {c.title}</span>
                  <span className="block text-xs text-slate-400">{c.priority} · {c.platforms.join(", ")}</span>
                </span>
                {c.state && <StateChip state={c.state} />}
              </label>
            </li>
          ))}
        </ul>
        <footer className="space-y-2 border-t border-slate-100 px-5 py-3">
          <ErrorNote error={save.error} />
          <div className="flex items-center justify-between gap-2">
            <span className="text-xs text-slate-500">{chosen.size} picked</span>
            <div className="flex gap-2">
              <button className="btn-secondary" disabled={save.isPending} onClick={() => save.mutate(false)}>Save pick</button>
              <button className="btn-primary" disabled={save.isPending || busy || !chosen.size || !gen.plan_approved}
                title={!gen.plan_approved ? "Approve the test plan first" : busy ? "The job is running" : ""}
                onClick={() => save.mutate(true)}>
                {save.isPending && <Spinner />} Write flows ({chosen.size})
              </button>
            </div>
          </div>
          <p className="text-xs text-slate-400">
            {gen.plan_approved
              ? '"Write flows" restarts the job at step 6. Flows already written are kept; only new or unfinished ones are written.'
              : "Save the pick now; steps 5-7 use it once you approve the test plan."}
          </p>
        </footer>
      </aside>
    </div>
  );
}
