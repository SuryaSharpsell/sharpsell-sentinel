import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type TestData } from "../api/client";
import { ErrorNote, Spinner } from "./ui";

type Row = { name: string; kind: "value" | "list"; value: string; list: string; cases: Record<string, string> };

const toRows = (d: TestData): Row[] =>
  d.vars.map((v) => ({ name: v.name, kind: v.kind === "list" ? "list" : "value", value: v.value, list: v.list.join("\n"), cases: { ...v.cases } }));

/** The values behind the flows' ${VARIABLES} for this job's environment. A list hands out one unused entry per
 *  flow per run (a brand-new phone number each time); a value is the same everywhere. */
export function TestDataCard({ jobId, defaultOpen = false }: { jobId: string; defaultOpen?: boolean }) {
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["testdata", jobId], queryFn: () => api.testData(jobId) });
  const [rows, setRows] = useState<Row[]>([]);
  const [open, setOpen] = useState(defaultOpen);
  const [extra, setExtra] = useState("");
  const [perCase, setPerCase] = useState<Record<string, boolean>>({});
  useEffect(() => { if (data) setRows(toRows(data)); }, [data]);
  const save = useMutation({
    mutationFn: () => {
      const values: Record<string, string> = {};
      const lists: Record<string, string[]> = {};
      const cases: Record<string, Record<string, string>> = {};
      for (const r of rows) {
        for (const [tc, v] of Object.entries(r.cases)) if (v.trim()) (cases[tc] ??= {})[r.name] = v.trim();
        if (r.kind === "list") {
          const items = r.list.split(/[\n,]/).map((x) => x.trim()).filter(Boolean);
          if (items.length) lists[r.name] = items;
        } else if (r.value.trim()) values[r.name] = r.value.trim();
      }
      return api.saveTestData(jobId, { values, lists, cases });
    },
    onSuccess: (d) => { qc.setQueryData(["testdata", jobId], d); setRows(toRows(d)); },
  });
  if (error) return <ErrorNote error={error} />;
  if (!data) return <div className="card flex justify-center py-6 text-slate-400"><Spinner className="h-5 w-5" /></div>;
  if (!data.vars.length) return null;
  const meta = Object.fromEntries(data.vars.map((v) => [v.name, v]));
  const set = (i: number, patch: Partial<Row>) => setRows((rs) => rs.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const n = data.missing.length;
  const short = data.vars.filter((v) => v.short > 0);
  return (
    <div className="card overflow-hidden">
      <button className="flex w-full items-center justify-between gap-3 border-b border-slate-100 px-4 py-2.5 text-left" onClick={() => setOpen((o) => !o)}>
        <span>
          <span className="text-sm font-semibold">Test data · {data.env}</span>
          <span className={`ml-2 text-xs ${n ? "text-red-700" : "text-emerald-700"}`}>
            {n ? `${n} variable${n === 1 ? "" : "s"} without a value: flows that need ${n === 1 ? "it" : "them"} are blocked, not run` : `all ${data.vars.length} variables set`}
          </span>
        </span>
        <span className="flex items-center gap-2">
          {short.length > 0 && (
            <span className="rounded bg-amber-50 px-1.5 py-0.5 text-[11px] text-amber-800">
              {short.map((v) => `${v.name}: ${v.short} more needed`).join(" · ")}
            </span>
          )}
          <span className="text-xs text-slate-400">{open ? "▾" : "▸"}</span>
        </span>
      </button>
      {open && (
        <div className="space-y-2 px-4 py-3">
          <p className="text-xs text-slate-500">
            The values behind <span className="font-mono">${"{"}R_PHONE{"}"}</span> and the like, for {data.env}. A <b>value</b> is the same in every flow.
            A <b>list</b> gives each flow in each run its own unused entry, never reused: use it for numbers that must be new to the
            backend. <b>Per case</b> gives one case its own value (a number in a particular state, from its preconditions); it wins over both.
            The value <span className="font-mono">@random_phone</span> makes a new random 10-digit number for each flow on every run (for
            "not in the DB" cases; never for a flow that sends a real message). Kept by Test Pilot (data/testdata/{data.env}.json), never in the app repo; each run writes them into its own copy of the flows.
          </p>
          <ul className="divide-y divide-slate-100">
            {rows.map((r, i) => {
              const m = meta[r.name];
              const missing = data.missing.includes(r.name);
              return (
                <li key={r.name} className="grid gap-2 py-2 sm:grid-cols-[200px_1fr]">
                  <div className="min-w-0">
                    <p className={`font-mono text-sm ${missing ? "text-red-700" : "text-slate-800"}`}>{r.name}</p>
                    <p className="truncate text-[11px] text-slate-500" title={m?.used_by.join(", ")}>
                      {m?.used_by.length ? `${m.used_by.length} flow${m.used_by.length === 1 ? "" : "s"}: ${m.used_by.slice(0, 3).join(", ")}${m.used_by.length > 3 ? "…" : ""}` : "not used by this job's flows"}
                    </p>
                    <div className="mt-1 flex gap-1 text-[11px]">
                      {(["value", "list"] as const).map((k) => (
                        <button key={k} className={`rounded px-1.5 py-0.5 ${r.kind === k ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-600"}`} onClick={() => set(i, { kind: k })}>
                          {k === "value" ? "one value" : "list"}
                        </button>
                      ))}
                    </div>
                  </div>
                  <div className="min-w-0 space-y-1.5">
                  {r.kind === "value" ? (
                    <input className="input font-mono text-sm" value={r.value} placeholder={missing ? "No value yet" : ""} onChange={(e) => set(i, { value: e.target.value })} />
                  ) : (
                    <div>
                      <textarea className="input font-mono text-xs" rows={3} value={r.list} placeholder="One per line: 9000000101" onChange={(e) => set(i, { list: e.target.value })} />
                      <p className="mt-0.5 text-[11px] text-slate-500">
                        {r.list.split(/[\n,]/).filter((x) => x.trim()).length} left{m?.used ? ` · ${m.used} used` : ""}
                        {m && m.draws > 0 && ` · ${m.draws} flow${m.draws === 1 ? "" : "s"} take one each run`}
                        {m && m.short > 0 && <span className="text-amber-700"> · {m.short} more needed for one full run</span>}
                      </p>
                    </div>
                  )}
                  {(() => {
                    const own = Object.entries(r.cases).filter(([, v]) => v.trim());
                    if (!own.length) return null;
                    const groups: Record<string, string[]> = {};
                    for (const [tc, v] of own) (groups[v.trim()] ??= []).push(tc);
                    return (
                      <ul className="space-y-0.5 text-[11px] text-slate-600">
                        {Object.entries(groups).map(([v, tcs]) => (
                          <li key={v}>
                            <span className="font-mono text-slate-800">{v}</span>
                            {v === "@random_phone" && <span className="text-slate-500"> (a new random number each run)</span>} for{" "}
                            <span className="font-mono text-brand-700">{tcs.join(", ")}</span>
                          </li>
                        ))}
                      </ul>
                    );
                  })()}
                  {m && m.used_by.length > 0 && (
                    <div>
                      <button className="text-[11px] text-brand-600 hover:underline" onClick={() => setPerCase((s) => ({ ...s, [r.name]: !s[r.name] }))}>
                        {perCase[r.name] ? "▾" : "▸"} Per case ({Object.values(r.cases).filter((v) => v.trim()).length} of {m.used_by.length} have their own value
                        {m.unset.length > 0 && <span className="text-red-700"> · {m.unset.length} with no value</span>})
                      </button>
                      {perCase[r.name] && (
                        <ul className="mt-1 space-y-1.5 rounded-lg bg-slate-50 p-2">
                          {m.used_by.map((tc) => {
                            const info = data.case_info[tc];
                            const unset = m.unset.includes(tc) && !(r.cases[tc] ?? "").trim();
                            return (
                              <li key={tc} className="grid gap-1 sm:grid-cols-[1fr_200px] sm:items-start">
                                <div className="min-w-0 text-[11px]">
                                  <span className={`font-mono ${unset ? "text-red-700" : "text-brand-700"}`}>{tc}</span>{" "}
                                  <span className="text-slate-700">{info?.title}</span>
                                  {info?.preconditions && <p className="whitespace-pre-wrap text-slate-500">{info.preconditions}</p>}
                                </div>
                                <div>
                                <input className="input py-1 font-mono text-xs" value={r.cases[tc] ?? ""}
                                  placeholder={r.kind === "list" ? "next from the list" : r.value ? `shared: ${r.value}` : "no value"}
                                  onChange={(e) => set(i, { cases: { ...r.cases, [tc]: e.target.value } })} />
                                {m.last[tc] && (
                                  <p className="mt-0.5 font-mono text-[10px] text-slate-500" title={m.last[tc].at ?? ""}>
                                    last: {m.last[tc].value}{m.last[tc].run ? ` (run ${m.last[tc].run})` : ""}
                                  </p>
                                )}
                                {!m.last[tc] && (r.cases[tc] ?? "").trim() === "@random_phone" && (
                                  <p className="mt-0.5 text-[10px] text-slate-400">made when the flow runs</p>
                                )}
                                </div>
                              </li>
                            );
                          })}
                        </ul>
                      )}
                    </div>
                  )}
                  </div>
                </li>
              );
            })}
          </ul>
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <input className="input w-48 font-mono text-xs" placeholder="ADD_VARIABLE" value={extra} onChange={(e) => setExtra(e.target.value.toUpperCase())} />
            <button className="btn-secondary px-2 py-1 text-xs" disabled={!/^[A-Z][A-Z0-9_]*$/.test(extra) || rows.some((r) => r.name === extra)}
              onClick={() => { setRows((rs) => [...rs, { name: extra, kind: "value", value: "", list: "", cases: {} }]); setExtra(""); }}>
              Add
            </button>
            <button className="btn-primary ml-auto px-3 py-1.5 text-xs" disabled={save.isPending} onClick={() => save.mutate()}>
              {save.isPending ? "Saving…" : "Save test data"}
            </button>
          </div>
          <ErrorNote error={save.error} />
        </div>
      )}
    </div>
  );
}
