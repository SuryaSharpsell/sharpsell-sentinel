import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type FixItem } from "../api/client";
import { PLATFORM_LABEL } from "./caseMeta";
import { ErrorNote } from "./ui";

const LABEL: Record<FixItem["status"], { text: string; style: string }> = {
  queued: { text: "waiting", style: "bg-slate-100 text-slate-600" },
  running: { text: "working", style: "bg-brand-50 text-brand-700" },
  fixed: { text: "fixed", style: "bg-emerald-50 text-emerald-700" },
  not_reproduced: { text: "passed on its own", style: "bg-sky-50 text-sky-700" },
  blocked: { text: "couldn't fix", style: "bg-red-50 text-red-700" },
  cancelled: { text: "cancelled", style: "bg-slate-100 text-slate-500" },
  error: { text: "error", style: "bg-red-50 text-red-700" },
};

const open = (i: FixItem) => i.status === "queued" || i.status === "running";

/** The queue's items for this job (or everything, on the Suite page); polls while any is open. */
export function useFixes(jobId?: string) {
  return useQuery({
    queryKey: ["fixes", jobId ?? "all"],
    queryFn: () => api.fixes(jobId),
    refetchInterval: (q) => ((q.state.data ?? []).some(open) ? 3000 : false),
  });
}

export function FixChip({ item }: { item: FixItem }) {
  const l = LABEL[item.status];
  return <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${l.style}`}>{l.text}</span>;
}

/** "Fix with AI" on one failed result, or the state of its fix. */
export function FixButton({ resultId, items }: { resultId: number; items: FixItem[] }) {
  const qc = useQueryClient();
  const mine = items.find((i) => i.source_result_id === resultId);
  const fix = useMutation({
    mutationFn: () => api.fixResult(resultId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["fixes"] }),
  });
  if (mine)
    return (
      <span className="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-600">
        AI fix: <FixChip item={mine} />
        {mine.reason && !open(mine) && <span className="text-slate-500">{mine.reason}</span>}
      </span>
    );
  return (
    <span className="mt-1 block">
      <button className="btn-secondary px-2 py-1 text-xs" disabled={fix.isPending} onClick={() => fix.mutate()}
        title="Run it on its own first; if it still fails, the AI fixes it and it must pass twice on its own">
        {fix.isPending ? "Queuing…" : "Fix with AI"}
      </button>
      <ErrorNote error={fix.error} />
    </span>
  );
}

/** The fix queue: what's waiting, working and done, newest first. */
export function FixQueue({ jobId }: { jobId?: string }) {
  const qc = useQueryClient();
  const { data: items = [] } = useFixes(jobId);
  const cancel = useMutation({ mutationFn: (id: number) => api.cancelFix(id), onSuccess: () => qc.invalidateQueries({ queryKey: ["fixes"] }) });
  if (!items.length) return null;
  const n = items.filter(open).length;
  return (
    <div className="card overflow-hidden">
      <div className="border-b border-slate-100 px-4 py-2.5">
        <h3 className="text-sm font-semibold">Fix queue{n > 0 && <span className="ml-2 font-normal text-slate-500">{n} open</span>}</h3>
        <p className="text-xs text-slate-500">
          One at a time, on the device the failure was on. Each flow runs on its own first; only if it still fails does the AI fix it,
          and a fixed flow must pass twice on its own. A flow it can't fix is put back as it was.
        </p>
      </div>
      <ul className="divide-y divide-slate-100">
        {items.slice(0, 20).map((i) => (
          <li key={i.id} className="flex flex-wrap items-start gap-x-3 gap-y-1 px-4 py-2 text-sm">
            <FixChip item={i} />
            <span className="font-mono text-xs text-brand-700">{i.tc_id}</span>
            <span className="text-xs text-slate-500">
              {PLATFORM_LABEL[i.platform] ?? i.platform} · from run {i.source_run_id}
              {i.tries > 0 && ` · ${i.tries} fix${i.tries === 1 ? "" : "es"}`}
              {i.run_ids.length > 0 && ` · runs ${i.run_ids.join(", ")}`}
            </span>
            {open(i) && (
              <button className="ml-auto text-xs text-slate-500 hover:text-red-700 hover:underline" disabled={cancel.isPending} onClick={() => cancel.mutate(i.id)}>
                Cancel
              </button>
            )}
            {i.reason && !open(i) && (
              <p className={`w-full text-xs ${i.status === "blocked" || i.status === "error" ? "text-red-700" : "text-slate-600"}`}>
                {i.cause && <span className="font-medium">{i.cause.replace("_", " ")}: </span>}
                {i.reason}
              </p>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
