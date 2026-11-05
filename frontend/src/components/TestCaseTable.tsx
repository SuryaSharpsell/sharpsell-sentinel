import type { TestCase } from "../api/client";
import { PLATFORM_LABEL, PriorityBadge, TypeBadge } from "./caseMeta";

export function TestCaseTable({
  cases,
  approved,
  selected,
  onSelect,
}: {
  cases: TestCase[];
  approved: boolean;
  selected: number | null;
  onSelect: (id: number) => void;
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
              className={`cursor-pointer align-top hover:bg-indigo-50/40 ${selected === c.id ? "bg-indigo-50/70" : ""}`}
            >
              <td className="whitespace-nowrap px-3 py-2.5 font-mono text-xs text-indigo-700">{c.tc_id}</td>
              <td className="px-3 py-2.5 font-medium text-slate-900">
                {c.title}
                {c.origin === "suggested" && (
                  <span className="ml-2 rounded-full bg-violet-50 px-2 py-0.5 text-[11px] font-medium text-violet-700" title={c.notes}>
                    suggested: missing from your cases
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
                <PriorityBadge priority={c.priority} />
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
