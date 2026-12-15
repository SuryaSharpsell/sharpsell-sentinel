import type { ReactNode } from "react";
import type { Job, Step, TestData } from "../api/client";
import { Spinner } from "./ui";

/** A job as six stages a person can follow, instead of eight pipeline steps and six tabs:
 *  Understand → Test cases → Flows → Test data → Run & fix → Report.
 *  Each stage says who has the ball: Test Pilot (working), you (needs you), or nobody (done / not yet). */
export type StageKey = "understand" | "cases" | "flows" | "data" | "run" | "report";
export type StageState = "done" | "working" | "you" | "blocked" | "todo";

export interface Stage {
  key: StageKey;
  n: number;
  label: string;
  what: string; // one line: what happens here
  state: StageState;
  note: string; // where it stands, in a few words
}

const step = (job: Job, key: string): Step | undefined => job.steps?.find((s) => s.key === key);
const paused = (s?: Step) => s?.status === "waiting" && (s.summary ?? "").startsWith("Paused");

/** Cases that can't run because a value their flow types is missing. */
export function casesWithoutData(td?: TestData): string[] {
  if (!td) return [];
  return [...new Set(td.vars.flatMap((v) => v.unset))].sort();
}

function merge(steps: (Step | undefined)[]): StageState {
  const ss = steps.filter(Boolean) as Step[];
  if (!ss.length) return "todo";
  if (ss.some((s) => s.status === "failed")) return "blocked";
  if (ss.some((s) => s.status === "running")) return "working";
  if (ss.some((s) => s.status === "waiting")) return "you";
  if (ss.every((s) => s.status === "done" || s.status === "skipped")) return "done";
  return "todo";
}

export function stagesOf(job: Job, td?: TestData): Stage[] {
  const s1 = step(job, "s1_ingest"), s2 = step(job, "s2_requirements"), s3 = step(job, "s3_plan"), s4 = step(job, "s4_review");
  const s5 = step(job, "s5_ids"), s6 = step(job, "s6_write_flows"), s7 = step(job, "s7_verify"), s9 = step(job, "s9_report");
  const flowsWritten = s6?.status === "done";
  const flowApproval = s7?.status === "waiting" && !paused(s7);
  const noData = casesWithoutData(td);
  const gaps = job.counts?.open_gaps ?? 0;

  let flows = merge([s5, s6]);
  if (flowApproval) flows = "you";
  let data: StageState = "todo";
  if (flowsWritten && td) data = noData.length ? "you" : "done";
  let run = merge([s7]);
  if (flowApproval) run = "todo";

  return [
    { key: "understand", n: 1, label: "Understand", what: "Test Pilot reads the PRD, Figma and your test cases",
      state: merge([s1, s2]), note: gaps ? `${gaps} open question${gaps === 1 ? "" : "s"}` : `${job.counts?.requirements ?? 0} requirements` },
    { key: "cases", n: 2, label: "Test cases", what: "Check the plan and approve it",
      state: merge([s3, s4]), note: job.plan ? `${job.plan.cases} cases${job.plan.approved ? " · approved" : ""}` : "not written yet" },
    { key: "flows", n: 3, label: "Flows", what: "Test Pilot writes a Maestro flow per case; you approve them",
      state: flows, note: flowApproval ? "waiting for approval" : (s6?.summary ?? "").split("·")[0].trim() || "not written yet" },
    { key: "data", n: 4, label: "Test data", what: "Give each case the phone numbers, names and links it types",
      state: data, note: !flowsWritten ? "after flows" : !td ? "…" : noData.length ? `${noData.length} case${noData.length === 1 ? "" : "s"} need values` : "all set" },
    { key: "run", n: 5, label: "Run & fix", what: "Run the suite on your devices; AI fixes what fails",
      state: run, note: paused(s7) ? "paused" : (s7?.summary ?? "not run yet").split("·")[0].trim() },
    { key: "report", n: 6, label: "Report", what: "Results with evidence, ready to share",
      state: merge([s9]), note: s9?.status === "done" ? "ready" : "after the run" },
  ];
}

const DOT: Record<StageState, string> = {
  done: "bg-emerald-500 text-white",
  working: "bg-white text-brand-600 ring-2 ring-brand-500",
  you: "bg-sun-400 text-plum-950 ring-4 ring-sun-400/30",
  blocked: "bg-red-600 text-white",
  todo: "bg-slate-100 text-slate-400",
};
const STATE_WORD: Record<StageState, string> = { done: "Done", working: "Test Pilot is working", you: "Your turn", blocked: "Needs a fix", todo: "Not yet" };

function StageDot({ s }: { s: Stage }) {
  return (
    <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-sm font-bold ${DOT[s.state]}`}>
      {s.state === "done" ? (
        <svg viewBox="0 0 20 20" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth="3">
          <path d="M5 10.5l3.2 3.2L15 7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      ) : s.state === "working" ? <Spinner className="h-4 w-4" /> : s.state === "blocked" ? "!" : s.n}
    </span>
  );
}

/** The journey across the top of a job: six stages, the selected one underlined. */
export function JourneyBar({ stages, current, onPick }: { stages: Stage[]; current: StageKey; onPick: (k: StageKey) => void }) {
  return (
    <ol className="card grid grid-cols-2 gap-1 p-1.5 sm:grid-cols-3 lg:grid-cols-6">
      {stages.map((s, i) => (
        <li key={s.key} className="relative">
          <button
            onClick={() => onPick(s.key)}
            title={`${s.what} · ${STATE_WORD[s.state]}`}
            className={`group flex w-full items-center gap-2.5 rounded-xl px-3 py-2.5 text-left transition ${
              current === s.key ? "bg-brand-50 ring-1 ring-brand-200" : "hover:bg-slate-50"
            }`}
          >
            <StageDot s={s} />
            <span className="min-w-0">
              <span className={`block truncate text-sm font-bold ${current === s.key ? "text-brand-700" : s.state === "todo" ? "text-slate-400" : "text-slate-900"}`}>
                {s.label}
              </span>
              <span className={`block truncate text-xs ${s.state === "you" ? "font-semibold text-amber-800" : s.state === "blocked" ? "text-red-700" : "text-slate-500"}`}>
                {s.state === "you" ? `Your turn · ${s.note}` : s.note}
              </span>
            </span>
          </button>
          {i < stages.length - 1 && <span className="pointer-events-none absolute -right-1 top-1/2 hidden h-px w-2 bg-slate-200 lg:block" />}
        </li>
      ))}
    </ol>
  );
}

/** One banner that always answers "what happens next, and is it on me?". */
export function NextBanner({ tone, eyebrow, title, body, children }: {
  tone: "you" | "working" | "blocked" | "done"; eyebrow: string; title: string; body?: ReactNode; children?: ReactNode;
}) {
  const bg = {
    you: "from-plum-950 via-plum-800 to-brand-700",
    working: "from-slate-900 via-plum-900 to-plum-700",
    blocked: "from-red-950 via-red-900 to-brand-800",
    done: "from-emerald-950 via-emerald-900 to-emerald-700",
  }[tone];
  const dot = { you: "bg-sun-400 ring-sun-400/30", working: "bg-brand-300 ring-brand-300/30 animate-pulse", blocked: "bg-red-400 ring-red-400/30", done: "bg-emerald-300 ring-emerald-300/30" }[tone];
  return (
    <div className={`flex flex-wrap items-center justify-between gap-4 rounded-2xl bg-gradient-to-r ${bg} px-5 py-4 text-white shadow-soft`}>
      <div className="min-w-0 flex-1">
        <p className="flex items-center gap-2 text-xs font-bold uppercase tracking-[0.18em] text-white/70">
          <span className={`h-2 w-2 rounded-full ring-4 ${dot}`} />
          {eyebrow}
        </p>
        <p className="mt-1 text-lg font-bold leading-snug">{title}</p>
        {body && <div className="mt-0.5 text-sm text-white/75">{body}</div>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

/** Buttons on the dark banner. */
export const bannerBtn = "inline-flex items-center gap-2 rounded-full bg-sun-400 px-5 py-2.5 text-sm font-bold text-plum-950 shadow transition hover:bg-sun-300 disabled:opacity-50";
export const bannerBtn2 = "inline-flex items-center gap-2 rounded-full border border-white/30 px-4 py-2 text-sm font-semibold text-white transition hover:bg-white/10 disabled:opacity-50";
