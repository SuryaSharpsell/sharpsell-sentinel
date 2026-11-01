import { Fragment, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type DiffRow, type PlanVersion, type Requirement } from "../api/client";
import { FIELD_LABEL, PriorityBadge, TypeBadge, fieldText } from "./caseMeta";
import { ErrorNote, Spinner } from "./ui";

const GROUP_STYLE: Record<DiffRow["group"], { row: string; pill: string; label: string }> = {
  added: { row: "bg-emerald-50/60", pill: "bg-emerald-100 text-emerald-800", label: "Added" },
  removed: { row: "bg-red-50/60 text-slate-500 line-through decoration-red-300", pill: "bg-red-100 text-red-800", label: "Removed" },
  changed: { row: "", pill: "bg-amber-100 text-amber-800", label: "Changed" },
  unchanged: { row: "text-slate-500", pill: "bg-slate-100 text-slate-600", label: "Same" },
};

const COLS = ["tc_id", "title", "requirement_ids", "priority", "type", "platforms", "steps", "expected"] as const;

export const versionLabel = (v: PlanVersion) =>
  `${v.label} · ${v.source === "uploaded" ? "uploaded" : v.source === "ai" ? "AI plan" : "edited"}${v.approved_at ? " · approved" : ""}`;

export function DiffView({
  jobId,
  versions,
  from,
  to,
  onChange,
  requirements,
  onClose,
}: {
  jobId: string;
  versions: PlanVersion[];
  from: string;
  to: string;
  onChange: (from: string, to: string) => void;
  requirements: Requirement[];
  onClose: () => void;
}) {
  const [view, setView] = useState<"cases" | "coverage">("cases");
  const [showSame, setShowSame] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const { data: d, error, isFetching } = useQuery({
    queryKey: ["diff", jobId, from, to],
    queryFn: () => api.diff(jobId, from, to),
  });
  const uploaded = versions.find((v) => v.source === "uploaded");
  const firstAi = [...versions].reverse().find((v) => v.source === "ai");
  const sorted = [...versions].sort((a, b) => a.version_no - b.version_no);
  const latest = sorted[sorted.length - 1];
  const prev = sorted[sorted.length - 2];

  const rows = d?.rows.filter((r) => showSame || r.group !== "unchanged") ?? [];
  const reqTitle = (id: string) => requirements.find((r) => r.req_id === id)?.title ?? "";

  return (
    <div className="space-y-4">
      <div className="card flex flex-wrap items-end gap-3 p-4">
        <div>
          <label className="label">From</label>
          <VersionSelect versions={versions} value={from} onChange={(v) => onChange(v, to)} />
        </div>
        <span className="pb-2 text-slate-400">→</span>
        <div>
          <label className="label">To</label>
          <VersionSelect versions={versions} value={to} onChange={(v) => onChange(from, v)} />
        </div>
        <div className="flex flex-wrap gap-2 pb-0.5">
          {uploaded && firstAi && (
            <button className="btn-secondary py-1.5 text-xs" onClick={() => onChange(String(uploaded.version_no), String(firstAi.version_no))}>
              Uploaded vs AI plan
            </button>
          )}
          {prev && (
            <button className="btn-secondary py-1.5 text-xs" onClick={() => onChange(String(prev.version_no), String(latest.version_no))}>
              Previous vs latest
            </button>
          )}
        </div>
        <div className="ml-auto flex gap-2 pb-0.5">
          <a className="btn-secondary py-1.5" href={api.exportUrl(jobId, "xlsx", to, from)}>
            Download comparison (XLSX)
          </a>
          <button className="btn-secondary py-1.5" onClick={onClose}>
            Close compare
          </button>
        </div>
      </div>

      <ErrorNote error={error} />
      {!d ? (
        <div className="flex justify-center py-10 text-slate-400">
          <Spinner className="h-5 w-5" />
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p className="flex flex-wrap items-center gap-2 text-sm">
              <span className="font-medium text-slate-800">
                {d.from.label} → {d.to.label}:
              </span>
              {(["added", "removed", "changed", "unchanged"] as const).map((g) => (
                <span key={g} className={`rounded-full px-2 py-0.5 text-xs font-medium ${GROUP_STYLE[g].pill}`}>
                  {d.summary[g]} {g}
                </span>
              ))}
              {isFetching && <Spinner className="h-3.5 w-3.5 text-slate-400" />}
            </p>
            <div className="flex items-center gap-1 rounded-lg bg-slate-100 p-0.5 text-sm">
              {(["cases", "coverage"] as const).map((v) => (
                <button
                  key={v}
                  onClick={() => setView(v)}
                  className={`rounded-md px-3 py-1 ${view === v ? "bg-white font-medium text-slate-900 shadow-sm" : "text-slate-500"}`}
                >
                  {v === "cases" ? "Test cases" : "Requirement coverage"}
                </button>
              ))}
            </div>
          </div>

          {view === "cases" ? (
            <div className="card overflow-x-auto">
              <div className="flex items-center justify-between border-b border-slate-100 px-3 py-2 text-xs text-slate-500">
                <span>Changed cells are highlighted. Click a row to see old and new side by side.</span>
                <label className="flex items-center gap-1.5">
                  <input type="checkbox" checked={showSame} onChange={(e) => setShowSame(e.target.checked)} />
                  Show unchanged ({d.summary.unchanged})
                </label>
              </div>
              <table className="w-full min-w-[1000px] text-left text-sm">
                <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-3 py-2">Change</th>
                    {COLS.map((c) => (
                      <th key={c} className="px-3 py-2">
                        {FIELD_LABEL[c]}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.map((r) => {
                    const key = `${r.group}-${r.tc_id}-${r.old?.id ?? ""}-${r.new?.id ?? ""}`;
                    const c = r.new ?? r.old!;
                    return (
                      <Fragment key={key}>
                        <tr className={`cursor-pointer align-top hover:bg-slate-50 ${GROUP_STYLE[r.group].row}`} onClick={() => setOpen(open === key ? null : key)}>
                          <td className="px-3 py-2">
                            <span className={`rounded-full px-2 py-0.5 text-xs font-medium no-underline ${GROUP_STYLE[r.group].pill}`}>
                              {GROUP_STYLE[r.group].label}
                            </span>
                          </td>
                          {COLS.map((f) => {
                            const hl = r.group === "changed" && r.changed_fields.includes(f);
                            return (
                              <td key={f} className={`px-3 py-2 ${hl ? "bg-amber-100/80" : ""} ${f === "tc_id" ? "whitespace-nowrap font-mono text-xs" : ""}`}>
                                {f === "priority" ? (
                                  <PriorityBadge priority={c.priority} />
                                ) : f === "type" ? (
                                  <TypeBadge type={c.type} />
                                ) : f === "steps" ? (
                                  <span className="text-xs">{c.steps.length} steps</span>
                                ) : (
                                  <span className={f === "expected" ? "line-clamp-2 text-xs" : f === "requirement_ids" ? "font-mono text-xs" : ""}>
                                    {fieldText(c, f)}
                                  </span>
                                )}
                                {f === "tc_id" && r.group === "changed" && r.old && r.old.tc_id !== c.tc_id && (
                                  <span className="block text-[11px] text-slate-400">was {r.old.tc_id}</span>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                        {open === key && (
                          <tr>
                            <td colSpan={COLS.length + 1} className="bg-slate-50 px-3 py-3">
                              <SideBySide row={r} fromLabel={d.from.label} toLabel={d.to.label} />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                  {!rows.length && (
                    <tr>
                      <td colSpan={COLS.length + 1} className="px-3 py-8 text-center text-sm text-slate-500">
                        No differences between {d.from.label} and {d.to.label}.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2">
                <ReqList
                  title={`Covered in ${d.to.label}, not in ${d.from.label}`}
                  tone="good"
                  ids={d.coverage.gained}
                  reqTitle={reqTitle}
                  empty="None"
                />
                <ReqList
                  title={`Covered in ${d.from.label}, not in ${d.to.label}`}
                  tone="bad"
                  ids={d.coverage.lost}
                  reqTitle={reqTitle}
                  empty="None — no requirement lost its cases"
                />
              </div>
              <div className="card overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-3 py-2">Requirement</th>
                      <th className="px-3 py-2">Cases in {d.from.label}</th>
                      <th className="px-3 py-2">Cases in {d.to.label}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {Object.entries(d.coverage.by_requirement).map(([req, v]) => (
                      <tr key={req} className="align-top">
                        <td className="px-3 py-2">
                          <span className="font-mono text-xs text-indigo-700">{req}</span>
                          <span className="ml-2 text-slate-700">{reqTitle(req)}</span>
                        </td>
                        <td className={`px-3 py-2 font-mono text-xs ${v.from.length ? "text-slate-600" : "text-red-600"}`}>{v.from.join(", ") || "none"}</td>
                        <td className={`px-3 py-2 font-mono text-xs ${v.to.length ? "text-slate-600" : "text-red-600"}`}>{v.to.join(", ") || "none"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}

function VersionSelect({ versions, value, onChange }: { versions: PlanVersion[]; value: string; onChange: (v: string) => void }) {
  return (
    <select className="input w-64 py-1.5" value={value} onChange={(e) => onChange(e.target.value)}>
      {versions.map((v) => (
        <option key={v.id} value={String(v.version_no)}>
          {versionLabel(v)}
        </option>
      ))}
    </select>
  );
}

function SideBySide({ row, fromLabel, toLabel }: { row: DiffRow; fromLabel: string; toLabel: string }) {
  const fields = ["tc_id", "title", "requirement_ids", "priority", "type", "reason", "platforms", "preconditions", "steps", "expected", "test_data", "fixtures", "automation_path", "notes"];
  return (
    <div className="grid grid-cols-[150px_1fr_1fr] gap-x-3 gap-y-1 text-sm">
      <span />
      <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">{fromLabel}</span>
      <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">{toLabel}</span>
      {fields.map((f) => {
        const a = fieldText(row.old, f);
        const b = fieldText(row.new, f);
        if (!a && !b) return null;
        const diff = row.old && row.new && a !== b;
        return (
          <Fragment key={f}>
            <span className="pt-1 text-xs font-medium text-slate-500">{FIELD_LABEL[f]}</span>
            <span className={`whitespace-pre-wrap rounded px-2 py-1 ${diff || !row.new ? "bg-red-50 text-red-900" : "text-slate-600"}`}>{a || "–"}</span>
            <span className={`whitespace-pre-wrap rounded px-2 py-1 ${diff || !row.old ? "bg-emerald-50 text-emerald-900" : "text-slate-600"}`}>{b || "–"}</span>
          </Fragment>
        );
      })}
    </div>
  );
}

function ReqList({ title, ids, tone, reqTitle, empty }: { title: string; ids: string[]; tone: "good" | "bad"; reqTitle: (id: string) => string; empty: string }) {
  return (
    <div className={`card p-4 ${ids.length ? (tone === "good" ? "border-emerald-200" : "border-red-200") : ""}`}>
      <h4 className="text-sm font-semibold">{title}</h4>
      {ids.length ? (
        <ul className="mt-2 space-y-1 text-sm">
          {ids.map((id) => (
            <li key={id}>
              <span className={`font-mono text-xs ${tone === "good" ? "text-emerald-700" : "text-red-700"}`}>{id}</span>
              <span className="ml-2 text-slate-700">{reqTitle(id)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className="mt-1 text-sm text-slate-500">{empty}</p>
      )}
    </div>
  );
}
