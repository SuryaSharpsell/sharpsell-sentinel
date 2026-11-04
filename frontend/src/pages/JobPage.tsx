import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { api, type AiProvider, type Job } from "../api/client";
import { useJobLive } from "../api/live";
import { ActivityLog } from "../components/ActivityLog";
import { AiPicker } from "../components/AiPicker";
import { GapsPanel } from "../components/GapsPanel";
import { StepTracker } from "../components/StepTracker";
import JobFlows from "./JobFlows";
import JobReport from "./JobReport";
import JobTestCases from "./JobTestCases";
import { APP_LABELS, Empty, ErrorNote, Spinner, StatusBadge } from "../components/ui";

type Tab = "progress" | "requirements" | "cases" | "flows" | "report";

export default function JobPage() {
  const { id = "" } = useParams();
  const qc = useQueryClient();
  const [tab, setTab] = useState<Tab>("progress");
  const { data: job, error } = useQuery({ queryKey: ["job", id], queryFn: () => api.job(id) });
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

  const tabs: { key: Tab; label: string; badge?: number }[] = [
    { key: "progress", label: "Progress", badge: job.counts?.open_gaps || undefined },
    { key: "requirements", label: "Requirements", badge: job.counts?.requirements || undefined },
    { key: "cases", label: "Test cases", badge: job.plan?.cases || undefined },
    { key: "flows", label: "Flows and runs" },
    { key: "report", label: "Report" },
  ];

  return (
    <div>
      <Link to="/" className="text-sm text-slate-500 hover:text-slate-800">
        ← Jobs
      </Link>
      <div className="mt-2 flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-semibold tracking-tight">{job.name}</h1>
            <StatusBadge status={job.status} />
          </div>
          <div className="mt-1.5 flex flex-wrap items-start gap-x-2 gap-y-1">
            <span className="pt-1 text-xs text-slate-500">AI</span>
            <AiPicker compact value={job.ai.choice} onChange={(v) => setAi.mutate(v)} disabled={setAi.isPending} />
            <span className="pt-1 text-xs text-slate-400" title="Plan model / flow model">
              {job.ai.models.plan === job.ai.models.write ? job.ai.models.write : `${job.ai.models.plan} / ${job.ai.models.write}`}
              {job.running && " · applies from the next AI call"}
            </span>
          </div>
          <p className="mt-1 text-sm text-slate-500">
            {job.feature_key} · {APP_LABELS[job.app] ?? job.app} · {job.environment.toUpperCase()}
            {job.dry_run && " · dry run"}
            {!!job.ai_usage?.calls && (
              <span title="AI calls and tokens used by this job">
                {" "}
                · {job.ai_usage.calls} AI call{job.ai_usage.calls === 1 ? "" : "s"}
                {job.ai_usage.input_tokens + job.ai_usage.output_tokens > 0 &&
                  `, ${Math.max(1, Math.round((job.ai_usage.input_tokens + job.ai_usage.output_tokens) / 1000))}k tokens`}
              </span>
            )}
          </p>
        </div>
        <div className="flex gap-2">
          {job.running && (
            <button className="btn-danger" disabled={cancel.isPending} onClick={() => cancel.mutate()}>
              Cancel job
            </button>
          )}
        </div>
      </div>

      <nav className="mt-5 flex gap-1 border-b border-slate-200">
        {tabs.map((t) => (
          <button
            key={t.key}
            onClick={() => setTab(t.key)}
            className={`-mb-px flex items-center gap-2 border-b-2 px-3 py-2 text-sm font-medium ${
              tab === t.key ? "border-indigo-600 text-indigo-700" : "border-transparent text-slate-500 hover:text-slate-800"
            }`}
          >
            {t.label}
            {t.badge !== undefined && <span className="rounded-full bg-slate-100 px-1.5 text-xs text-slate-600">{t.badge}</span>}
          </button>
        ))}
      </nav>

      <div className="mt-5">
        {tab === "progress" && (
          <div className="grid gap-5 lg:grid-cols-[minmax(300px,380px)_1fr]">
            <div className="space-y-4">
              <div className="card p-4">
                <h3 className="mb-4 text-sm font-semibold">Steps</h3>
                <StepTracker job={job} events={events} retrying={retry.isPending} onRetry={(s) => retry.mutate(s)} onReview={() => setTab("cases")} />
                <ErrorNote error={retry.error} />
              </div>
              <Inputs job={job} />
            </div>
            <div className="flex min-w-0 flex-col gap-4">
              <GapsPanel jobId={id} />
              <div className="h-[560px]">
                <ActivityLog events={events} connected={connected} />
              </div>
            </div>
          </div>
        )}
        {tab === "requirements" && <Requirements jobId={id} />}
        {tab === "cases" && <JobTestCases job={job} />}
        {tab === "flows" && <JobFlows jobId={id} events={events} jobRunning={job.running} />}
        {tab === "report" && <JobReport job={job} />}
      </div>
    </div>
  );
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
              <a href={i.url} target="_blank" rel="noreferrer" className="truncate text-indigo-600 hover:underline">
                {i.url}
              </a>
            ) : (
              <a href={`/api/inputs/${i.id}/download`} className="truncate text-slate-700 hover:text-indigo-600">
                {i.filename}
              </a>
            )}
          </li>
        ))}
      </ul>
      {job.steps?.find((s) => s.key === "s1_ingest")?.status === "done" && (
        <a href={`/api/jobs/${job.id}/prd.md`} target="_blank" rel="noreferrer" className="mt-3 inline-block text-xs text-indigo-600 hover:underline">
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
                  <span className="mr-2 font-mono text-xs text-indigo-600">{r.req_id}</span>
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
                        className="rounded-md bg-slate-100 px-2 py-0.5 text-xs text-slate-600 enabled:hover:bg-indigo-50 enabled:hover:text-indigo-700"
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
            <button key={s.id} onClick={() => setScreen(s.id)} className="card overflow-hidden text-left hover:ring-2 hover:ring-indigo-200">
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
