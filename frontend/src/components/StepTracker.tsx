import { useEffect, useState } from "react";
import type { Job, JobEvent, Step } from "../api/client";
import { Spinner, duration } from "./ui";
import { Step7Controls } from "./Step7Controls";

function Dot({ status }: { status: Step["status"] }) {
  const base = "flex h-7 w-7 shrink-0 items-center justify-center rounded-full ring-2";
  switch (status) {
    case "done":
      return (
        <span className={`${base} bg-emerald-500 text-white ring-emerald-500`}>
          <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="2.5">
            <path d="M5 10.5l3.2 3.2L15 7" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
      );
    case "running":
      return (
        <span className={`${base} bg-white text-brand-600 ring-brand-500`}>
          <Spinner className="h-4 w-4" />
        </span>
      );
    case "failed":
      return <span className={`${base} bg-red-500 text-sm font-bold text-white ring-red-500`}>!</span>;
    case "waiting":
      return <span className={`${base} bg-amber-400 text-sm font-bold text-white ring-amber-400`}>?</span>;
    case "skipped":
      return <span className={`${base} border-dashed bg-slate-50 ring-slate-200`} />;
    default:
      return <span className={`${base} bg-white ring-slate-200`} />;
  }
}

export function StepTracker({
  job,
  events,
  onRetry,
  retrying,
  onReview,
}: {
  job: Job;
  events: JobEvent[];
  onRetry: (step: string) => void;
  retrying: boolean;
  onReview?: (tab: "cases" | "flows" | "data") => void;
}) {
  const progress: Record<string, { done: number; total: number; message: string }> = {};
  for (const e of events) {
    if (e.type === "step.progress" && e.step && e.data) {
      progress[e.step] = { done: Number(e.data.done), total: Number(e.data.total), message: e.message };
    }
  }
  const [, tick] = useState(0);
  const anyRunning = job.steps?.some((s) => s.status === "running");
  useEffect(() => {
    if (!anyRunning) return;
    const t = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => window.clearInterval(t);
  }, [anyRunning]);

  const steps = job.steps ?? [];
  return (
    <ol className="relative">
      {steps.map((s, i) => (
        <li key={s.key} className="relative flex gap-3 pb-5 last:pb-0">
          {i < steps.length - 1 && (
            <span
              className={`absolute left-[13px] top-8 h-[calc(100%-1.75rem)] w-0.5 ${
                s.status === "done" ? "bg-emerald-300" : "bg-slate-200"
              }`}
            />
          )}
          <Dot status={s.status} />
          <div className="min-w-0 flex-1 pt-0.5">
            <div className="flex items-baseline justify-between gap-2">
              <p
                className={`text-sm font-medium ${
                  s.status === "skipped" || s.status === "pending" ? "text-slate-400" : "text-slate-900"
                }`}
              >
                <span className="mr-1 text-slate-400">{s.order}.</span>
                {s.label}
              </p>
              {s.status !== "skipped" && (
                <span className="shrink-0 text-xs tabular-nums text-slate-400">{duration(s.started_at, s.ended_at)}</span>
              )}
            </div>
            {s.summary && s.status !== "failed" && !(s.status === "skipped" && s.built) && <p className="mt-0.5 text-xs text-slate-500">{s.summary}</p>}
            {s.status === "running" && progress[s.key] && progress[s.key].total > 0 && (
              <div className="mt-1.5">
                <p className="text-xs text-slate-500">{progress[s.key].message}</p>
                <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-slate-100">
                  <div
                    className="h-full rounded-full bg-brand-500 transition-all"
                    style={{ width: `${Math.min(100, (progress[s.key].done / progress[s.key].total) * 100)}%` }}
                  />
                </div>
              </div>
            )}
            {!s.built && s.status === "pending" && !job.dry_run && (
              <p className="mt-0.5 text-xs text-slate-400">Arrives in {s.milestone}</p>
            )}
            {s.status === "failed" && (
              <div className="mt-1.5 rounded-lg border border-red-200 bg-red-50 p-2">
                <p className="text-xs text-red-800">{s.error}</p>
                {s.key !== "s7_verify" && (
                  <button className="btn-secondary mt-2 px-2.5 py-1 text-xs" disabled={retrying || job.running} onClick={() => onRetry(s.key)}>
                    Retry this step
                  </button>
                )}
              </div>
            )}
            {s.key === "s7_verify" && !job.dry_run && <Step7Controls job={job} step={s} />}
            {s.status === "skipped" && s.built && !job.running && !job.dry_run && (
              <button className="btn-secondary mt-1.5 px-2.5 py-1 text-xs" disabled={retrying} onClick={() => onRetry(s.key)}>
                Run now
              </button>
            )}
            {s.status === "waiting" && s.key === "s4_review" && onReview && (
              <button className="btn-primary mt-1.5 px-2.5 py-1 text-xs" onClick={() => onReview("cases")}>
                Review test cases →
              </button>
            )}
            {s.status === "waiting" && s.key === "s7_verify" && onReview && !(s.summary ?? "").startsWith("Paused") && (
              <button className="btn-primary mt-1.5 px-2.5 py-1 text-xs" onClick={() => onReview("flows")}>
                Review flows →
              </button>
            )}
            {s.status === "done" && !job.running && ["s1_ingest", "s2_requirements", "s3_plan"].includes(s.key) && (
              <button
                className="mt-1 text-xs text-slate-400 hover:text-brand-600"
                disabled={retrying}
                onClick={() => onRetry(s.key)}
                title={s.key === "s3_plan" ? "Write a new AI plan, saved as a new version" : "Run this step and the ones after it again"}
              >
                {s.key === "s3_plan" ? "Regenerate plan" : "Run again"}
              </button>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}
