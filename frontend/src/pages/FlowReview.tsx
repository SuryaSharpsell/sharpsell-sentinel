import { createContext, Fragment, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type CaseFull, type CaseMap, type FlowStep, type Platform, type SuiteFile, type SuiteNode } from "../api/client";
import { CasePicker, IdsCard, PlatformCell, StateChip } from "../components/GeneratedFlows";
import { Empty, ErrorNote, Spinner } from "../components/ui";
import { CasePanel } from "../components/CasePanel";
import { YamlEditor } from "../components/YamlEditor";

type Filter = "all" | "review" | "approved" | "problems";
type Ids = SuiteFile["ids"];

const KIND: Record<FlowStep["kind"], { label: string; style: string }> = {
  setup: { label: "App", style: "bg-slate-100 text-slate-600" },
  flow: { label: "Steps", style: "bg-violet-50 text-violet-700" },
  action: { label: "Do", style: "bg-sky-50 text-sky-700" },
  check: { label: "Check", style: "bg-emerald-50 text-emerald-700" },
  wait: { label: "Wait", style: "bg-amber-50 text-amber-700" },
  evidence: { label: "Shot", style: "bg-slate-100 text-slate-600" },
  script: { label: "Script", style: "bg-slate-100 text-slate-600" },
  note: { label: "Note", style: "bg-yellow-50 text-yellow-800" },
  other: { label: "Other", style: "bg-slate-100 text-slate-600" },
};
const PLATFORM_LABEL: Record<string, string> = { ios: "iOS", android: "Android", web: "Web" };

/** Where a flow stands for review: the dot colour and words used in the tree and the detail. */
function flowStatus(n: { state?: string; approved?: boolean; problem?: string | null }): { dot: string; text: string; key: Filter } {
  if (n.problem) return { dot: "bg-red-500", text: n.problem, key: "problems" };
  if (n.state === "passed") return { dot: "bg-emerald-500", text: "Passed in step 7", key: "approved" };
  if (n.approved) return { dot: "bg-emerald-400", text: "Approved", key: "approved" };
  return { dot: "bg-amber-400", text: "Needs your review", key: "review" };
}

function flowsOf(nodes: SuiteNode[]): SuiteNode[] {
  return nodes.flatMap((n) => (n.dir ? flowsOf(n.children ?? []) : n.role === "flow" ? [n] : []));
}

/** The Flows tab: the job's Maestro folder as Maestro Studio shows it, and each flow beside its test case. */
export default function FlowReview({ jobId, jobRunning, initialPath }: { jobId: string; jobRunning: boolean; initialPath?: string | null }) {
  const qc = useQueryClient();
  const { data: tree, error } = useQuery({ queryKey: ["suite-tree", jobId], queryFn: () => api.jobSuite(jobId) });
  const { data: gen } = useQuery({ queryKey: ["generated", jobId], queryFn: () => api.generated(jobId) });
  const [selected, setSelected] = useState<string | null>(initialPath ?? null);
  const [filter, setFilter] = useState<Filter>("all");
  const [showIds, setShowIds] = useState(false);
  const [picking, setPicking] = useState(false);

  const flows = useMemo(() => flowsOf(tree?.tree ?? []).filter((f) => f.picked), [tree]);
  useEffect(() => {
    if (!selected && flows.length) setSelected((flows.find((f) => flowStatus(f).key === "review") ?? flows[0]).path);
  }, [flows, selected]);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["suite-tree", jobId] });
    qc.invalidateQueries({ queryKey: ["suite-file", jobId] });
    qc.invalidateQueries({ queryKey: ["generated", jobId] });
  };
  const start7 = useMutation({
    mutationFn: () => api.approveFlows(jobId, flows.filter((f) => f.approved && !f.problem).map((f) => f.tc_id!)),
    onSuccess: () => {
      refresh();
      qc.invalidateQueries({ queryKey: ["job", jobId] });
    },
  });
  const approveAll = useMutation({
    mutationFn: async () => {
      for (const f of flows.filter((x) => flowStatus(x).key === "review")) await api.reviewFlow(jobId, f.tc_id!, true);
    },
    onSettled: refresh,
  });

  if (error) return <ErrorNote error={error} />;
  if (!tree) return <div className="flex justify-center py-16 text-slate-400"><Spinner className="h-6 w-6" /></div>;
  if (!tree.exists || !tree.summary)
    return <Empty title="No Maestro flows yet">Step 6 writes one flow per automated case once the test plan is approved.</Empty>;

  const s = tree.summary;
  const waiting = !!gen?.review.waiting;
  const approved = flows.filter((f) => f.approved && !f.problem).length;
  const left = flows.length - approved;
  const idx = flows.findIndex((f) => f.path === selected);
  const go = (d: number) => {
    const next = flows[idx + d];
    if (next) setSelected(next.path);
  };

  return (
    <div className="space-y-4">
      <div className="card px-4 py-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h3 className="text-sm font-semibold">Maestro suite for this job</h3>
            <p className="mt-0.5 text-xs text-slate-500">
              The <span className="font-mono">Maestro</span> folder as Maestro Studio will show it. Your job's folders (
              {s.folders.map((f, i) => <Fragment key={f}>{i > 0 && ", "}<span className="font-mono">{f}/</span></Fragment>)}) go to the
              testpilot/ branch in step 8 (Report); the rest is the app repo's own suite.
            </p>
            <div className="mt-2 flex flex-wrap gap-1.5 text-xs">
              <Count n={s.flows} label="flows" />
              <Count n={s.to_review} label="to review" tone="amber" />
              <Count n={s.approved} label="approved" tone="emerald" />
              {s.problems > 0 && <Count n={s.problems} label="can't be approved" tone="red" />}
              {s.passed > 0 && <Count n={s.passed} label="passed step 7" tone="emerald" />}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button className="btn-secondary py-1.5 text-xs" onClick={() => setShowIds((v) => !v)}>Element IDs</button>
            <button className="btn-secondary py-1.5 text-xs" onClick={() => setPicking(true)}>Pick cases</button>
            {s.to_review > 0 && (
              <button className="btn-secondary py-1.5 text-xs" disabled={approveAll.isPending} onClick={() => approveAll.mutate()}
                title="Approve every flow that still needs review and has no problem">
                {approveAll.isPending ? "Approving…" : `Approve all ${s.to_review}`}
              </button>
            )}
            {waiting && (
              <button className="btn-primary py-1.5 text-xs" disabled={!approved || jobRunning || start7.isPending} onClick={() => start7.mutate()}
                title={left ? `${left} flow(s) not approved are left out of the pick` : ""}>
                {start7.isPending ? "Starting…" : `Run step 7 with ${approved} approved`}
              </button>
            )}
          </div>
        </div>
        {waiting && (
          <p className="mt-2 rounded-lg bg-amber-50 px-3 py-1.5 text-xs text-amber-800">
            Step 7 is waiting for you. Read each flow next to its case and approve it (A). Step 7 runs only approved flows
            {left > 0 && approved > 0 && `; the ${left} you haven't approved are left out`}.
          </p>
        )}
        <ErrorNote error={start7.error ?? approveAll.error} />
      </div>
      {showIds && <IdsCard jobId={jobId} />}

      <div className="grid items-start gap-4 lg:grid-cols-[260px_1fr]">
        <div className="card sticky top-4 flex max-h-[calc(100vh-2rem)] flex-col overflow-hidden">
          <div className="flex flex-wrap gap-1 border-b border-slate-100 p-2 text-xs">
            {(["all", "review", "approved", "problems"] as Filter[]).map((f) => (
              <button key={f} onClick={() => setFilter(f)}
                className={`rounded px-2 py-0.5 ${filter === f ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"}`}>
                {{ all: "All files", review: "To review", approved: "Approved", problems: "Problems" }[f]}
              </button>
            ))}
          </div>
          <div className="overflow-y-auto py-1 text-sm">
            <p className="px-3 pb-1 pt-1.5 font-mono text-[11px] text-slate-400">Maestro/</p>
            <Tree nodes={tree.tree} depth={0} filter={filter} selected={selected} onSelect={setSelected} />
          </div>
        </div>
        {selected ? (
          <FileView key={selected} jobId={jobId} jobRunning={jobRunning} path={selected} root={tree.root ?? ""} onOpen={setSelected}
            nav={idx >= 0 ? { i: idx, n: flows.length, prev: () => go(-1), next: () => go(1) } : null} onChanged={refresh} />
        ) : (
          <Empty title="Pick a file">Pick a flow on the left to read it next to its test case.</Empty>
        )}
      </div>
      {picking && <CasePicker jobId={jobId} busy={jobRunning} onClose={() => setPicking(false)} />}
    </div>
  );
}

function Count({ n, label, tone = "slate" }: { n: number; label: string; tone?: "slate" | "amber" | "emerald" | "red" }) {
  const style = { slate: "bg-slate-100 text-slate-700", amber: "bg-amber-50 text-amber-800", emerald: "bg-emerald-50 text-emerald-700", red: "bg-red-50 text-red-700" }[tone];
  return <span className={`rounded-full px-2 py-0.5 font-medium ${style}`}>{n} {label}</span>;
}

// ---------------------------------------------------------------- tree
function matches(n: SuiteNode, filter: Filter): boolean {
  if (n.dir) return (n.children ?? []).some((c) => matches(c, filter));
  if (filter === "all") return true;
  return n.role === "flow" && !!n.picked && flowStatus(n).key === filter;
}

function Tree({ nodes, depth, filter, selected, onSelect }: { nodes: SuiteNode[]; depth: number; filter: Filter; selected: string | null; onSelect: (p: string) => void }) {
  return (
    <ul>
      {nodes.filter((n) => matches(n, filter)).map((n) =>
        n.dir ? <Folder key={n.path} node={n} depth={depth} filter={filter} selected={selected} onSelect={onSelect} /> : (
          <FileRow key={n.path} node={n} depth={depth} selected={selected === n.path} onSelect={onSelect} />
        ),
      )}
    </ul>
  );
}

function Folder({ node, depth, filter, selected, onSelect }: { node: SuiteNode; depth: number; filter: Filter; selected: string | null; onSelect: (p: string) => void }) {
  const holdsSelected = !!selected && selected.startsWith(node.path + "/");
  const special = node.name === "subflows" || node.name === "web";
  const [open, setOpen] = useState((node.mine && !special) || holdsSelected || filter !== "all");
  useEffect(() => {
    if (holdsSelected || filter !== "all") setOpen(true);
  }, [holdsSelected, filter]);
  const n = flowsOf(node.children ?? []).filter((f) => f.picked).length;
  return (
    <li>
      <button className="flex w-full items-center gap-1.5 py-1 pr-2 text-left hover:bg-slate-50" style={{ paddingLeft: 8 + depth * 14 }} onClick={() => setOpen((v) => !v)}>
        <span className={`w-3 text-[10px] text-slate-400 transition-transform ${open ? "rotate-90" : ""}`}>▶</span>
        <FolderIcon mine={node.mine} />
        <span className={`truncate ${node.mine ? "font-medium text-slate-800" : "text-slate-500"}`}>{node.name}</span>
        {special && <span className="text-[11px] text-slate-400">{node.name === "web" ? "web versions" : "shared steps"}</span>}
        {n > 0 && <span className="ml-auto rounded-full bg-slate-100 px-1.5 text-[11px] text-slate-600">{n}</span>}
      </button>
      {open && <Tree nodes={node.children ?? []} depth={depth + 1} filter={filter} selected={selected} onSelect={onSelect} />}
    </li>
  );
}

function FolderIcon({ mine }: { mine: boolean }) {
  return (
    <svg viewBox="0 0 16 16" className={`h-3.5 w-3.5 shrink-0 ${mine ? "text-brand-500" : "text-slate-400"}`} fill="currentColor" aria-hidden>
      <path d="M1.5 3.5A1.5 1.5 0 0 1 3 2h3.2l1.5 1.5H13A1.5 1.5 0 0 1 14.5 5v7.5A1.5 1.5 0 0 1 13 14H3a1.5 1.5 0 0 1-1.5-1.5v-9Z" />
    </svg>
  );
}

function FileRow({ node, depth, selected, onSelect }: { node: SuiteNode; depth: number; selected: boolean; onSelect: (p: string) => void }) {
  const isFlow = node.role === "flow";
  const st = isFlow ? flowStatus(node) : null;
  return (
    <li>
      <button onClick={() => onSelect(node.path)} title={node.path}
        className={`flex w-full items-start gap-1.5 py-1 pr-2 text-left ${selected ? "bg-brand-50" : "hover:bg-slate-50"} ${isFlow && !node.picked ? "opacity-50" : ""}`}
        style={{ paddingLeft: 8 + depth * 14 + 12 }}>
        {st ? <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${st.dot}`} title={st.text} /> : <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-slate-200" />}
        <span className="min-w-0">
          <span className={`block truncate ${isFlow ? "text-slate-800" : "text-slate-600"} ${selected ? "font-medium" : ""}`}>
            {isFlow ? node.tc_id : node.name}
          </span>
          {isFlow && node.title && <span className="block truncate text-[11px] text-slate-500">{node.title}</span>}
          {node.role === "web" && node.tc_id && <span className="block truncate text-[11px] text-slate-400">web version of {node.tc_id}</span>}
        </span>
      </button>
    </li>
  );
}

// ---------------------------------------------------------------- one file
type Nav = { i: number; n: number; prev: () => void; next: () => void } | null;

/** The case-step <-> flow-command links of the open flow, and which case step is pointed at. */
const Link = createContext<{ map: CaseMap | null; hover: number | null; setHover: (n: number | null) => void }>({ map: null, hover: null, setHover: () => {} });

function FileView({ jobId, jobRunning, path, root, nav, onOpen, onChanged }: { jobId: string; jobRunning: boolean; path: string; root: string; nav: Nav; onOpen: (p: string) => void; onChanged: () => void }) {
  const { data: f, error } = useQuery({ queryKey: ["suite-file", jobId, path], queryFn: () => api.suiteFile(jobId, path) });
  const [view, setView] = useState<"steps" | "yaml" | "web">("steps");
  const [hover, setHover] = useState<number | null>(null);
  const [caseOpen, setCaseOpen] = useState(false);
  const review = useMutation({
    mutationFn: (approved: boolean) => api.reviewFlow(jobId, f!.flow!.tc_id, approved),
    onSuccess: (_, approved) => {
      onChanged();
      if (approved) nav?.next();
    },
  });
  const flow = f?.flow;
  const canApprove = !!flow && !flow.problem && !flow.approved_at;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || e.metaKey || e.ctrlKey || caseOpen) return;
      if (e.key === "j" || e.key === "ArrowDown") { nav?.next(); e.preventDefault(); }
      if (e.key === "k" || e.key === "ArrowUp") { nav?.prev(); e.preventDefault(); }
      if (e.key === "a" && canApprove && !review.isPending) review.mutate(true);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [nav, canApprove, review, caseOpen]);

  if (error) return <ErrorNote error={error} />;
  if (!f) return <div className="card flex justify-center py-16 text-slate-400"><Spinner className="h-6 w-6" /></div>;

  const pane = (
    <FlowPane f={f} root={root} view={view} setView={setView} onOpen={onOpen} jobId={jobId} />
  );
  if (!flow) return pane;

  return (
    <div className="space-y-3">
      <div className="card sticky top-0 z-10 flex flex-wrap items-center justify-between gap-3 px-4 py-2.5">
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold">
            <button className="font-mono text-brand-600 hover:underline" onClick={() => setCaseOpen(true)} title="Open the test case in a side panel">{flow.tc_id}</button>{" "}
            {flow.title}
          </p>
          <div className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
            <StateChip state={flow.state} />
            {(["ios", "android", "web"] as Platform[]).filter((p) => flow.platform_results[p]).map((p) => (
              <span key={p}>{PLATFORM_LABEL[p]}: <PlatformCell flow={flow} p={p} /></span>
            ))}
            {flow.runs.length > 0 && <span>{flow.runs.length} run{flow.runs.length === 1 ? "" : "s"} (Runs tab)</span>}
            {flow.attempts > 0 && <span>{flow.attempts} AI fix{flow.attempts === 1 ? "" : "es"}</span>}
          </div>
        </div>
        <div className="flex items-center gap-2">
          {nav && (
            <span className="flex items-center gap-1 text-xs text-slate-500">
              <button className="btn-secondary px-2 py-1 text-xs" onClick={nav.prev} disabled={nav.i === 0} title="Previous flow (K)">↑</button>
              {nav.i + 1} of {nav.n}
              <button className="btn-secondary px-2 py-1 text-xs" onClick={nav.next} disabled={nav.i === nav.n - 1} title="Next flow (J)">↓</button>
            </span>
          )}
          {flow.problem ? (
            <span className="max-w-[260px] text-xs text-red-700">{flow.problem}. Can't approve.</span>
          ) : flow.approved_at ? (
            <span className="flex items-center gap-2 text-xs text-emerald-700">
              ✓ Approved
              <button className="text-slate-500 hover:underline" disabled={review.isPending} onClick={() => review.mutate(false)}>Undo</button>
            </span>
          ) : (
            <button className="btn-primary py-1.5 text-xs" disabled={review.isPending} onClick={() => review.mutate(true)} title="Approve and go to the next flow (A)">
              {review.isPending ? "Approving…" : "Approve"}
            </button>
          )}
        </div>
      </div>
      <ErrorNote error={review.error} />
      {flow.last_error && (
        <div className="rounded-lg bg-red-50 px-3 py-2">
          <p className="text-xs font-medium text-red-800">{flow.state === "blocked" ? "Blocked" : "Last error"}</p>
          <pre className="mt-1 max-h-32 overflow-auto whitespace-pre-wrap font-mono text-xs text-red-800">{flow.last_error}</pre>
        </div>
      )}
      {caseOpen && <CaseDrawer jobId={jobId} tcId={flow.tc_id} jobRunning={jobRunning} onClose={() => setCaseOpen(false)} />}
      <Link.Provider value={{ map: f.map, hover, setHover }}>
        <div className="grid items-start gap-3 xl:grid-cols-[minmax(0,0.85fr)_minmax(0,1.15fr)]">
          {f.case ? <CasePane c={f.case} ids={flow.ids} onOpen={() => setCaseOpen(true)} /> : <Empty title="Case not found">This flow's case isn't in the plan any more.</Empty>}
          {pane}
        </div>
      </Link.Provider>
    </div>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <p className="mb-1 text-[11px] font-semibold uppercase tracking-wide text-slate-400">{title}</p>
      {children}
    </div>
  );
}

function CasePane({ c, ids, onOpen }: { c: CaseFull; ids: { ok: string[]; missing: { screen: string; element: string; suggested: string }[] } | null; onOpen: () => void }) {
  return (
    <div className="card space-y-3 px-4 py-3 text-sm">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-semibold text-slate-500">
          Test case{" "}
          <button className="ml-1 font-normal text-brand-600 hover:underline" onClick={onOpen} title="All fields, and edit">open full case</button>
        </p>
        <div className="flex flex-wrap gap-1 text-[11px]">
          <span className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">{c.priority}</span>
          {c.platforms.map((p) => <span key={p} className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-600">{PLATFORM_LABEL[p] ?? p}</span>)}
          <span className={`rounded px-1.5 py-0.5 ${c.origin === "suggested" ? "bg-violet-50 text-violet-700" : "bg-slate-100 text-slate-600"}`}>
            {c.origin === "suggested" ? "suggested by AI" : "uploaded"}
          </span>
        </div>
      </div>
      {c.preconditions && <Section title="Before you start"><p className="whitespace-pre-wrap text-slate-700">{c.preconditions}</p></Section>}
      {c.test_data && <Section title="Test data"><p className="whitespace-pre-wrap font-mono text-xs text-slate-700">{c.test_data}</p></Section>}
      <Section title="Steps">
        <CaseSteps steps={c.steps} />
      </Section>
      {c.expected && <Section title="Expected"><p className="whitespace-pre-wrap text-slate-800">{c.expected}</p></Section>}
      {c.notes && <Section title="Notes"><p className="whitespace-pre-wrap text-slate-600">{c.notes}</p></Section>}
      {ids && (ids.missing.length > 0 || ids.ok.length > 0) && (
        <Section title="Elements this case needs">
          <p className="text-xs text-slate-600">
            {ids.ok.length} in the app
            {ids.missing.length > 0 && <span className="text-red-700"> · missing: {ids.missing.map((m) => m.element).join(", ")}</span>}
          </p>
        </Section>
      )}
    </div>
  );
}

function CaseSteps({ steps }: { steps: string[] }) {
  const { map, hover, setHover } = useContext(Link);
  const missing = map ? map.cases.filter((c) => !c.lines.length) : [];
  return (
    <>
      {map?.by && (
        <p className={`mb-1.5 text-xs ${missing.length ? "text-red-700" : "text-emerald-700"}`}>
          {missing.length
            ? `${missing.length} of ${steps.length} steps aren't in the flow (marked below).`
            : `Every step has commands in the flow.`}{" "}
          <span className="text-slate-500">
            {map.by === "comments" ? "From the flow's # Step comments." : "Matched by IDs and words, so check it: point at a step to see its commands."}
          </span>
        </p>
      )}
      <ol className="space-y-0.5">
        {steps.map((s, i) => {
          const m = map?.cases[i];
          const none = !!map?.by && !!m && !m.lines.length;
          return (
            <li key={i} onMouseEnter={() => setHover(i + 1)} onMouseLeave={() => setHover(null)}
              className={`flex gap-2 rounded px-1 py-0.5 text-slate-800 ${hover === i + 1 ? "bg-brand-50 ring-1 ring-brand-200" : none ? "bg-red-50" : ""}`}>
              <span className="w-5 shrink-0 text-right text-xs leading-5 text-slate-400">{i + 1}</span>
              <span className="min-w-0 flex-1">
                {s}
                {none && <span className="block text-xs text-red-700">{m!.note ? `Not automated: ${m!.note}` : "Not in the flow: no command does this"}</span>}
              </span>
              {m && m.lines.length > 0 && (
                <span className="shrink-0 text-[11px] leading-5 text-emerald-700" title={`YAML lines ${m.lines.join(", ")}`}>
                  ✓ {m.lines.length} cmd{m.lines.length === 1 ? "" : "s"}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </>
  );
}

function FlowPane({ f, root, view, setView, onOpen, jobId }: { f: SuiteFile; root: string; view: "steps" | "yaml" | "web"; setView: (v: "steps" | "yaml" | "web") => void; onOpen: (p: string) => void; jobId: string }) {
  const lintAt = useMemo(() => {
    const m = new Map<number, { level: string; message: string }[]>();
    for (const i of f.flow?.lint ?? []) if (i.line) m.set(i.line, [...(m.get(i.line) ?? []), i]);
    return m;
  }, [f.flow]);
  const [copied, setCopied] = useState(false);
  const [editing, setEditing] = useState(false);
  const cmd = `maestro test ${root ? `${root}/` : ""}${f.path}`;
  const isYaml = f.path.endsWith(".yaml") || f.path.endsWith(".yml");
  const unknown = Object.entries(f.ids).filter(([, v]) => !v.known).map(([k]) => k);
  return (
    <div className="card overflow-hidden">
      <div className="space-y-1.5 border-b border-slate-100 px-4 py-2.5">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs font-semibold text-slate-500">{f.flow ? "Maestro flow" : f.role === "subflow" ? "Shared steps (subflow)" : "File"}</p>
          {isYaml && (
            <button className="text-xs text-brand-600 hover:underline" title={cmd}
              onClick={() => { navigator.clipboard?.writeText(cmd); setCopied(true); setTimeout(() => setCopied(false), 1500); }}>
              {copied ? "Copied" : "Copy maestro command"}
            </button>
          )}
        </div>
        <p className="break-all font-mono text-xs text-slate-700">{f.path}</p>
        {f.header?.about && <p className="text-xs text-slate-600">{f.header.about}</p>}
        {f.header && f.header.tags.length > 0 && (
          <div className="flex flex-wrap gap-1">
            {f.header.tags.map((t) => (
              <span key={t} className={`rounded px-1.5 py-0.5 font-mono text-[11px] ${f.excluded_by.includes(t) ? "bg-amber-50 text-amber-800" : "bg-slate-100 text-slate-600"}`}>{t}</span>
            ))}
          </div>
        )}
        {f.excluded_by.length > 0 && (
          <p className="text-[11px] text-amber-800">
            Tag {f.excluded_by.join(", ")}: left out when the whole suite runs with its default settings (config.yaml). It runs when picked by name, as step 7 does.
          </p>
        )}
        {unknown.length > 0 && <p className="text-xs text-red-700">Uses IDs the app doesn't have: <span className="font-mono">{unknown.join(", ")}</span></p>}
        {f.used_by.length > 0 && (
          <p className="text-[11px] text-slate-500">
            Used by {f.used_by.length} file{f.used_by.length === 1 ? "" : "s"}:{" "}
            {f.used_by.slice(0, 6).map((u, i) => <Fragment key={u}>{i > 0 && ", "}<button className="font-mono text-brand-600 hover:underline" onClick={() => onOpen(u)}>{u}</button></Fragment>)}
            {f.used_by.length > 6 && ` and ${f.used_by.length - 6} more`}
          </p>
        )}
        {isYaml && f.role !== "config" && (
          <div className="flex gap-1 pt-1 text-xs">
            <Tab on={view === "steps"} onClick={() => setView("steps")}>Steps</Tab>
            <Tab on={view === "yaml"} onClick={() => setView("yaml")}>YAML</Tab>
            {f.flow?.web_yaml && <Tab on={view === "web"} onClick={() => setView("web")}>Web version</Tab>}
            {!editing && (
              <button className="ml-auto rounded px-2 py-1 text-brand-600 hover:bg-brand-50" title="Edit this file's YAML; the next run uses it"
                onClick={() => { if (view === "steps") setView("yaml"); setEditing(true); }}>
                ✎ Edit YAML
              </button>
            )}
          </div>
        )}
      </div>
      {f.error && <p className="bg-red-50 px-4 py-2 text-xs text-red-800">{f.error}</p>}
      {editing && view !== "steps" ? (
        <div className="p-3">
          <YamlEditor jobId={jobId} path={view === "web" && f.flow?.web_path ? f.flow.web_path : f.path} onDone={() => setEditing(false)} />
        </div>
      ) : view === "steps" && isYaml && f.role !== "config" ? (
        <div className="px-2 py-2">
          {f.steps.length ? <Steps steps={f.steps} ids={f.ids} lintAt={lintAt} jobId={jobId} onOpen={onOpen} depth={0} /> : <p className="px-2 py-3 text-sm text-slate-500">No steps.</p>}
        </div>
      ) : (
        <pre className="max-h-[70vh] overflow-auto bg-slate-50 p-3 font-mono text-[12px] leading-relaxed text-slate-800">
          {view === "web" ? f.flow?.web_yaml : f.text}
        </pre>
      )}
    </div>
  );
}

function Tab({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return <button className={`rounded px-2 py-1 ${on ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-600 hover:bg-slate-200"}`} onClick={onClick}>{children}</button>;
}

function Steps({ steps, ids, lintAt, jobId, onOpen, depth }: { steps: FlowStep[]; ids: Ids; lintAt: Map<number, { level: string; message: string }[]>; jobId: string; onOpen: (p: string) => void; depth: number }) {
  let n = 0;
  return (
    <ol className={depth ? "ml-5 border-l border-slate-200 pl-2" : ""}>
      {steps.map((s) => {
        const num = s.kind === "note" ? null : ++n;
        return <StepRow key={`${s.line}-${s.cmd}`} s={s} num={num} ids={ids} lintAt={lintAt} jobId={jobId} onOpen={onOpen} depth={depth} />;
      })}
    </ol>
  );
}

function StepRow({ s, num, ids, lintAt, jobId, onOpen, depth }: { s: FlowStep; num: number | null; ids: Ids; lintAt: Map<number, { level: string; message: string }[]>; jobId: string; onOpen: (p: string) => void; depth: number }) {
  const [open, setOpen] = useState(false);
  const { map, hover, setHover } = useContext(Link);
  const caseNo = map?.flow[String(s.line)] ?? null;
  const helps = caseNo == null ? map?.helps[String(s.line)] ?? null : null;
  const linked = caseNo ?? helps;
  const k = KIND[s.kind] ?? KIND.other;
  const issues = lintAt.get(s.line) ?? [];
  if (s.kind === "note")
    return (
      <li className="my-0.5 flex gap-2 rounded bg-yellow-50/70 px-2 py-1 text-xs italic text-yellow-900">
        <span className="w-5 shrink-0" />
        <span className="min-w-0 flex-1">{s.text}</span>
        <span className="shrink-0 font-mono text-[10px] not-italic text-slate-400">{s.line}</span>
      </li>
    );
  return (
    <li className={`rounded px-2 py-1 ${linked != null && hover === linked ? "bg-brand-50 ring-1 ring-brand-200" : "hover:bg-slate-50"}`}
      onMouseEnter={linked != null ? () => setHover(linked) : undefined} onMouseLeave={linked != null ? () => setHover(null) : undefined}>
      <div className="flex items-start gap-2 text-sm">
        <span className="w-5 shrink-0 text-right text-xs leading-5 text-slate-400">{num}</span>
        <span className={`mt-0.5 w-12 shrink-0 rounded px-1 text-center text-[10px] font-semibold uppercase leading-4 ${k.style}`}>{k.label}</span>
        <span className="min-w-0 flex-1 leading-5 text-slate-800">
          <StepText text={s.text} ids={ids} />
          {s.file && (
            <>
              {" "}
              <button className="font-mono text-xs text-brand-600 hover:underline" onClick={() => setOpen((v) => !v)}>
                {s.file.split("/").pop()} {open ? "▾" : "▸"}
              </button>
              <button className="ml-1.5 text-[11px] text-slate-400 hover:text-brand-600 hover:underline" onClick={() => onOpen(s.file!)} title={s.file}>open</button>
            </>
          )}
          {s.note && <span className="block text-xs italic text-slate-500">{s.note}</span>}
        </span>
        {map?.by && s.children.length === 0 && (
          caseNo != null ? <span className="shrink-0 rounded bg-brand-50 px-1.5 text-[11px] leading-5 text-brand-700" title={`Does case step ${caseNo}`}>step {caseNo}</span>
          : helps != null ? <span className="shrink-0 rounded px-1.5 text-[11px] leading-5 text-slate-400" title={`Not a case step on its own; helps step ${helps}`}>↳ {helps}</span>
          : <span className="shrink-0 rounded px-1.5 text-[11px] leading-5 text-slate-400" title="No case step asks for this">extra</span>
        )}
        <span className="shrink-0 font-mono text-[10px] leading-5 text-slate-400">{s.line}</span>
      </div>
      {issues.map((i, n) => (
        <p key={n} className={`ml-[4.75rem] text-xs ${i.level === "error" ? "text-red-700" : "text-amber-700"}`}>{i.level}: {i.message}</p>
      ))}
      {s.children.length > 0 && <Steps steps={s.children} ids={ids} lintAt={lintAt} jobId={jobId} onOpen={onOpen} depth={depth + 1} />}
      {open && s.file && depth < 4 && <Subflow jobId={jobId} path={s.file} onOpen={onOpen} depth={depth + 1} />}
    </li>
  );
}

function Subflow({ jobId, path, onOpen, depth }: { jobId: string; path: string; onOpen: (p: string) => void; depth: number }) {
  const { data, error } = useQuery({ queryKey: ["suite-file", jobId, path], queryFn: () => api.suiteFile(jobId, path) });
  if (error) return <p className="ml-7 text-xs text-red-700">{error instanceof Error ? error.message : String(error)}</p>;
  if (!data) return <p className="ml-7 py-1 text-xs text-slate-400">Loading {path}…</p>;
  return (
    <Link.Provider value={{ map: null, hover: null, setHover: () => {} }}>
      <Steps steps={data.steps} ids={data.ids} lintAt={new Map()} jobId={jobId} onOpen={onOpen} depth={depth} />
    </Link.Provider>
  );
}

function StepText({ text, ids }: { text: string; ids: Ids }) {
  const parts = text.split(/\[\[([^\]]+)\]\]/);
  return (
    <>
      {parts.map((p, i) => (i % 2 === 0 ? <Fragment key={i}>{p}</Fragment> : <IdChip key={i} id={p} info={ids[p]} />))}
    </>
  );
}

function IdChip({ id, info }: { id: string; info?: { known: boolean; label: string } }) {
  const known = info?.known ?? true;
  return (
    <span title={`${id}${known ? "" : " — not in the app"}`}
      className={`mx-0.5 rounded px-1 py-px [box-decoration-break:clone] text-[13px] ${known ? "bg-emerald-50 text-emerald-900" : "bg-red-50 text-red-800 ring-1 ring-red-200"}`}>
      {info?.label && <>{info.label.split(" · ")[0]} </>}
      <span className={`break-all font-mono text-[11px] ${info?.label ? "opacity-60" : ""}`}>{id}</span>
      {!known && <span className="text-[11px] font-medium"> not in app</span>}
    </span>
  );
}

/** The test case in the same side panel as the Test cases tab (details and edit), over the Flows tab. */
function CaseDrawer({ jobId, tcId, jobRunning, onClose }: { jobId: string; tcId: string; jobRunning: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { data: plan, error } = useQuery({ queryKey: ["plan", jobId, "latest"], queryFn: () => api.plan(jobId, "latest") });
  const { data: requirements = [] } = useQuery({ queryKey: ["requirements", jobId], queryFn: () => api.requirements(jobId) });
  const [notice, setNotice] = useState<string | null>(null);
  if (error) return <div className="fixed right-4 top-4 z-50 w-96"><ErrorNote error={error} /></div>;
  if (!plan?.version) return null;
  const v = plan.version;
  const c = plan.cases.find((x) => x.tc_id === tcId) ?? null;
  if (!c) return null;
  const groups = [...new Set(plan.cases.map((x) => x.group).filter(Boolean))].sort();
  const lockNote = jobRunning
    ? "The job is running. Edit after it stops, or on the Test cases tab once it waits for you."
    : v.locked ? `${v.label} is approved, so saving creates a new version; approve it on the Test cases tab before steps 5-7 use it.` : undefined;
  return (
    <>
      {notice && <div className="fixed bottom-4 left-4 z-[60] rounded-lg bg-slate-900 px-3 py-2 text-xs text-white">{notice}</div>}
      <CasePanel
        jobId={jobId}
        testCase={c}
        editable={!jobRunning && v.is_latest}
        lockNote={lockNote}
        requirements={requirements}
        groups={groups}
        onClose={onClose}
        onSaved={(_, message) => {
          setNotice(message);
          qc.invalidateQueries({ queryKey: ["plan", jobId] });
          qc.invalidateQueries({ queryKey: ["versions", jobId] });
          qc.invalidateQueries({ queryKey: ["suite-file", jobId] });
        }}
      />
    </>
  );
}
