import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Gap } from "../api/client";

const SEV: Record<string, string> = {
  high: "bg-red-50 text-red-700 ring-red-200",
  medium: "bg-amber-50 text-amber-800 ring-amber-200",
  low: "bg-slate-50 text-slate-600 ring-slate-200",
};

function GapRow({ gap }: { gap: Gap }) {
  const qc = useQueryClient();
  const [answer, setAnswer] = useState(gap.answer ?? "");
  const save = useMutation({
    mutationFn: (body: Partial<Pick<Gap, "answer" | "status">>) => api.updateGap(gap.id, body),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["gaps", gap.job_id] }),
  });
  const done = gap.status !== "open";
  return (
    <li className={`p-4 ${done ? "bg-slate-50/60" : ""}`}>
      <div className="flex items-start gap-2">
        <span className={`mt-0.5 rounded-full px-2 py-0.5 text-[11px] font-medium uppercase ring-1 ring-inset ${SEV[gap.severity]}`}>
          {gap.severity}
        </span>
        <div className="min-w-0 flex-1">
          <p className={`text-sm font-medium ${done ? "text-slate-500" : "text-slate-900"}`}>{gap.question}</p>
          {gap.why && <p className="mt-0.5 text-xs text-slate-500">{gap.why}</p>}
          {gap.source_ref && <p className="mt-0.5 text-xs text-slate-400">PRD {gap.source_ref}</p>}
        </div>
      </div>
      {gap.status === "ignored" ? (
        <div className="mt-2 flex items-center gap-2 pl-14 text-xs text-slate-500">
          Ignored
          <button className="text-indigo-600 hover:underline" onClick={() => save.mutate({ status: "open" })}>
            Undo
          </button>
        </div>
      ) : (
        <div className="mt-2 flex gap-2 pl-14">
          <input
            className="input py-1.5"
            placeholder="Answer from the PM…"
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && answer.trim() && save.mutate({ answer })}
          />
          <button
            className="btn-primary py-1.5"
            disabled={save.isPending || answer.trim() === (gap.answer ?? "")}
            onClick={() => save.mutate({ answer })}
          >
            {gap.status === "answered" ? "Update" : "Save"}
          </button>
          {gap.status === "open" && (
            <button className="btn-secondary py-1.5" onClick={() => save.mutate({ status: "ignored" })}>
              Ignore
            </button>
          )}
        </div>
      )}
    </li>
  );
}

export function GapsPanel({ jobId }: { jobId: string }) {
  const { data: gaps = [] } = useQuery({ queryKey: ["gaps", jobId], queryFn: () => api.gaps(jobId) });
  if (!gaps.length) return null;
  const open = gaps.filter((g) => g.status === "open").length;
  return (
    <div className="card overflow-hidden">
      <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
        <div>
          <h3 className="text-sm font-semibold">PRD gaps</h3>
          <p className="text-xs text-slate-500">
            Questions to answer before the test plan is written. Answers are used when step 2 or 3 runs again.
          </p>
        </div>
        <span className="text-xs font-medium text-slate-600">
          {open} open of {gaps.length}
        </span>
      </div>
      <ul className="max-h-[420px] divide-y divide-slate-100 overflow-y-auto">
        {gaps.map((g) => (
          <GapRow key={`${g.id}-${g.answer ?? ""}-${g.status}`} gap={g} />
        ))}
      </ul>
    </div>
  );
}
