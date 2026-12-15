import { useEffect, useState, type ReactNode } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, type CaseFields, type Requirement, type TestCase } from "../api/client";
import { EMPTY_CASE, FIELD_LABEL, PLATFORM_LABEL, PLATFORMS, PRIORITIES, PriorityBadge, TYPE_HELP, TYPE_LABEL, TYPES, TypeBadge, isManual } from "./caseMeta";
import { ErrorNote } from "./ui";

type Draft = CaseFields & { stepsText: string };

const toDraft = (c: CaseFields): Draft => ({ ...c, stepsText: c.steps.join("\n") });

/** Side panel for one test case: details, and an edit form when the version can be edited. */
export function CasePanel({
  jobId,
  testCase,
  editable,
  lockNote,
  requirements,
  groups,
  onClose,
  onSaved,
  onOpenFlow,
}: {
  jobId: string;
  testCase: TestCase | null; // null = new case
  editable: boolean;
  lockNote?: string;
  requirements: Requirement[];
  groups?: string[];
  onClose: () => void;
  onSaved: (c: TestCase | null, message: string) => void;
  onOpenFlow?: (path: string) => void; // opens the case's flow on the Flows tab
}) {
  const isNew = testCase === null;
  const [editing, setEditing] = useState(isNew);
  const [draft, setDraft] = useState<Draft>(toDraft(testCase ?? EMPTY_CASE));
  useEffect(() => {
    setDraft(toDraft(testCase ?? EMPTY_CASE));
    setEditing(testCase === null);
  }, [testCase]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const save = useMutation({
    mutationFn: async () => {
      const { stepsText, ...fields } = draft;
      const body: Partial<CaseFields> = {};
      const base = testCase ?? EMPTY_CASE;
      const steps = stepsText.split("\n").map((s) => s.trim()).filter(Boolean);
      for (const k of Object.keys(fields) as (keyof CaseFields)[]) {
        if (JSON.stringify(fields[k]) !== JSON.stringify(base[k])) (body as Record<string, unknown>)[k] = fields[k];
      }
      if (JSON.stringify(steps) !== JSON.stringify(base.steps)) body.steps = steps;
      if (isNew) return api.addCase(jobId, { ...body, title: draft.title });
      if (!Object.keys(body).length) return testCase;
      return api.editCase(testCase.id, body);
    },
    onSuccess: (c) => {
      setEditing(false);
      onSaved(c, isNew ? `${c.tc_id} added` : `${c.tc_id} saved`);
    },
  });
  const remove = useMutation({
    mutationFn: () => api.deleteCase(testCase!.id),
    onSuccess: (r) => onSaved(null, `${testCase!.tc_id} deleted (v${r.version})`),
  });

  const set = <K extends keyof Draft>(k: K, v: Draft[K]) => setDraft((d) => ({ ...d, [k]: v }));
  const toggle = (k: "requirement_ids" | "platforms", v: string) =>
    setDraft((d) => ({ ...d, [k]: d[k].includes(v) ? d[k].filter((x) => x !== v) : [...d[k], v] }));
  const manual = isManual(draft.type);

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-slate-900/20" onClick={onClose}>
      <aside
        className="flex h-full w-full max-w-[560px] flex-col border-l border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
        aria-label="Test case"
      >
        <header className="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <div className="min-w-0">
            <p className="font-mono text-xs text-brand-700">
              {isNew ? "New case" : testCase.tc_id}
              {testCase?.source_tc_id && testCase.source_tc_id !== testCase.tc_id && (
                <span className="ml-2 text-slate-400">from uploaded {testCase.source_tc_id}</span>
              )}
            </p>
            <h2 className="mt-0.5 text-base font-semibold leading-snug text-slate-900">{isNew ? "Add a test case" : testCase.title}</h2>
            {!isNew && (
              <div className="mt-1.5 flex flex-wrap items-center gap-2">
                <PriorityBadge priority={testCase.priority} />
                <TypeBadge type={testCase.type} />
              </div>
            )}
          </div>
          <button className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700" onClick={onClose} aria-label="Close">
            <svg viewBox="0 0 20 20" className="h-5 w-5" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M5 5l10 10M15 5L5 15" strokeLinecap="round" />
            </svg>
          </button>
        </header>

        <div className="flex-1 overflow-y-auto px-5 py-4">
          {editing ? (
            <div className="space-y-4">
              {lockNote && <p className="rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">{lockNote}</p>}
              <Field label="Title">
                <input className="input" value={draft.title} onChange={(e) => set("title", e.target.value)} autoFocus />
              </Field>
              <Field label="Feature group" hint="Its folder in the shared Maestro suite, e.g. Share flow. Pick one in use or type a new one.">
                <input className="input" list="feature-groups" value={draft.group} onChange={(e) => set("group", e.target.value)} />
                <datalist id="feature-groups">{(groups ?? []).map((g) => <option key={g} value={g} />)}</datalist>
              </Field>
              <div className="grid grid-cols-[110px_1fr] gap-3">
                <Field label="Priority">
                  <select className="input" value={draft.priority} onChange={(e) => set("priority", e.target.value)}>
                    {PRIORITIES.map((p) => (
                      <option key={p}>{p}</option>
                    ))}
                  </select>
                </Field>
                <Field label="Type">
                  <select className="input" value={draft.type} onChange={(e) => set("type", e.target.value as Draft["type"])}>
                    {!draft.type && <option value="">Not set</option>}
                    {TYPES.map((t) => (
                      <option key={t} value={t}>
                        {TYPE_LABEL[t]}
                      </option>
                    ))}
                  </select>
                </Field>
              </div>
              {draft.type && <p className="-mt-2 text-xs text-slate-500">{TYPE_HELP[draft.type]}</p>}
              <Field label="Reason" hint="Which rubric rule decided the type">
                <textarea className="input" rows={2} value={draft.reason} onChange={(e) => set("reason", e.target.value)} />
              </Field>
              <Field label="Requirements">
                <div className="flex max-h-36 flex-wrap gap-1.5 overflow-y-auto">
                  {requirements.map((r) => (
                    <button
                      type="button"
                      key={r.req_id}
                      title={r.title}
                      onClick={() => toggle("requirement_ids", r.req_id)}
                      className={`rounded-md px-2 py-1 font-mono text-xs ring-1 ring-inset ${
                        draft.requirement_ids.includes(r.req_id)
                          ? "bg-brand-600 text-white ring-brand-600"
                          : "bg-white text-slate-600 ring-slate-300 hover:ring-brand-400"
                      }`}
                    >
                      {r.req_id}
                    </button>
                  ))}
                  {draft.requirement_ids
                    .filter((id) => !requirements.some((r) => r.req_id === id))
                    .map((id) => (
                      <span key={id} className="rounded-md bg-slate-100 px-2 py-1 font-mono text-xs text-slate-500" title="Not a requirement of this job">
                        {id}
                      </span>
                    ))}
                </div>
              </Field>
              <Field label="Platforms">
                <div className="flex gap-4">
                  {PLATFORMS.map((p) => (
                    <label key={p} className="flex items-center gap-1.5 text-sm text-slate-700">
                      <input type="checkbox" checked={draft.platforms.includes(p)} onChange={() => toggle("platforms", p)} />
                      {PLATFORM_LABEL[p]}
                    </label>
                  ))}
                </div>
              </Field>
              <Field label="Preconditions">
                <textarea className="input" rows={2} value={draft.preconditions} onChange={(e) => set("preconditions", e.target.value)} />
              </Field>
              <Field label="Steps" hint="One step per line">
                <textarea className="input font-mono text-[13px]" rows={6} value={draft.stepsText} onChange={(e) => set("stepsText", e.target.value)} />
              </Field>
              <Field label="Expected result">
                <textarea className="input" rows={2} value={draft.expected} onChange={(e) => set("expected", e.target.value)} />
              </Field>
              <Field label="Test data">
                <textarea className="input" rows={2} value={draft.test_data} onChange={(e) => set("test_data", e.target.value)} />
              </Field>
              <Field label="Fixtures" hint="Setup the UI can't do: seeded data, feature flags, OTP bypass">
                <input className="input" value={draft.fixtures} onChange={(e) => set("fixtures", e.target.value)} />
              </Field>
              <Field label="Path to automation" hint={manual ? "Required for manual cases: what would make this automatable" : "For manual cases"}>
                <input
                  className={`input ${manual && !draft.automation_path.trim() ? "border-amber-400" : ""}`}
                  value={draft.automation_path}
                  onChange={(e) => set("automation_path", e.target.value)}
                />
              </Field>
              <Field label="Notes" hint={manual ? "Evidence to capture and device to use" : undefined}>
                <textarea className="input" rows={2} value={draft.notes} onChange={(e) => set("notes", e.target.value)} />
              </Field>
              <ErrorNote error={save.error} />
            </div>
          ) : (
            testCase && <Details c={testCase} jobId={jobId} onOpenFlow={onOpenFlow} />
          )}
        </div>

        <footer className="flex items-center justify-between gap-2 border-t border-slate-100 px-5 py-3">
          {editing ? (
            <>
              <button
                className="btn-secondary"
                onClick={() => (isNew ? onClose() : (setDraft(toDraft(testCase)), setEditing(false)))}
              >
                Cancel
              </button>
              <button className="btn-primary" disabled={save.isPending || !draft.title.trim()} onClick={() => save.mutate()}>
                {isNew ? "Add case" : "Save"}
              </button>
            </>
          ) : (
            <>
              <div className="flex-1">
                <ErrorNote error={remove.error} />
                {!editable && <p className="text-xs text-slate-500">This is an older version. Pick the latest version to edit.</p>}
              </div>
              {editable && (
                <div className="flex gap-2">
                  <button
                    className="btn-danger"
                    disabled={remove.isPending}
                    onClick={() => confirm(`Delete ${testCase!.tc_id}?`) && remove.mutate()}
                  >
                    Delete
                  </button>
                  <button className="btn-primary" onClick={() => setEditing(true)}>
                    Edit
                  </button>
                </div>
              )}
            </>
          )}
        </footer>
      </aside>
    </div>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div>
      <label className="label">{label}</label>
      {children}
      {hint && <p className="hint">{hint}</p>}
    </div>
  );
}

function Details({ c, jobId, onOpenFlow }: { c: TestCase; jobId: string; onOpenFlow?: (path: string) => void }) {
  const manual = isManual(c.type);
  const row = (label: string, value: ReactNode, show = true) =>
    show && (
      <div>
        <dt className="text-xs font-medium uppercase tracking-wide text-slate-400">{label}</dt>
        <dd className="mt-1 whitespace-pre-wrap text-sm text-slate-800">{value}</dd>
      </div>
    );
  return (
    <dl className="space-y-4">
      <CaseFlow c={c} jobId={jobId} onOpenFlow={onOpenFlow} />
      {manual && (
        <div className="rounded-lg border border-amber-200 bg-amber-50 p-3">
          <p className="text-xs font-semibold uppercase tracking-wide text-amber-800">Why this is manual</p>
          <p className="mt-1 text-sm text-amber-900">{c.reason}</p>
          <p className="mt-2 text-xs font-semibold uppercase tracking-wide text-amber-800">Path to automation</p>
          <p className="mt-1 text-sm text-amber-900">{c.automation_path || "Not given"}</p>
        </div>
      )}
      {row(FIELD_LABEL.reason, c.reason, !manual && !!c.reason)}
      {row(FIELD_LABEL.requirement_ids, c.requirement_ids.join(", ") || "None")}
      {row(FIELD_LABEL.platforms, c.platforms.map((p) => PLATFORM_LABEL[p] ?? p).join(", ") || "None")}
      {row(FIELD_LABEL.preconditions, c.preconditions, !!c.preconditions)}
      {c.admin && (
        <div className={`rounded-lg border p-3 ${c.admin.problems.length ? "border-red-200 bg-red-50" : "border-slate-200 bg-slate-50"}`}>
          <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Admin settings before the run</p>
          {c.admin.settings && <p className="mt-1 break-words font-mono text-xs text-slate-800">{c.admin.settings}</p>}
          {c.admin.problems.map((p, i) => <p key={i} className="mt-1 text-sm text-red-800">{p}</p>)}
          {c.admin.problems.length > 0 && <p className="mt-1 text-xs text-red-700">Fix the Admin: lines in Preconditions, or this case can't run. The Admin settings panel on Run &amp; fix lists the actions.</p>}
        </div>
      )}
      {row(
        FIELD_LABEL.steps,
        <ol className="list-decimal space-y-1 pl-5">
          {c.steps.map((s, i) => (
            <li key={i}>{s}</li>
          ))}
        </ol>,
      )}
      {row(FIELD_LABEL.expected, c.expected || "–")}
      {row(FIELD_LABEL.test_data, c.test_data, !!c.test_data)}
      {row(FIELD_LABEL.fixtures, c.fixtures, !!c.fixtures)}
      {row(FIELD_LABEL.automation_path, c.automation_path, !manual && !!c.automation_path)}
      {row(manual ? "Evidence and device" : FIELD_LABEL.notes, c.notes, !!c.notes)}
    </dl>
  );
}

const FLOW_STATE: Record<string, string> = {
  drafting: "being written", ready: "written, waiting for review", running: "running", fixing: "being fixed by the AI",
  passed: "passed", failed: "failed", blocked: "blocked",
};

/** The Maestro flow that automates this case, and which of its steps the flow carries out. */
function CaseFlow({ c, jobId, onOpenFlow }: { c: TestCase; jobId: string; onOpenFlow?: (path: string) => void }) {
  const { data: gen } = useQuery({ queryKey: ["generated", jobId], queryFn: () => api.generated(jobId) });
  const flow = gen?.flows.find((f) => f.tc_id === c.tc_id);
  const { data: file } = useQuery({
    queryKey: ["suite-file", jobId, flow?.path], queryFn: () => api.suiteFile(jobId, flow!.path), enabled: !!flow?.path && flow.state !== "drafting",
  });
  if (!gen) return null;
  const cand = gen.candidates.find((x) => x.tc_id === c.tc_id);
  const box = (body: ReactNode, tone = "slate") => (
    <div className={`rounded-lg border p-3 ${tone === "red" ? "border-red-200 bg-red-50" : "border-slate-200 bg-slate-50"}`}>
      <p className="text-xs font-semibold uppercase tracking-wide text-slate-500">Maestro flow</p>
      <div className="mt-1 text-sm text-slate-800">{body}</div>
    </div>
  );
  if (!flow) {
    if (c.type !== "auto_e2e") return box(<span className="text-slate-600">None: only automated end-to-end cases get a Maestro flow.</span>);
    if (cand && !cand.selected) return box(<span className="text-slate-600">None yet: this case isn't picked for flows. Pick it with Pick cases on the Flows tab.</span>);
    return box(<span className="text-slate-600">Not written yet: step 6 writes it once the plan is approved.</span>);
  }
  const map = file?.map;
  const missing = map?.cases.filter((m) => !m.lines.length).map((m) => m.n) ?? [];
  const approved = !!flow.approved_at;
  return box(
    <>
      <button className="break-all text-left font-mono text-xs text-brand-600 hover:underline disabled:text-slate-700 disabled:no-underline"
        disabled={!onOpenFlow} onClick={() => onOpenFlow?.(flow.path)} title="Open on the Flows tab">
        {flow.path}
      </button>
      <p className="mt-1 text-xs text-slate-600">
        {flow.state === "blocked" && flow.blocked_reason === "missing_id" ? "Blocked: the app has no ID for an element this case needs" : FLOW_STATE[flow.state] ?? flow.state}
        {approved && <span className="text-emerald-700"> · approved</span>}
        {flow.web_path && <> · web version <span className="font-mono">{flow.web_path}</span></>}
      </p>
      {map?.by && (
        <p className={`mt-1 text-xs ${missing.length ? "text-red-700" : "text-emerald-700"}`}>
          {missing.length
            ? `Step${missing.length === 1 ? "" : "s"} ${missing.join(", ")} of ${c.steps.length} not in the flow`
            : `All ${c.steps.length} steps are in the flow`}
          {map.by === "guess" && <span className="text-slate-500"> (matched by IDs and words)</span>}
        </p>
      )}
      {onOpenFlow && (
        <button className="mt-2 text-xs font-medium text-brand-600 hover:underline" onClick={() => onOpenFlow(flow.path)}>
          Open on the Flows tab, beside this case →
        </button>
      )}
    </>,
    missing.length ? "red" : "slate",
  );
}
