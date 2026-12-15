import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, type Job, type Step } from "../api/client";
import { ErrorNote } from "./ui";

/** Step 7's controls: Pause / Stop now while it runs; Continue (only the flows that haven't passed) or Re-run all
 *  when it is paused, stopped or done. */
export function Step7Controls({ job, step, compact = false }: { job: Job; step?: Step; compact?: boolean }) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ["job", job.id] });
  const pause = useMutation({ mutationFn: () => api.pause(job.id), onSettled: refresh });
  const stop = useMutation({ mutationFn: () => api.cancel(job.id), onSettled: refresh });
  const go = useMutation({ mutationFn: (mode: "all" | "resume") => api.retry(job.id, "s7_verify", mode), onSettled: refresh });
  const s = step ?? job.steps?.find((x) => x.key === "s7_verify");
  if (!s) return null;
  const busy = pause.isPending || stop.isPending || go.isPending;
  const err = <ErrorNote error={pause.error ?? stop.error ?? go.error} />;
  const size = compact ? "px-2 py-1 text-xs" : "px-2.5 py-1 text-xs";

  if (job.running && s.status === "running")
    return (
      <div className="mt-1.5 flex flex-wrap items-center gap-2">
        {job.pausing ? (
          <span className="text-xs text-amber-700">Pausing after the Maestro run in progress…</span>
        ) : (
          <button className={`btn-secondary ${size}`} disabled={busy} onClick={() => pause.mutate()}
            title="Let the Maestro run in progress finish (its results count), then stop. Continue picks up from there.">
            ⏸ Pause
          </button>
        )}
        <button className={`btn-secondary ${size} text-red-700`} disabled={busy}
          onClick={() => window.confirm("Stop now? The Maestro run in progress is cancelled and its results are lost. Passed flows stay passed.") && stop.mutate()}
          title="Stop at once: the run in progress is cancelled">
          ■ Stop now
        </button>
        {err}
      </div>
    );
  if (job.running) return null;
  const paused = s.status === "waiting" && (s.summary ?? "").startsWith("Paused");
  const stopped = s.status === "failed";
  const blocked = s.status === "done" && /blocked/.test(s.summary ?? "");
  if (!paused && !stopped && s.status !== "done") return null;
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-2">
      {(paused || stopped || blocked) && (
        <button className={`btn-primary ${size}`} disabled={busy} onClick={() => go.mutate("resume")}
          title="Run only the flows that haven't passed: the ones not run yet and the failed or blocked ones. Passed flows stay passed.">
          ▶ {paused || stopped ? "Continue" : "Re-run failed"}
        </button>
      )}
      <button className={paused || stopped || blocked ? `btn-secondary ${size}` : "text-xs text-slate-400 hover:text-brand-600"} disabled={busy}
        onClick={() => go.mutate("all")} title="Run every flow again as a fresh suite run (a new report run)">
        Re-run all
      </button>
      {err}
    </div>
  );
}
