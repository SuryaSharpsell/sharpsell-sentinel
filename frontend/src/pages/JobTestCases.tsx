import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Job, type TestCase } from "../api/client";
import { CasePanel } from "../components/CasePanel";
import { DiffView, versionLabel } from "../components/DiffView";
import { TestCaseTable } from "../components/TestCaseTable";
import { PRIORITIES, TYPE_LABEL, TYPES, isManual } from "../components/caseMeta";
import { Empty, ErrorNote, Spinner } from "../components/ui";

type Filters = { q: string; priority: string; type: string; req: string; group: string };
const NO_FILTERS: Filters = { q: "", priority: "", type: "", req: "", group: "" };

export default function JobTestCases({ job, onOpenFlow }: { job: Job; onOpenFlow?: (path: string) => void }) {
  const jobId = job.id;
  const qc = useQueryClient();
  const [version, setVersion] = useState("latest");
  const [compare, setCompare] = useState<{ from: string; to: string } | null>(null);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [selected, setSelected] = useState<number | "new" | null>(null);
  const [notice, setNotice] = useState<{ text: string; warnings?: string[] } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const { data: versions = [] } = useQuery({ queryKey: ["versions", jobId], queryFn: () => api.versions(jobId) });
  const { data: plan, error } = useQuery({ queryKey: ["plan", jobId, version], queryFn: () => api.plan(jobId, version) });
  const { data: requirements = [] } = useQuery({ queryKey: ["requirements", jobId], queryFn: () => api.requirements(jobId) });

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["plan", jobId] });
    qc.invalidateQueries({ queryKey: ["versions", jobId] });
    qc.invalidateQueries({ queryKey: ["job", jobId] });
  };
  const approve = useMutation({ mutationFn: () => api.approve(jobId), onSuccess: (r) => (setNotice({ text: `${r.version.label} approved${r.resumed ? ". The pipeline moves on." : "."}` }), refresh()) });
  const setPriority = useMutation({
    mutationFn: ({ c, priority }: { c: TestCase; priority: string }) => api.editCase(c.id, { priority }),
    onSuccess: (c, { priority }) => {
      setNotice({ text: `${c.tc_id} is now ${priority}${v?.approved_at ? ". The plan stays approved (only the priority changed)" : ""}. Its flow's YAML tag follows.` });
      setVersion("latest");
      refresh();
    },
    onError: (e) => setNotice({ text: e instanceof Error ? e.message : String(e) }),
  });
  const regenerate = useMutation({ mutationFn: () => api.retry(jobId, "s3_plan"), onSuccess: () => (setNotice({ text: "Writing a new AI plan. It is saved as a new version." }), refresh()) });
  const upload = useMutation({
    mutationFn: (f: File) => api.uploadCases(jobId, f),
    onSuccess: (r) => {
      const s = r.summary;
      setVersion("latest");
      setNotice({
        text: `Saved as ${r.version.label}${s && r.base !== null ? ` · vs v${r.base}: ${s.added} added · ${s.removed} removed · ${s.changed} changed` : ""}`,
        warnings: r.warnings,
      });
      refresh();
    },
  });

  // Clear a stale case selection when the version changes
  useEffect(() => setSelected(null), [version]);

  const cases = plan?.cases ?? [];
  const v = plan?.version ?? null;
  const latest = versions[0];
  const isLatest = !!v?.is_latest;
  const shown = useMemo(() => {
    const q = filters.q.trim().toLowerCase();
    return cases.filter(
      (c) =>
        (!filters.priority || c.priority === filters.priority) &&
        (!filters.type ||
          (filters.type === "auto" ? c.type.startsWith("auto_") : filters.type === "manual" ? isManual(c.type) : c.type === filters.type)) &&
        (!filters.req || c.requirement_ids.includes(filters.req)) &&
        (!filters.group || (filters.group === "suggested" ? c.origin === "suggested" : c.group === filters.group)) &&
        (!q || `${c.tc_id} ${c.title} ${c.reason} ${c.steps.join(" ")} ${c.expected}`.toLowerCase().includes(q)),
    );
  }, [cases, filters]);

  const s3 = job.steps?.find((s) => s.key === "s3_plan");
  const s4 = job.steps?.find((s) => s.key === "s4_review");
  const writing = s3?.status === "running";

  if (error) return <ErrorNote error={error} />;
  if (!plan) return <div className="flex justify-center py-16 text-slate-400"><Spinner className="h-6 w-6" /></div>;
  if (!v)
    return writing ? (
      <Empty title="Writing the test plan…">Step 3 is turning the requirements into test cases. They show up here when it finishes.</Empty>
    ) : (
      <Empty title="No test plan yet">Step 3 writes the plan from the requirements. It runs after step 2 finishes.</Empty>
    );

  if (compare)
    return (
      <DiffView
        jobId={jobId}
        versions={versions}
        from={compare.from}
        to={compare.to}
        onChange={(from, to) => setCompare({ from, to })}
        requirements={requirements}
        onClose={() => setCompare(null)}
      />
    );

  const groups = [...new Set(cases.map((c) => c.group).filter(Boolean))].sort();
  const nAuto = cases.filter((c) => c.type.startsWith("auto_")).length;
  const nManual = cases.filter((c) => isManual(c.type)).length;
  const cov = plan.coverage;
  const open = selected === "new" ? null : cases.find((c) => c.id === selected) ?? null;
  const lockNote = v.locked
    ? `${v.label} is ${v.source === "uploaded" ? "your uploaded file" : "approved"}, so saving creates v${(latest?.version_no ?? v.version_no) + 1}${v.approved_at ? " (still approved if only the priority changed; otherwise approve it again)" : ""}.`
    : undefined;
  const defaultCompare = () => {
    const sorted = [...versions].sort((a, b) => a.version_no - b.version_no);
    const to = sorted[sorted.length - 1];
    const from = sorted[sorted.length - 2] ?? to;
    setCompare({ from: String(from.version_no), to: String(to.version_no) });
  };

  return (
    <div className="space-y-4">
      {s4?.status === "waiting" && isLatest && !v.approved_at && (
        <div className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <span className="font-semibold">Waiting for you.</span> Review the cases, edit anything that's wrong, then click{" "}
          <span className="font-semibold">Approve plan</span>. Step 5 starts only after approval.
        </div>
      )}
      {writing && (
        <div className="flex items-center gap-2 rounded-xl border border-brand-200 bg-brand-50 px-4 py-3 text-sm text-brand-900">
          <Spinner className="h-4 w-4" /> Writing a new AI plan. Editing is paused until it's saved.
        </div>
      )}
      {!isLatest && latest && (
        <div className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-700">
          You are looking at {v.label}. Only the latest version ({latest.label}) can be edited.{" "}
          <button className="font-medium text-brand-600 hover:underline" onClick={() => setVersion("latest")}>Go to {latest.label}</button>
        </div>
      )}
      {notice && (
        <div className="flex items-start justify-between gap-3 rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 text-sm text-emerald-900">
          <div>
            {notice.text}
            {!!notice.warnings?.length && (
              <ul className="mt-1 list-disc pl-5 text-xs text-amber-800">
                {notice.warnings.map((w, i) => <li key={i}>{w}</li>)}
              </ul>
            )}
          </div>
          <button className="text-emerald-700 hover:text-emerald-900" onClick={() => setNotice(null)} aria-label="Dismiss">×</button>
        </div>
      )}
      <ErrorNote error={approve.error || regenerate.error || upload.error} />

      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <select className="input w-72 py-1.5" aria-label="Version" value={isLatest ? "latest" : String(v.version_no)} onChange={(e) => setVersion(e.target.value)}>
            {versions.map((x) => (
              <option key={x.id} value={x.is_latest ? "latest" : String(x.version_no)}>
                {versionLabel(x)}{x.is_latest ? " (latest)" : ""} · {x.n_cases} cases
              </option>
            ))}
          </select>
          <span
            className={`rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
              v.approved_at ? "bg-emerald-50 text-emerald-700 ring-emerald-200" : "bg-slate-50 text-slate-600 ring-slate-200"
            }`}
          >
            {v.approved_at ? `Approved ${new Date(v.approved_at).toLocaleString()}` : v.source === "uploaded" ? "Uploaded file" : "Draft"}
          </span>
          {v.note && <span className="text-xs text-slate-500">{v.note}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <button className="btn-secondary py-1.5" disabled={versions.length < 2} onClick={defaultCompare} title={versions.length < 2 ? "Needs two versions" : undefined}>
            Compare
          </button>
          <a className="btn-secondary py-1.5" href={api.exportUrl(jobId, "xlsx", String(v.version_no))}>Download XLSX</a>
          <a className="btn-secondary py-1.5" href={api.exportUrl(jobId, "csv", String(v.version_no))}>Download CSV</a>
          <button className="btn-secondary py-1.5" disabled={upload.isPending || writing} onClick={() => fileRef.current?.click()} title="Upload an edited XLSX or CSV as a new version">
            {upload.isPending ? <Spinner className="h-4 w-4" /> : null} Upload edited file
          </button>
          <input
            ref={fileRef}
            type="file"
            accept=".xlsx,.xlsm,.csv"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) upload.mutate(f);
              e.target.value = "";
            }}
          />
          <button
            className="btn-secondary py-1.5"
            disabled={regenerate.isPending || job.running || job.dry_run}
            onClick={() => confirm("Write a new AI plan? It is saved as a new version; earlier versions and your edits are kept.") && regenerate.mutate()}
          >
            Regenerate
          </button>
          <button
            className="btn-primary py-1.5"
            disabled={!isLatest || !!v.approved_at || approve.isPending || writing || !cases.length}
            onClick={() => {
              if (cov.uncovered.length && !confirm(`${cov.uncovered.length} requirement(s) have no test case: ${cov.uncovered.join(", ")}. Approve anyway?`)) return;
              approve.mutate();
            }}
          >
            {v.approved_at ? "Approved" : "Approve plan"}
          </button>
        </div>
      </div>

      {/* Stats */}
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1 text-sm text-slate-600">
        <span><b className="text-slate-900">{cases.length}</b> cases</span>
        <span><b className="text-brand-700">{nAuto}</b> automated</span>
        <span><b className="text-amber-700">{nManual}</b> manual</span>
        {cov.requirements > 0 &&
          (cov.uncovered.length ? (
            <span className="text-red-700">
              {cov.covered} of {cov.requirements} requirements covered · missing:{" "}
              {cov.uncovered.map((r) => (
                <button key={r} className="mr-1 font-mono text-xs underline" onClick={() => setFilters({ ...NO_FILTERS, req: r })}>{r}</button>
              ))}
            </span>
          ) : (
            <span className="text-emerald-700">All {cov.requirements} requirements covered</span>
          ))}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2">
        <input className="input max-w-xs py-1.5" placeholder="Search ID, title, steps…" value={filters.q} onChange={(e) => setFilters({ ...filters, q: e.target.value })} />
        <select className="input w-36 py-1.5" aria-label="Priority" value={filters.priority} onChange={(e) => setFilters({ ...filters, priority: e.target.value })}>
          <option value="">All priorities</option>
          {PRIORITIES.map((p) => <option key={p}>{p}</option>)}
        </select>
        <select className="input w-48 py-1.5" aria-label="Type" value={filters.type} onChange={(e) => setFilters({ ...filters, type: e.target.value })}>
          <option value="">All types</option>
          <option value="auto">Automated (any)</option>
          <option value="manual">Manual (any)</option>
          {TYPES.map((t) => <option key={t} value={t}>{TYPE_LABEL[t]}</option>)}
        </select>
        <select className="input w-56 py-1.5" aria-label="Requirement" value={filters.req} onChange={(e) => setFilters({ ...filters, req: e.target.value })}>
          <option value="">All requirements</option>
          {requirements.map((r) => <option key={r.req_id} value={r.req_id}>{r.req_id} · {r.title.slice(0, 40)}</option>)}
        </select>
        {groups.length > 0 && (
          <select className="input w-48 py-1.5" aria-label="Feature" value={filters.group} onChange={(e) => setFilters({ ...filters, group: e.target.value })}>
            <option value="">All features</option>
            {groups.map((g) => <option key={g} value={g}>{g} ({cases.filter((c) => c.group === g).length})</option>)}
            {cases.some((c) => c.origin === "suggested") && <option value="suggested">Suggested by Test Pilot</option>}
          </select>
        )}
        {JSON.stringify(filters) !== JSON.stringify(NO_FILTERS) && (
          <button className="text-sm text-brand-600 hover:underline" onClick={() => setFilters(NO_FILTERS)}>Clear</button>
        )}
        <span className="text-xs text-slate-400">{shown.length} shown</span>
        {isLatest && (
          <button className="btn-secondary ml-auto py-1.5" disabled={writing} onClick={() => setSelected("new")}>+ Add case</button>
        )}
      </div>

      {shown.length ? (
        <TestCaseTable
          cases={shown} approved={!!v.approved_at} selected={typeof selected === "number" ? selected : null} onSelect={setSelected}
          onPriority={isLatest && !writing ? (c, priority) => setPriority.mutate({ c, priority }) : undefined}
          savingId={setPriority.isPending ? setPriority.variables?.c.id : null}
        />
      ) : (
        <Empty title="No cases match">Change or clear the filters.</Empty>
      )}

      {selected !== null && (selected === "new" || open) && (
        <CasePanel
          jobId={jobId}
          testCase={open}
          editable={isLatest && !writing}
          lockNote={lockNote}
          requirements={requirements}
          groups={groups}
          onClose={() => setSelected(null)}
          onOpenFlow={onOpenFlow}
          onSaved={(c: TestCase | null, message) => {
            setNotice({ text: lockNote && c ? `${message} in a new version` : message });
            setVersion("latest");
            refresh();
            setSelected(c ? c.id : null);
          }}
        />
      )}
    </div>
  );
}
