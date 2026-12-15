import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, type AiProvider, type Job, type JobEvent, type TestData } from "../api/client";
import { useJobLive } from "../api/live";
import { ActivityLog } from "../components/ActivityLog";
import { AiPicker } from "../components/AiPicker";
import { DeleteJobDialog } from "../components/DeleteJobDialog";
import { GapsPanel } from "../components/GapsPanel";
import { StepTracker } from "../components/StepTracker";
import FlowReview from "./FlowReview";
import JobFlows from "./JobFlows";
import JobReport from "./JobReport";
import JobTestCases from "./JobTestCases";
import JobTestData from "./JobTestData";
import { JourneyBar, NextBanner, bannerBtn, bannerBtn2, casesWithoutData, stagesOf, type StageKey } from "../components/Journey";
import { Step7Controls } from "../components/Step7Controls";
import { APP_LABELS, Empty, ErrorNote, Spinner, StatusBadge } from "../components/ui";

export default function JobPage() {
  const { id = "", stage: stageParam } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const [flowPath, setFlowPath] = useState<string | null>(null); // a flow to open on the Flows stage
  const [deleting, setDeleting] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const content = useRef<HTMLDivElement>(null);
  const { data: job, error } = useQuery({ queryKey: ["job", id], queryFn: () => api.job(id) });
  const flowsWritten = job?.steps?.find((s) => s.key === "s6_write_flows")?.status === "done";
  const { data: td } = useQuery({ queryKey: ["testdata", id], queryFn: () => api.testData(id), enabled: !!flowsWritten });
  const { events, connected } = useJobLive(id);

  const retry = useMutation({
    mutationFn: (step: string) => api.retry(id, step),
    onSettled: () => qc.invalidateQueries({ queryKey: ["job", id] }),
  });
  const cancel = useMutation({
    mutationFn: () => api.cancel(id),
    onSettled: () => qc.invalidateQueries({ queryKey: ["job", id] }),
  });
  const setAi = useMutation({
    mutationFn: (v: AiProvider | null) => api.setJobAi(id, v),
    onSettled: () => qc.invalidateQueries({ queryKey: ["job", id] }),
  });

  if (error) return <ErrorNote error={error} />;
  if (!job)
    return (
      <div className="flex justify-center py-20 text-slate-400">
        <Spinner className="h-6 w-6" />
      </div>
    );

  const stages = stagesOf(job, td);
  const fallback = (stages.find((s) => s.state === "you" || s.state === "blocked") ?? stages.find((s) => s.state === "working") ??
    [...stages].reverse().find((s) => s.state === "done") ?? stages[0]).key;
  const stage = (stages.some((s) => s.key === stageParam) ? stageParam : fallback) as StageKey;
  // open a stage and bring its content into view (clicking the stage you're on still scrolls to it); on the test
  // data stage, put the cursor in the first empty field so you can start typing
  const go = (k: StageKey) => {
    navigate(`/jobs/${id}/${k}`);
    window.setTimeout(() => {
      const el = content.current;
      if (el) window.scrollTo({ top: el.getBoundingClientRect().top + window.scrollY - 80 });
      if (k === "data") {
        const empty = [...(content.current?.querySelectorAll<HTMLInputElement>("section input.input") ?? [])].find((i) => !i.value);
        empty?.focus({ preventScroll: true });
      }
    }, 60);
  };
  const openFlow = (p: string) => { setFlowPath(p); go("flows"); };

  return (
    <div className="space-y-5">
      <div>
        <Link to="/" className="text-sm font-medium text-slate-500 hover:text-brand-700">← All jobs</Link>
        <div className="mt-2 flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-3xl font-extrabold tracking-tight text-slate-950">{job.name}</h1>
              <StatusBadge status={job.status} />
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-1.5">
              <span className="chip font-mono">{job.feature_key}</span>
              <span className="chip">{APP_LABELS[job.app] ?? job.app}</span>
              <span className="chip border-brand-200 bg-brand-50 text-brand-800">{job.environment.toUpperCase()}</span>
              {job.dry_run && <span className="chip border-sun-300 bg-sun-50">Dry run</span>}
              {!!job.ai_usage?.calls && (
                <span className="chip text-slate-500" title="AI calls and tokens used by this job">
                  {job.ai_usage.calls} AI call{job.ai_usage.calls === 1 ? "" : "s"}
                  {job.ai_usage.input_tokens + job.ai_usage.output_tokens > 0 &&
                    ` · ${Math.max(1, Math.round((job.ai_usage.input_tokens + job.ai_usage.output_tokens) / 1000))}k tokens`}
                </span>
              )}
              <span className="ml-1 flex items-center gap-1.5">
                <span className="text-xs font-semibold text-slate-500">AI</span>
                <AiPicker compact value={job.ai.choice} onChange={(v) => setAi.mutate(v)} disabled={setAi.isPending} />
              </span>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button className="btn-secondary" onClick={() => setDrawer(true)}>
              {job.running && <span className="h-2 w-2 animate-pulse rounded-full bg-brand-500" />}
              Pipeline &amp; activity
            </button>
            {job.running && job.current_step !== "s7_verify" ? (
              <button className="btn-danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>Cancel job</button>
            ) : !job.running ? (
              <button className="btn-ghost text-red-700 hover:bg-red-50 hover:text-red-800" onClick={() => setDeleting(true)}>Delete</button>
            ) : null}
          </div>
          {deleting && <DeleteJobDialog job={job} onClose={() => setDeleting(false)} />}
        </div>
      </div>

      <JourneyBar stages={stages} current={stage} onPick={go} />
      <Next job={job} td={td} events={events} go={go} stage={stage} retry={(k) => retry.mutate(k)} retrying={retry.isPending}
        watch={(k) => { go(k); setDrawer(true); }} />
      <ErrorNote error={retry.error} />

      <div ref={content} className="scroll-mt-20">
        {stage === "understand" && (
          <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
            <div className="min-w-0 space-y-5">
              <GapsPanel jobId={id} />
              <Requirements jobId={id} />
            </div>
            <Inputs job={job} />
          </div>
        )}
        {stage === "cases" && <JobTestCases job={job} onOpenFlow={openFlow} />}
        {stage === "flows" && <FlowReview jobId={id} jobRunning={job.running} initialPath={flowPath} />}
        {stage === "data" && (flowsWritten ? <JobTestData jobId={id} jobRunning={job.running} /> : (
          <Empty title="Test data comes after the flows">Once Test Pilot has written the flows, this page asks for the phone numbers, names and links each test case types.</Empty>
        ))}
        {stage === "run" && <JobFlows jobId={id} events={events} jobRunning={job.running} onOpenFlow={openFlow} />}
        {stage === "report" && <JobReport job={job} />}
      </div>

      {drawer && (
        <div className="fixed inset-0 z-50 flex justify-end bg-plum-950/40 backdrop-blur-[2px]" onClick={() => setDrawer(false)}>
          <aside className="flex h-full w-full max-w-xl flex-col gap-4 overflow-y-auto bg-canvas p-5 shadow-2xl" onClick={(e) => e.stopPropagation()}>
            <div className="flex items-center justify-between">
              <div>
                <p className="eyebrow">Behind the scenes</p>
                <h2 className="text-xl font-extrabold">Pipeline &amp; activity</h2>
              </div>
              <button className="btn-ghost" onClick={() => setDrawer(false)}>Close ✕</button>
            </div>
            <div className="card p-4">
              <StepTracker job={job} events={events} retrying={retry.isPending} onRetry={(s) => retry.mutate(s)}
                onReview={(t) => { setDrawer(false); go(t); }} />
            </div>
            <div className="h-[480px] shrink-0">
              <ActivityLog events={events} connected={connected} />
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}

/** The banner under the journey: the one thing that happens next, and whether it's on you. */
/** The stage whose page shows what this pipeline step is producing. */
const STAGE_OF_STEP: Record<string, StageKey> = {
  s1_ingest: "understand", s2_requirements: "understand", s3_plan: "cases", s4_review: "cases",
  s5_ids: "flows", s6_write_flows: "flows", s7_verify: "run", s9_report: "report",
};

function Next({ job, td, events, go, stage, retry, retrying, watch }: {
  job: Job; stage: StageKey; td?: TestData; events: JobEvent[]; go: (k: StageKey) => void; retry: (k: string) => void; retrying: boolean; watch: (k: StageKey) => void;
}) {
  const st = (k: string) => job.steps?.find((s) => s.key === k);
  const failed = job.steps?.find((s) => s.status === "failed");
  const s4 = st("s4_review"), s6 = st("s6_write_flows"), s7 = st("s7_verify"), s9 = st("s9_report");
  const paused = s7?.status === "waiting" && (s7.summary ?? "").startsWith("Paused");
  const noData = casesWithoutData(td);
  const dataNote = noData.length > 0 && (
    <>{noData.length} case{noData.length === 1 ? "" : "s"} still need test data and will be skipped. <button className="font-semibold text-sun-300 underline" onClick={() => go("data")}>Fill it in</button></>
  );

  if (job.running) {
    let progress = "";
    for (const e of events) if (e.type === "step.progress" && e.step === job.current_step && e.data) progress = e.message;
    const runStep = job.current_step === "s7_verify";
    return (
      <NextBanner tone="working" eyebrow="Test Pilot is working" title={job.current_step_label ?? "Working"} body={progress || "You can keep reviewing while this runs."}>
        {runStep ? <div className="[&_.btn-secondary]:border-white/30 [&_.btn-secondary]:bg-transparent [&_.btn-secondary]:text-white"><Step7Controls job={job} /></div>
          : <button className={bannerBtn2} title="Show the stage being worked on and the live activity log"
            onClick={() => watch(STAGE_OF_STEP[job.current_step ?? ""] ?? stage)}>Watch live</button>}
      </NextBanner>
    );
  }
  if (s6?.status === "done" && !td) return null; // wait for the test data before saying what's next
  if (failed && failed.key !== "s7_verify")
    return (
      <NextBanner tone="blocked" eyebrow="Stopped" title={`“${failed.label}” didn't finish`} body={failed.error}>
        <button className={bannerBtn} disabled={retrying} onClick={() => retry(failed.key)}>Try again</button>
      </NextBanner>
    );
  if (s4?.status === "waiting")
    return (
      <NextBanner tone="you" eyebrow="Your turn" title={`Review the test plan${job.plan ? ` (${job.plan.cases} cases)` : ""} and approve it`}
        body="Edit, add or drop cases, then Approve. Test Pilot writes a Maestro flow for each automated case after that.">
        <button className={bannerBtn} onClick={() => go("cases")}>Review test cases →</button>
      </NextBanner>
    );
  if (s7?.status === "waiting" && !paused)
    return (
      <NextBanner tone="you" eyebrow="Your turn" title="Check the flows Test Pilot wrote and approve them"
        body="Each case's steps sit next to the Maestro steps that carry them out. Approved flows run straight away.">
        <button className={bannerBtn} onClick={() => go("flows")}>Review flows →</button>
      </NextBanner>
    );
  if (s6?.status === "done" && noData.length && s9?.status !== "done")
    return (
      <NextBanner tone="you" eyebrow="Your turn" title={`Give ${noData.length} test case${noData.length === 1 ? "" : "s"} the data ${noData.length === 1 ? "it types" : "they type"}`}
        body="Phone numbers, names and links. Each case shows what it says about its data next to the fields. Without them a case is skipped, not run.">
        <button className={bannerBtn} onClick={() => go("data")}>{stage === "data" ? "Start with the first case ↓" : "Enter test data →"}</button>
        {(paused || s7?.status === "failed") && <Continue job={job} label="Run anyway" ghost />}
      </NextBanner>
    );
  if (paused || s7?.status === "failed")
    return (
      <NextBanner tone="you" eyebrow={paused ? "Paused" : "Stopped"} title={s7?.summary?.split("·")[0] ?? "The run stopped"} body={dataNote || "Continue runs only the flows that haven't passed yet."}>
        <Continue job={job} label="▶ Continue" />
        <button className={bannerBtn2} onClick={() => go("run")}>See runs</button>
      </NextBanner>
    );
  if (s9?.status === "done")
    return (
      <NextBanner tone="done" eyebrow="Done" title={s7?.summary?.split("·")[0] ?? "The report is ready"} body={dataNote || "Fix a failure with AI from Run & fix, or share the report."}>
        <button className={bannerBtn} onClick={() => go("report")}>Open report →</button>
        <button className={bannerBtn2} onClick={() => go("run")}>Run & fix</button>
      </NextBanner>
    );
  return null;
}

function Continue({ job, label, ghost = false }: { job: Job; label: string; ghost?: boolean }) {
  const qc = useQueryClient();
  const go = useMutation({ mutationFn: () => api.retry(job.id, "s7_verify", "resume"), onSettled: () => qc.invalidateQueries({ queryKey: ["job", job.id] }) });
  return <button className={ghost ? bannerBtn2 : bannerBtn} disabled={go.isPending} onClick={() => go.mutate()}>{label}</button>;
}

const KIND_LABEL: Record<string, string> = {
  prd: "PRD",
  prd_link: "Notion",
  figma_link: "Figma",
  figma_png: "Figma PNG",
  testcases: "Test cases",
  apk: "Android",
  ios_app: "iOS",
  web_url: "Web",
};

function Inputs({ job }: { job: Job }) {
  if (!job.inputs?.length) return null;
  return (
    <div className="card p-4">
      <h3 className="mb-2 text-sm font-semibold">Inputs</h3>
      <ul className="space-y-1.5 text-sm">
        {job.inputs.map((i) => (
          <li key={i.id} className="flex gap-2">
            <span className="w-20 shrink-0 text-xs font-medium uppercase tracking-wide text-slate-400">{KIND_LABEL[i.kind] ?? i.kind}</span>
            {i.url ? (
              <a href={i.url} target="_blank" rel="noreferrer" className="truncate text-brand-600 hover:underline">
                {i.url}
              </a>
            ) : (
              <a href={`/api/inputs/${i.id}/download`} className="truncate text-slate-700 hover:text-brand-600">
                {i.filename}
              </a>
            )}
          </li>
        ))}
      </ul>
      {job.steps?.find((s) => s.key === "s1_ingest")?.status === "done" && (
        <a href={`/api/jobs/${job.id}/prd.md`} target="_blank" rel="noreferrer" className="mt-3 inline-block text-xs text-brand-600 hover:underline">
          View PRD as read by Test Pilot →
        </a>
      )}
    </div>
  );
}

function Requirements({ jobId }: { jobId: string }) {
  const { data: reqs = [], isLoading } = useQuery({ queryKey: ["requirements", jobId], queryFn: () => api.requirements(jobId) });
  const { data: screens = [] } = useQuery({ queryKey: ["screens", jobId], queryFn: () => api.screens(jobId) });
  const [q, setQ] = useState("");
  const [screen, setScreen] = useState<number | null>(null);

  if (isLoading) return null;
  if (!reqs.length && !screens.length)
    return <Empty title="No requirements yet">Step 2 fills this in from the PRD and Figma.</Empty>;

  const shown = reqs.filter((r) => !q || `${r.req_id} ${r.title} ${r.text}`.toLowerCase().includes(q.toLowerCase()));
  const open = screens.find((s) => s.id === screen);

  return (
    <div className="grid gap-5 lg:grid-cols-[1fr_300px]">
      <div>
        <div className="mb-3 flex items-center justify-between gap-3">
          <p className="text-sm text-slate-500">
            {reqs.length} requirement{reqs.length === 1 ? "" : "s"} from the PRD
          </p>
          <input className="input max-w-xs py-1.5" placeholder="Search requirements" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <ul className="space-y-3">
          {shown.map((r) => (
            <li key={r.id} className="card p-4">
              <div className="flex items-baseline justify-between gap-3">
                <p className="font-medium">
                  <span className="mr-2 font-mono text-xs text-brand-600">{r.req_id}</span>
                  {r.title}
                </p>
                <span className="shrink-0 text-xs text-slate-400">PRD {r.source_ref}</span>
              </div>
              <p className="mt-1 text-sm text-slate-600">{r.text}</p>
              <ul className="mt-2 space-y-1">
                {r.acceptance_criteria.map((c, i) => (
                  <li key={i} className="flex gap-2 text-sm text-slate-700">
                    <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-emerald-400" />
                    {c}
                  </li>
                ))}
              </ul>
              {r.screens.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {r.screens.map((s) => {
                    const match = screens.find((x) => x.name === s);
                    return (
                      <button
                        key={s}
                        disabled={!match}
                        onClick={() => match && setScreen(match.id)}
                        className="rounded-md bg-slate-100 px-2 py-0.5 text-xs text-slate-600 enabled:hover:bg-brand-50 enabled:hover:text-brand-700"
                      >
                        {s}
                      </button>
                    );
                  })}
                </div>
              )}
            </li>
          ))}
        </ul>
      </div>
      <aside>
        <h3 className="mb-2 text-sm font-semibold">Figma screens ({screens.length})</h3>
        <div className="grid grid-cols-2 gap-2">
          {screens.map((s) => (
            <button key={s.id} onClick={() => setScreen(s.id)} className="card overflow-hidden text-left hover:ring-2 hover:ring-brand-200">
              {s.has_image ? (
                <img src={`/api/screens/${s.id}/image`} alt={s.name} className="h-28 w-full bg-slate-100 object-cover object-top" loading="lazy" />
              ) : (
                <div className="flex h-28 items-center justify-center bg-slate-100 text-xs text-slate-400">No image</div>
              )}
              <p className="truncate px-2 py-1.5 text-xs text-slate-700">{s.name}</p>
            </button>
          ))}
        </div>
      </aside>
      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-6" onClick={() => setScreen(null)}>
          <div className="card flex max-h-full max-w-4xl gap-4 overflow-auto p-4" onClick={(e) => e.stopPropagation()}>
            {open.has_image && <img src={`/api/screens/${open.id}/image`} alt={open.name} className="max-h-[80vh] rounded border border-slate-200" />}
            <div className="w-64 shrink-0">
              <p className="font-medium">{open.name}</p>
              {open.page && <p className="text-xs text-slate-500">Page: {open.page}</p>}
              <p className="mt-3 text-xs font-medium uppercase tracking-wide text-slate-400">Text on screen</p>
              <ul className="mt-1 space-y-1 text-sm text-slate-700">
                {open.texts.map((t, i) => (
                  <li key={i}>{t}</li>
                ))}
              </ul>
              <button className="btn-secondary mt-4" onClick={() => setScreen(null)}>
                Close
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
