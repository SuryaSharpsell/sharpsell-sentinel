import type { TestCase } from "../api/client";
import { PLATFORM_LABEL, PRIORITIES, PriorityBadge, TypeBadge } from "./caseMeta";

const PRIO_SELECT: Record<string, string> = {
  P0: "bg-red-600 text-white",
  P1: "bg-orange-100 text-orange-800",
  P2: "bg-slate-100 text-slate-700",
  P3: "bg-slate-50 text-slate-500 ring-1 ring-inset ring-slate-200",
};

export function TestCaseTable({
  cases,
  approved,
  selected,
  onSelect,
  onPriority,
  savingId,
}: {
  cases: TestCase[];
  approved: boolean;
  selected: number | null;
  onSelect: (id: number) => void;
  onPriority?: (c: TestCase, priority: string) => void; // set: the priority is a dropdown in the row
  savingId?: number | null;
}) {
  return (
    <div className="card overflow-x-auto">
      <table className="w-full min-w-[960px] text-left text-sm">
        <thead className="border-b border-slate-200 bg-slate-50 text-xs font-medium uppercase tracking-wide text-slate-500">
          <tr>
            <th className="px-3 py-2.5">ID</th>
            <th className="px-3 py-2.5">Title</th>
            <th className="px-3 py-2.5">Feature</th>
            <th className="px-3 py-2.5">Requirement</th>
            <th className="px-3 py-2.5">Priority</th>
            <th className="px-3 py-2.5">Type</th>
            <th className="px-3 py-2.5">Reason</th>
            <th className="px-3 py-2.5">Platforms</th>
            <th className="px-3 py-2.5">Status</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {cases.map((c) => (
            <tr
              key={c.id}
              onClick={() => onSelect(c.id)}
              className={`cursor-pointer align-top hover:bg-brand-50/40 ${selected === c.id ? "bg-brand-50/70" : ""}`}
            >
              <td className="whitespace-nowrap px-3 py-2.5 font-mono text-xs text-brand-700">{c.tc_id}</td>
              <td className="px-3 py-2.5 font-medium text-slate-900">
                {c.title}
                {c.origin === "suggested" && (
                  <span className="ml-2 rounded-full bg-violet-50 px-2 py-0.5 text-[11px] font-medium text-violet-700" title={c.notes}>
                    suggested: missing from your cases
                  </span>
                )}
                {c.admin && (
                  <span className={`ml-2 rounded-full px-2 py-0.5 text-[11px] font-medium ${c.admin.problems.length ? "bg-red-50 text-red-700" : "bg-slate-100 text-slate-600"}`}
                    title={[c.admin.settings, ...c.admin.problems].filter(Boolean).join("\n")}>
                    {c.admin.problems.length ? "admin line can't be used" : "admin setting"}
                  </span>
                )}
              </td>
              <td className="whitespace-nowrap px-3 py-2.5 text-xs text-slate-700">{c.group || <span className="text-slate-400">–</span>}</td>
              <td className="px-3 py-2.5">
                <div className="flex flex-col gap-0.5 font-mono text-xs text-slate-600">
                  {c.requirement_ids.length ? c.requirement_ids.map((r) => <span key={r}>{r}</span>) : <span className="text-slate-400">–</span>}
                </div>
              </td>
              <td className="px-3 py-2.5">
                {onPriority ? (
                  <select
                    aria-label={`Priority of ${c.tc_id}`}
                    title="Change the priority. The flow's YAML tag follows, and an approved plan stays approved."
                    className={`cursor-pointer rounded border-0 py-0.5 pl-1.5 pr-6 text-xs font-semibold tabular-nums focus:ring-2 focus:ring-brand-300 ${PRIO_SELECT[c.priority] ?? "bg-slate-100"}`}
                    value={c.priority}
                    disabled={savingId === c.id}
                    onClick={(e) => e.stopPropagation()}
                    onChange={(e) => onPriority(c, e.target.value)}
                  >
                    {!c.priority && <option value="">–</option>}
                    {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
                  </select>
                ) : (
                  <PriorityBadge priority={c.priority} />
                )}
              </td>
              <td className="px-3 py-2.5">
                <TypeBadge type={c.type} />
              </td>
              <td className="max-w-[280px] px-3 py-2.5 text-xs text-slate-600">
                <span className="line-clamp-2">{c.reason}</span>
              </td>
              <td className="whitespace-nowrap px-3 py-2.5 text-xs text-slate-600">
                {c.platforms.map((p) => PLATFORM_LABEL[p] ?? p).join(" · ") || "–"}
              </td>
              <td className="px-3 py-2.5">
                <span
                  className={`rounded-full px-2 py-0.5 text-xs font-medium ${
                    approved ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-600"
                  }`}
                >
                  {approved ? "Approved" : "Draft"}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
