import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type TestData, type TestDataVar } from "../api/client";
import { TestDataCard } from "../components/TestDataCard";
import { Empty, ErrorNote, Spinner } from "../components/ui";

/** Stage 4: ask for test data the way a tester thinks about it, one test case at a time. Each case shows what it
 *  says about its data (preconditions, test data) next to a field for each value its flow types, with how the
 *  flow uses it ("Step 2: Search and pick recipient with phone number R_PHONE"). A value can be this case's own,
 *  shared by every case that uses the variable, the next number from a list, or a new random number each run. */

type Mode = "own" | "shared" | "list" | "random";
type Edit = { mode: Mode; value: string };
type Edits = Record<string, Record<string, Edit>>; // tc -> variable -> edit

const RANDOM = "@random_phone";
const phoneLike = (name: string) => /PHONE|MOBILE|NUMBER/.test(name);

function initial(v: TestDataVar, tc: string): Edit {
  const own = (v.cases[tc] ?? "").trim();
  if (own === RANDOM) return { mode: "random", value: "" };
  if (own) return { mode: "own", value: own };
  if (v.kind === "list" && v.list.length) return { mode: "list", value: "" };
  if (v.kind === "value" && v.value) return { mode: "shared", value: v.value };
  return { mode: "own", value: "" };
}

function filled(e: Edit, v: TestDataVar): boolean {
  if (e.mode === "random") return true;
  if (e.mode === "list") return v.list.length > 0;
  return e.value.trim() !== "";
}

/** Values a case's own text suggests: 10-digit numbers, links, quoted text. */
function suggestions(text: string): string[] {
  const out = new Set<string>();
  for (const m of text.matchAll(/(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)/g)) out.add(m[0].replace(/\D/g, "").slice(-10));
  for (const m of text.matchAll(/https?:\/\/[^\s)"']+/g)) out.add(m[0]);
  for (const m of text.matchAll(/["“']([^"”'\n]{2,60})["”']/g)) if (!/^\$\{/.test(m[1])) out.add(m[1]);
  return [...out].slice(0, 6);
}

/** Text with variable names shown as chips (and ${NAME} written as NAME). */
function Marked({ text, names }: { text: string; names: string[] }) {
  if (!names.length) return <>{text}</>;
  const rx = new RegExp(`\\$\\{\\s*(${names.join("|")})[^}]*\\}|\\b(${names.join("|")})\\b`, "g");
  const parts: ReactNode[] = [];
  let at = 0;
  for (const m of text.matchAll(rx)) {
    parts.push(text.slice(at, m.index));
    parts.push(<span key={m.index} className="rounded bg-brand-50 px-1 font-mono text-[0.85em] font-semibold text-brand-700">{m[1] ?? m[2]}</span>);
    at = (m.index ?? 0) + m[0].length;
  }
  parts.push(text.slice(at));
  return <>{parts.map((p, i) => <Fragment key={i}>{p}</Fragment>)}</>;
}

export default function JobTestData({ jobId, jobRunning }: { jobId: string; jobRunning: boolean }) {
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["testdata", jobId], queryFn: () => api.testData(jobId) });
  const [view, setView] = useState<"case" | "variable">("case");
  const [edits, setEdits] = useState<Edits>({});
  const [sel, setSel] = useState<string | null>(null);
  const [filter, setFilter] = useState<"todo" | "all">("todo");
  const [q, setQ] = useState("");

  const vars = useMemo(() => Object.fromEntries((data?.vars ?? []).map((v) => [v.name, v])), [data]);
  const cases = useMemo(() => Object.keys(data?.case_info ?? {}).sort(), [data]);
  // a "Same for all" value typed on one case counts for every case without its own value, before it's saved
  const pendingShared = (name: string): string | null => {
    for (const byVar of Object.values(edits)) if (byVar[name]?.mode === "shared") return byVar[name].value;
    return null;
  };
  const edit = (tc: string, name: string): Edit => {
    if (edits[tc]?.[name]) return edits[tc][name];
    const base = initial(vars[name], tc);
    const shared = pendingShared(name);
    return shared !== null && (base.mode === "shared" || (base.mode === "own" && !base.value)) ? { mode: "shared", value: shared } : base;
  };
  const needsOf = (tc: string) => Object.keys(data?.case_info[tc]?.needs ?? {}).filter((n) => vars[n]);
  const ready = (tc: string) => needsOf(tc).every((n) => filled(edit(tc, n), vars[n]));
  const dirty = Object.values(edits).some((m) => Object.keys(m).length > 0);

  useEffect(() => {
    if (data && !sel) setSel(cases.find((tc) => !ready(tc)) ?? cases[0] ?? null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);

  const save = useMutation({
    mutationFn: (d: TestData) => api.saveTestData(jobId, body(d, edits)),
    onSuccess: (d) => {
      qc.setQueryData(["testdata", jobId], d);
      qc.invalidateQueries({ queryKey: ["job", jobId] });
      setEdits({});
    },
  });

  if (error) return <ErrorNote error={error} />;
  if (!data) return <div className="flex justify-center py-16 text-slate-400"><Spinner className="h-6 w-6" /></div>;
  if (!data.vars.length)
    return <Empty title="No test data needed">None of this job's flows types a value from test data. Once flows are written, any phone numbers, names or links they need show up here.</Empty>;

  const done = cases.filter(ready).length;
  const shown = cases.filter((tc) => (filter === "all" || !ready(tc)) && (!q || `${tc} ${data.case_info[tc].title}`.toLowerCase().includes(q.toLowerCase())));
  const setEdit = (tc: string, name: string, e: Edit) =>
    setEdits((all) => {
      const out: Edits = { ...all, [tc]: { ...all[tc], [name]: e } };
      if (e.mode === "shared") // one shared value per variable: keep every pending "Same for all" in step
        for (const [c, byVar] of Object.entries(out)) if (byVar[name]?.mode === "shared") out[c] = { ...byVar, [name]: e };
      return out;
    });
  const next = () => cases.find((tc) => tc !== sel && !ready(tc)) ?? null;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-2xl">
          <p className="eyebrow">Stage 4 · Test data · {data.env.toUpperCase()}</p>
          <h2 className="mt-1 text-2xl font-extrabold tracking-tight">Give each test case the data it types</h2>
          <p className="mt-1 text-sm text-slate-600">
            Flows type values like a recipient's phone number or a seller's name. Fill them in case by case, using what each test case
            says about its data. A case with a missing value is skipped in runs, not run with an empty field.
          </p>
        </div>
        <div className="flex rounded-full border border-slate-200 bg-white p-1 text-sm font-semibold">
          {(["case", "variable"] as const).map((k) => (
            <button key={k} onClick={() => setView(k)} className={`rounded-full px-4 py-1.5 ${view === k ? "bg-brand-600 text-white" : "text-slate-600 hover:text-brand-700"}`}>
              {k === "case" ? "By test case" : "By variable"}
            </button>
          ))}
        </div>
      </div>

      <div className="card flex flex-wrap items-center gap-4 px-5 py-3">
        <div className="min-w-[220px] flex-1">
          <div className="flex items-baseline justify-between text-sm">
            <span className="font-bold">{done} of {cases.length} cases ready</span>
            <span className="text-slate-500">{cases.length - done ? `${cases.length - done} still need values` : "Every case can run"}</span>
          </div>
          <div className="mt-1.5 h-2 overflow-hidden rounded-full bg-slate-100">
            <div className="h-full rounded-full bg-gradient-to-r from-brand-600 to-brand-400 transition-all" style={{ width: `${cases.length ? (done / cases.length) * 100 : 0}%` }} />
          </div>
        </div>
        {dirty && <span className="chip border-sun-300 bg-sun-50 text-amber-900">Unsaved changes</span>}
        <button className="btn-primary" disabled={!dirty || save.isPending || jobRunning} onClick={() => save.mutate(data)}
          title={jobRunning ? "Save when the job isn't running" : ""}>
          {save.isPending ? "Saving…" : "Save test data"}
        </button>
      </div>
      <ErrorNote error={save.error} />

      {view === "variable" ? (
        <TestDataCard jobId={jobId} defaultOpen />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[320px_1fr]">
          <aside className="card flex max-h-[calc(100vh-240px)] flex-col overflow-hidden">
            <div className="space-y-2 border-b border-slate-100 p-3">
              <input className="input py-1.5" placeholder="Search cases" value={q} onChange={(e) => setQ(e.target.value)} />
              <div className="flex gap-1 text-xs font-semibold">
                {(["todo", "all"] as const).map((f) => (
                  <button key={f} onClick={() => setFilter(f)} className={`rounded-full px-3 py-1 ${filter === f ? "bg-plum-900 text-white" : "bg-slate-100 text-slate-600"}`}>
                    {f === "todo" ? `Needs values (${cases.length - done})` : `All (${cases.length})`}
                  </button>
                ))}
              </div>
            </div>
            <ul className="flex-1 overflow-y-auto p-1.5">
              {shown.map((tc) => {
                const n = needsOf(tc);
                const left = n.filter((name) => !filled(edit(tc, name), vars[name])).length;
                return (
                  <li key={tc}>
                    <button onClick={() => setSel(tc)} className={`flex w-full items-start gap-2.5 rounded-xl px-3 py-2 text-left ${sel === tc ? "bg-brand-50 ring-1 ring-brand-200" : "hover:bg-slate-50"}`}>
                      <span className={`mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full ${left ? "bg-sun-400" : "bg-emerald-500"}`} />
                      <span className="min-w-0">
                        <span className="block font-mono text-xs font-semibold text-brand-700">{tc}</span>
                        <span className="block truncate text-sm text-slate-800">{data.case_info[tc].title}</span>
                        <span className="block text-xs text-slate-500">{left ? `${left} of ${n.length} value${n.length === 1 ? "" : "s"} missing` : `${n.length} value${n.length === 1 ? "" : "s"} set`}</span>
                      </span>
                    </button>
                  </li>
                );
              })}
              {!shown.length && <li className="px-3 py-8 text-center text-sm text-slate-500">{filter === "todo" ? "Every case has its values. 🎉" : "No case matches."}</li>}
            </ul>
          </aside>
          {sel && data.case_info[sel] ? (
            <CaseForm
              key={sel}
              tc={sel}
              data={data}
              names={needsOf(sel)}
              edit={(n) => edit(sel, n)}
              setEdit={(n, e) => setEdit(sel, n, e)}
              ready={ready(sel)}
              saving={save.isPending || jobRunning}
              onNext={() => {
                const n = next();
                if (dirty) save.mutate(data);
                if (n) setSel(n);
              }}
              hasNext={!!next()}
            />
          ) : (
            <Empty title="Pick a test case">Its values show here.</Empty>
          )}
        </div>
      )}
    </div>
  );
}

function CaseForm({ tc, data, names, edit, setEdit, ready, saving, onNext, hasNext }: {
  tc: string; data: TestData; names: string[]; edit: (n: string) => Edit; setEdit: (n: string, e: Edit) => void;
  ready: boolean; saving: boolean; onNext: () => void; hasNext: boolean;
}) {
  const info = data.case_info[tc];
  const vars = Object.fromEntries(data.vars.map((v) => [v.name, v]));
  const [steps, setSteps] = useState(false);
  const hints = suggestions([info.preconditions, info.test_data, ...info.steps].join("\n"));
  return (
    <section className="card overflow-hidden">
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-6 py-4">
        <div className="min-w-0">
          <p className="font-mono text-xs font-bold text-brand-700">{tc}</p>
          <h3 className="mt-0.5 text-lg font-bold leading-snug">{info.title}</h3>
        </div>
        <span className={`chip ${ready ? "border-emerald-200 bg-emerald-50 text-emerald-800" : "border-sun-300 bg-sun-50 text-amber-900"}`}>
          {ready ? "Ready to run" : "Needs values"}
        </span>
      </header>

      <div className="grid gap-0 xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <div className="space-y-4 border-b border-slate-100 bg-canvas/60 px-6 py-5 xl:border-b-0 xl:border-r">
          <p className="eyebrow text-slate-500">What the test case says</p>
          <Said label="Preconditions" text={info.preconditions} names={names} />
          <Said label="Test data" text={info.test_data} names={names} />
          {info.steps.length > 0 && (
            <div>
              <button className="text-xs font-semibold text-brand-700 hover:underline" onClick={() => setSteps((s) => !s)}>
                {steps ? "▾" : "▸"} Steps ({info.steps.length})
              </button>
              {steps && (
                <ol className="mt-1.5 list-decimal space-y-1 pl-5 text-sm text-slate-700">
                  {info.steps.map((s, i) => <li key={i}><Marked text={s} names={names} /></li>)}
                </ol>
              )}
            </div>
          )}
          {!info.preconditions && !info.test_data && !info.steps.length && <p className="text-sm text-slate-500">The case says nothing about its data.</p>}
        </div>

        <div className="divide-y divide-slate-100">
          {names.map((n) => (
            <Field key={n} tc={tc} v={vars[n]} how={info.needs[n] ?? []} e={edit(n)} set={(e) => setEdit(n, e)} hints={hints} />
          ))}
        </div>
      </div>

      <footer className="flex items-center justify-between gap-3 border-t border-slate-100 bg-white px-6 py-3">
        <p className="text-xs text-slate-500">Values are kept by Test Pilot for {data.env.toUpperCase()} only (never in the app repo).</p>
        <button className="btn-primary" disabled={saving} onClick={onNext}>
          {hasNext ? "Save and next case →" : "Save"}
        </button>
      </footer>
    </section>
  );
}

function Said({ label, text, names }: { label: string; text: string; names: string[] }) {
  if (!text?.trim()) return null;
  return (
    <div>
      <p className="text-xs font-semibold text-slate-500">{label}</p>
      <p className="mt-0.5 whitespace-pre-wrap text-sm leading-relaxed text-slate-800"><Marked text={text} names={names} /></p>
    </div>
  );
}

function Field({ tc, v, how, e, set, hints }: { tc: string; v: TestDataVar; how: string[]; e: Edit; set: (e: Edit) => void; hints: string[] }) {
  const others = v.used_by.filter((x) => x !== tc);
  const otherValues = [...new Set(Object.entries(v.cases).filter(([c, x]) => c !== tc && x.trim() && x !== RANDOM).map(([, x]) => x))].slice(0, 4);
  const last = v.last[tc];
  const modes: { k: Mode; label: string; title: string }[] = [
    { k: "own", label: "Only this case", title: "A value for this test case alone" },
    ...(v.kind !== "list" ? [{ k: "shared" as Mode, label: `Same for all ${v.used_by.length}`, title: `One value every case that uses ${v.name} gets: ${v.used_by.join(", ")}` }] : []),
    ...(v.kind === "list" ? [{ k: "list" as Mode, label: `Next new number (${v.list.length} left)`, title: "Each run takes an unused entry from the list, never reused" }] : []),
    ...(phoneLike(v.name) ? [{ k: "random" as Mode, label: "Random each run", title: "A new random 10-digit number every run: only for a number that must not exist yet, never one a real message is sent to" }] : []),
  ];
  const missing = !filled(e, v);
  return (
    <div className="px-6 py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-mono text-sm font-bold text-slate-900">{v.name}</p>
        {others.length > 0 && <p className="text-xs text-slate-500" title={others.join(", ")}>also used by {others.length} other case{others.length === 1 ? "" : "s"}</p>}
      </div>
      {how.length > 0 && (
        <ul className="mt-1 space-y-0.5">
          {how.map((h, i) => (
            <li key={i} className="flex gap-1.5 text-xs text-slate-600">
              <span className="text-brand-400">↳</span>
              <span><Marked text={h} names={[v.name]} /></span>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-2.5 flex flex-wrap gap-1.5">
        {modes.map((m) => (
          <button key={m.k} title={m.title}
            onClick={() => set({ mode: m.k, value: m.k === "shared" ? (e.mode === "shared" ? e.value : v.value || e.value) : m.k === "own" ? (e.mode === "own" ? e.value : "") : "" })}
            className={`rounded-full border px-3 py-1 text-xs font-semibold transition ${e.mode === m.k ? "border-brand-600 bg-brand-600 text-white" : "border-slate-200 bg-white text-slate-700 hover:border-brand-300"}`}>
            {m.label}
          </button>
        ))}
      </div>
      {(e.mode === "own" || e.mode === "shared") && (
        <>
          <input
            className={`input mt-2 font-mono ${missing ? "border-sun-400 bg-sun-50/40" : ""}`}
            value={e.value}
            placeholder={phoneLike(v.name) ? "10-digit number, e.g. 9876543210" : `Value for ${v.name}`}
            onChange={(x) => set({ ...e, value: x.target.value })}
          />
          {e.mode === "shared" && <p className="hint">Changes {v.name} for {v.used_by.length === 1 ? "this case" : `all ${v.used_by.length} cases that use it`}, unless a case has its own value.</p>}
          {(hints.length > 0 || otherValues.length > 0) && (
            <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
              <span className="text-slate-500">Use:</span>
              {hints.map((h) => (
                <button key={`h-${h}`} className="chip hover:border-brand-300 hover:text-brand-700" title="Found in the test case" onClick={() => set({ ...e, value: h })}>
                  <span className="text-[10px] text-brand-500">case</span> <span className="max-w-[220px] truncate font-mono">{h}</span>
                </button>
              ))}
              {otherValues.map((h) => (
                <button key={`o-${h}`} className="chip hover:border-brand-300 hover:text-brand-700" title="Another case's value for this variable" onClick={() => set({ ...e, value: h })}>
                  <span className="text-[10px] text-slate-400">other case</span> <span className="max-w-[220px] truncate font-mono">{h}</span>
                </button>
              ))}
            </div>
          )}
        </>
      )}
      {e.mode === "list" && <p className="hint">Each run takes the next unused number from the {v.name} list ({v.list.length} left). Add more under <b>By variable</b>.</p>}
      {e.mode === "random" && <p className="hint">A new random number is made for this case every run, so it is never in the database already.</p>}
      {last && <p className="mt-1.5 font-mono text-[11px] text-slate-500">last run used {last.value}{last.run ? ` (run ${last.run})` : ""}</p>}
    </div>
  );
}

/** The whole test data, with the edits applied, as the PUT body (it replaces values, lists and per-case values). */
function body(d: TestData, edits: Edits) {
  const values: Record<string, string> = {};
  const lists: Record<string, string[]> = {};
  const cases: Record<string, Record<string, string>> = {};
  for (const v of d.vars) {
    if (v.kind === "value" && v.value) values[v.name] = v.value;
    if (v.kind === "list") lists[v.name] = v.list;
    for (const [tc, x] of Object.entries(v.cases)) if (x.trim()) (cases[tc] ??= {})[v.name] = x.trim();
  }
  for (const [tc, byVar] of Object.entries(edits)) {
    for (const [name, e] of Object.entries(byVar)) {
      const own = (cases[tc] ??= {});
      delete own[name];
      if (e.mode === "own" && e.value.trim()) own[name] = e.value.trim();
      if (e.mode === "random") own[name] = RANDOM;
      if (e.mode === "shared" && e.value.trim() && !(name in lists)) values[name] = e.value.trim();
    }
  }
  return { values, lists, cases };
}
