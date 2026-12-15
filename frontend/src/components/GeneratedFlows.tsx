import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type CaseIds, type GenFlow, type GenState, type Generated, type Platform } from "../api/client";
import { ErrorNote, Spinner, timeAgo } from "./ui";

const PLATFORM_LABEL: Record<Platform, string> = { ios: "iOS", android: "Android", web: "Web" };
const STATE_STYLE: Record<GenState, string> = {
  drafting: "bg-slate-100 text-slate-600",
  ready: "bg-sky-50 text-sky-700",
  running: "bg-brand-50 text-brand-700",
  fixing: "bg-amber-50 text-amber-800",
  passed: "bg-emerald-50 text-emerald-700",
  blocked: "bg-red-50 text-red-700",
};
const CAUSE_LABEL: Record<string, string> = {
  missing_id: "no ID in the app",
  app_bug: "app bug",
  test_data: "test data",
  environment: "environment",
  lint: "lint",
  admin_setup: "admin setup failed",
};

export function StateChip({ state }: { state: GenState }) {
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
      <ReviewCard jobId={jobId} gen={gen} busy={stepsBusy} onOpen={setOpen} />
      <div className="card overflow-x-auto">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
          <div>
            <h3 className="text-sm font-semibold">
              Flows Test Pilot wrote {gen.flows.length > 0 && <span className="font-normal text-slate-500">· {nPass} of {gen.flows.length} passed</span>}
            </h3>
            <p className="text-xs text-slate-500">
              {picked} of {gen.candidates.length} automated (auto_e2e) cases picked
              {!gen.custom_selection && ` (default: ${gen.defaults.priorities.join(", ")}, ${gen.defaults.max_cases > 0 ? `up to ${gen.defaults.max_cases}` : "all of them"})`}
              {m && m.first_run_pass_rate_pct !== null && ` · first-run pass rate ${m.first_run_pass_rate_pct}% · ${m.fix_attempts} fix${m.fix_attempts === 1 ? "" : "es"}`}
            </p>
          </div>
          <button className="btn-secondary py-1.5 text-xs" onClick={() => setPicking(true)}>Pick cases</button>
        </div>
        {gen.flows.length === 0 ? (
          <p className="px-4 py-6 text-sm text-slate-500">
            No flows yet. Step 6 writes one flow per picked case after the plan is approved; step 7 then runs them as a suite, one run per feature group, and fixes only what fails.
          </p>
        ) : (
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead className="bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-3 py-2">Case</th>
                <th className="px-3 py-2">State</th>
                <th className="px-3 py-2">Semantics IDs</th>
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
                    {reviewable(f) && (
                      <span className={`mt-0.5 block text-[11px] ${f.approved_at ? "text-emerald-700" : "text-amber-700"}`}>
                        {f.approved_at ? "✓ approved" : "needs your review"}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2"><IdsChip ids={f.ids} unknown={f.unknown_ids} /></td>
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

/** A written flow a person can approve (not still being written, and not stopped by lint or a missing ID). */
function reviewable(f: GenFlow): boolean {
  return f.state !== "drafting" && !(f.state === "blocked" && (f.blocked_reason === "lint" || f.blocked_reason === "missing_id"));
}

/** Whether the app has every semantics ID the case needs (step 5's element list) and the YAML uses. */
function IdsChip({ ids, unknown = [] }: { ids: CaseIds | null; unknown?: string[] }) {
  if (unknown.length)
    return (
      <span className="text-xs text-red-700" title={unknown.join("\n")}>
        ✗ YAML uses {unknown.length} ID{unknown.length === 1 ? "" : "s"} the app doesn't have: {unknown.slice(0, 2).join(", ")}{unknown.length > 2 ? "…" : ""}
      </span>
    );
  if (!ids) return <span className="text-xs text-slate-400">no element list</span>;
  if (ids.missing.length)
    return (
      <span className="text-xs text-red-700" title={ids.missing.map((m) => `${m.screen}: ${m.element} (suggested ${m.suggested})`).join("\n")}>
        ✗ {ids.missing.length} missing: {ids.missing.map((m) => m.element).join(", ")}
      </span>
    );
  return <span className="text-xs text-emerald-700" title={ids.ok.join("\n")}>✓ all {ids.ok.length} in the app</span>;
}

// ---------------------------------------------------------------- review before step 7
function ReviewCard({ jobId, gen, busy, onOpen }: { jobId: string; gen: Generated; busy: boolean; onOpen: (id: number) => void }) {
  const qc = useQueryClient();
  const waiting = gen.flows.filter((f) => reviewable(f) && !f.approved_at && f.state !== "passed");
  const pending = waiting.filter((f) => !f.unknown_ids.length && !f.missing_steps?.length);
  const madeUp = waiting.filter((f) => f.unknown_ids.length);
  const gaps = waiting.filter((f) => !f.unknown_ids.length && f.missing_steps?.length);
  const noIds = gen.flows.filter((f) => f.state === "blocked" && f.blocked_reason === "missing_id");
  const [skip, setSkip] = useState<Set<string>>(new Set());
  const approve = useMutation({
    mutationFn: () => api.approveFlows(jobId, pending.filter((f) => !skip.has(f.tc_id)).map((f) => f.tc_id)),
    onSuccess: () => {
      setSkip(new Set());
      qc.invalidateQueries({ queryKey: ["generated", jobId] });
      qc.invalidateQueries({ queryKey: ["job", jobId] });
    },
  });
  if (!gen.review.required || (!waiting.length && !noIds.length)) return null;
  const stepsWord = (s: number[]) => `step${s.length === 1 ? "" : "s"} ${s.join(", ")}`;
  const n = pending.length - skip.size;
  const toggle = (t: string) => setSkip((s) => {
    const next = new Set(s);
    if (next.has(t)) next.delete(t);
    else next.add(t);
    return next;
  });

  return (
    <div className={`card overflow-hidden ${gen.review.waiting ? "ring-2 ring-amber-300" : ""}`}>
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-4 py-2.5">
        <div className="min-w-0">
          <h3 className="text-sm font-semibold">
            Review the flows before step 7 runs them
            {gen.review.waiting && <span className="ml-2 rounded-full bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-800">step 7 is waiting for you</span>}
          </h3>
          <p className="text-xs text-slate-500">
            Open each flow to read its YAML. Every ID in an approved flow is one the app has. Unticked flows are taken out of the pick.
          </p>
        </div>
        {pending.length > 0 && (
          <button className="btn-primary py-1.5 text-xs" disabled={!n || busy || approve.isPending} onClick={() => approve.mutate()}
            title={busy ? "The job is running" : ""}>
            {approve.isPending ? "Approving…" : `Approve ${n} flow${n === 1 ? "" : "s"}${gen.review.waiting ? " and run step 7" : ""}`}
          </button>
        )}
      </div>
      <ErrorNote error={approve.error} />
      {pending.length > 0 && (
        <ul className="max-h-80 divide-y divide-slate-100 overflow-y-auto text-sm">
          {pending.map((f) => (
            <li key={f.id} className="flex items-center gap-3 px-4 py-2">
              <input type="checkbox" checked={!skip.has(f.tc_id)} onChange={() => toggle(f.tc_id)} />
              <span className="min-w-0 flex-1 truncate">
                <span className="mr-2 font-mono text-xs text-brand-600">{f.tc_id}</span>
                <span className="text-slate-800">{f.title}</span>
                <span className="mr-2 text-xs text-slate-400"> · {f.priority}</span>
              </span>
              <IdsChip ids={f.ids} />
              <button className="text-xs text-brand-600 hover:underline" onClick={() => onOpen(f.id)}>View YAML</button>
            </li>
          ))}
        </ul>
      )}
      {madeUp.length > 0 && (
        <div className="border-t border-slate-100 bg-red-50/40 px-4 py-2.5">
          <p className="text-xs font-medium text-red-800">
            {madeUp.length} flow{madeUp.length === 1 ? "" : "s"} can't be approved: the YAML uses semantics IDs the app doesn't have.
            Retry step 6 to rewrite them with the app's IDs.
          </p>
          <ul className="mt-1.5 max-h-48 space-y-1 overflow-y-auto text-xs">
            {madeUp.map((f) => (
              <li key={f.id} className="flex gap-2">
                <span className="min-w-0 flex-1 truncate">
                  <span className="mr-2 font-mono text-brand-600">{f.tc_id}</span>
                  <span className="text-slate-700">{f.title}</span>
                  <span className="font-mono text-red-700"> · {f.unknown_ids.join(", ")}</span>
                </span>
                <button className="shrink-0 text-brand-600 hover:underline" onClick={() => onOpen(f.id)}>View YAML</button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {gaps.length > 0 && (
        <div className="border-t border-slate-100 bg-red-50/40 px-4 py-2.5">
          <p className="text-xs font-medium text-red-800">
            {gaps.length} flow{gaps.length === 1 ? "" : "s"} can't be approved: {gaps.length === 1 ? "it leaves" : "they leave"} out steps of the test case.
            Write flows again (step 6 rewrites them), or untick the case.
          </p>
          <ul className="mt-1.5 max-h-48 space-y-1 overflow-y-auto text-xs">
            {gaps.map((f) => (
              <li key={f.id} className="flex gap-2">
                <span className="min-w-0 flex-1 truncate">
                  <span className="mr-2 font-mono text-brand-600">{f.tc_id}</span>
                  <span className="text-slate-700">{f.title}</span>
                  <span className="text-red-700"> · leaves out {stepsWord(f.missing_steps)}</span>
                </span>
                <button className="shrink-0 text-brand-600 hover:underline" onClick={() => onOpen(f.id)}>View YAML</button>
              </li>
            ))}
          </ul>
        </div>
      )}
      {noIds.length > 0 && (
        <div className="border-t border-slate-100 bg-red-50/40 px-4 py-2.5">
          <p className="text-xs font-medium text-red-800">
            {noIds.length} case{noIds.length === 1 ? "" : "s"} got no flow: the app has no semantics ID for an element they need.
            Add the IDs in the app (Download IDs patch above) or upload an updated ID list, then retry step 5.
          </p>
          <ul className="mt-1.5 max-h-48 space-y-1 overflow-y-auto text-xs">
            {noIds.map((f) => (
              <li key={f.id}>
                <span className="mr-2 font-mono text-brand-600">{f.tc_id}</span>
                <span className="text-slate-700">{f.title}</span>
                <span className="text-red-700"> · needs: {(f.ids?.missing ?? []).map((m) => `${m.element} (${m.screen})`).join(", ") || f.last_error}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function PlatformCell({ flow, p }: { flow: GenFlow; p: Platform }) {
  const r = flow.platform_results[p];
  if (!flow.platforms.includes(p)) return <span className="text-slate-300">n/a</span>;
  if (!r) return <span className="text-slate-300">–</span>;
  if (r.status === "passed") return <span className="text-emerald-600">✓ {r.passes ?? ""}×</span>;
  return <span className="text-red-600" title={r.reason}>✗ {CAUSE_LABEL[r.cause ?? ""] ?? r.cause}</span>;
}

// ---------------------------------------------------------------- step 5
export function IdsCard({ jobId }: { jobId: string }) {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["ids", jobId], queryFn: () => api.ids(jobId) });
  const [show, setShow] = useState(false);
  const [editing, setEditing] = useState(false);
  const [path, setPath] = useState("");
  const [format, setFormat] = useState(false);
  useEffect(() => setPath(data?.code_path ?? ""), [data?.code_path]);
  const upload = useMutation({
    mutationFn: (f: File) => api.uploadIds(jobId, f),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["ids", jobId] }),
  });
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
              <button className="text-brand-600 hover:underline" onClick={() => setEditing(true)}>change</button>
              {data.code_path_from === "config" && " (from config.toml)"} · used the next time step 5 runs
            </p>
          )}
          <ErrorNote error={save.error} />
          <p className="text-xs text-slate-500">
            {data.sources.total} semantics IDs the app has:{" "}
            {data.sources.repo_found ? `${data.sources.code} from its code` : <span className="text-amber-700">app code not on this Mac</span>}
            {data.sources.uploaded_file && ` · ${data.sources.uploaded} from ${data.sources.uploaded_file}`}
            . Flows may use only these.
          </p>
          <ErrorNote error={upload.error} />
          {upload.data && <p className="text-xs text-emerald-700">Uploaded {upload.data.uploaded} IDs. Retry step 5 to match the cases against them.</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <label className="btn-secondary cursor-pointer py-1.5 text-xs" title="CSV, JSON or TXT. See Format.">
            {upload.isPending ? "Uploading…" : data.sources.uploaded_file ? "Replace ID list" : "Upload ID list"}
            <input type="file" accept=".csv,.json,.txt" className="hidden" disabled={upload.isPending}
              onChange={(e) => { const f = e.target.files?.[0]; if (f) upload.mutate(f); e.target.value = ""; }} />
          </label>
          <button className="btn-secondary py-1.5 text-xs" onClick={() => setFormat((v) => !v)}>Format</button>
          {data.has_patch && <a className="btn-secondary py-1.5 text-xs" href={api.idPatchUrl(jobId)}>Download IDs patch</a>}
          {n > 0 && <button className="btn-secondary py-1.5 text-xs" onClick={() => setShow((s) => !s)}>{show ? "Hide" : "Show"} list</button>}
        </div>
      </div>
      {format && <IdListFormat />}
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

function IdListFormat() {
  return (
    <div className="space-y-2 border-t border-slate-100 bg-slate-50 px-4 py-3 text-xs text-slate-600">
      <p>
        Upload the app's semantics IDs when the app code isn't on this Mac (or to add IDs the code search misses). One row per ID, as
        written in <span className="font-mono">Semantics(identifier: ...)</span>. For repeated rows, write the pattern with{" "}
        <span className="font-mono">{"{name}"}</span> for the changing part. Screen and element are optional; they help match cases.
      </p>
      <p className="font-medium text-slate-700">CSV (recommended)</p>
      <pre className="overflow-x-auto rounded bg-white p-2 font-mono text-[11px]">{`semantics_id,screen,element
commwiz_share_recipient_continue,Confirm Recipient,Continue button
commwiz_share_recent_recipient_{index},Select Recipient,Recent recipient row`}</pre>
      <p className="font-medium text-slate-700">JSON, or plain text with one ID per line</p>
      <pre className="overflow-x-auto rounded bg-white p-2 font-mono text-[11px]">{`[{"semantics_id": "commwiz_share_recipient_continue", "screen": "Confirm Recipient", "element": "Continue button"}]`}</pre>
      <a className="text-brand-600 hover:underline" href={api.idTemplateUrl}>Download a CSV template</a>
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
                      <span className={r.status === "passed" ? "text-emerald-600" : r.status === "running" ? "text-brand-600" : "text-red-600"}>
                        {r.status === "passed" ? "✓" : r.status === "running" ? "…" : "✗"}
                      </span>
                      <span className="text-slate-700">Run {r.id} · {PLATFORM_LABEL[r.platform]} · {r.source === "s7_suite" || r.source === "s8_run" ? "suite run" : r.source === "s7_verify" ? "re-run on its own" : "manual"}</span>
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
          Read-only in v1. Passed flows are committed to the testpilot/ branch in step 8 (Report).
        </p>
      </aside>
    </div>
  );
}

// ---------------------------------------------------------------- which cases get flows
export function CasePicker({ jobId, busy, onClose }: { jobId: string; busy: boolean; onClose: () => void }) {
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
