import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api, type Job } from "../api/client";
import { APP_LABELS, Empty, ErrorNote, StatusBadge, timeAgo } from "../components/ui";
import { AdminLeftChanged } from "../components/AdminSettings";

export function SetupChecks() {
  const { data } = useQuery({ queryKey: ["meta"], queryFn: api.meta });
  if (!data) return null;
  const missing: string[] = [];
  if (!data.checks.anthropic_key) missing.push("ANTHROPIC_API_KEY is not set, so AI steps will fail.");
  if (!data.checks.figma_token) missing.push("FIGMA_TOKEN is not set, so Figma links won't work. PNG uploads still do.");
  if (!data.checks.app_repo) missing.push(`App repo not found at ${data.checks.app_repo_path}. Set app_repo_path in config.toml.`);
  else if (data.checks.maestro_suite === false) missing.push("No Maestro folder in the app repo. Check [maestro] suite_dir in config.toml.");
  if (data.checks.maestro_version === null) missing.push("Maestro CLI not found, so runs won't work. Install: curl -Ls https://get.maestro.mobile.dev | bash");
  if (data.checks.maestro_mismatch)
    missing.push(`Maestro ${data.checks.maestro_version} is installed but the team pins ${data.checks.maestro_pinned} (config.toml [maestro] version). Results may differ.`);
  if (!missing.length) return null;
  return (
    <div className="mb-6 rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-900">
      <p className="font-medium">Setup needed</p>
      <ul className="mt-1 list-disc pl-5">
        {missing.map((m) => (
          <li key={m}>{m}</li>
        ))}
      </ul>
      <p className="mt-1 text-xs text-amber-800">Keys go in .env (or are exported in the terminal) before `./testpilot ui`; restart after changing them.</p>
    </div>
  );
}

export default function Home() {
  const nav = useNavigate();
  const { data: jobs, error, isLoading } = useQuery({ queryKey: ["jobs"], queryFn: api.jobs, refetchInterval: 5000 });
  const needYou = (jobs ?? []).filter((j) => j.status === "waiting" || j.status === "failed");

  return (
    <div className="space-y-8">
      <SetupChecks />
      <AdminLeftChanged />
      <section className="flex flex-wrap items-end justify-between gap-6">
        <div className="max-w-2xl">
          <p className="eyebrow">AI test automation for Sharpsell apps</p>
          <h1 className="mt-2 text-4xl font-extrabold leading-[1.1] tracking-tight text-slate-950">
            From test cases to tested flows, <span className="text-brand-600">without writing YAML.</span>
          </h1>
          <p className="mt-3 text-base text-slate-600">
            Each job takes one feature through six stages: understand it, plan the test cases, write the Maestro flows, add test data,
            run and fix on your devices, then report. Test Pilot does the work; it stops only when it needs you.
          </p>
        </div>
      </section>

      <ErrorNote error={error} />
      {!isLoading && jobs?.length === 0 && (
        <Empty title="No jobs yet">
          Start one with <b>New job</b>: upload test cases or a PRD, add Figma and a build. Tick <i>Dry run</i> to see the pipeline
          without using AI.
        </Empty>
      )}

      {needYou.length > 0 && (
        <section>
          <h2 className="mb-3 flex items-center gap-2 text-sm font-bold uppercase tracking-[0.14em] text-slate-500">
            <span className="h-2 w-2 rounded-full bg-sun-400 ring-4 ring-sun-400/30" /> Waiting for you
          </h2>
          <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
            {needYou.map((j) => <JobCard key={j.id} j={j} onOpen={() => nav(`/jobs/${j.id}`)} />)}
          </div>
        </section>
      )}

      {!!jobs?.length && (
        <section>
          <h2 className="mb-3 text-sm font-bold uppercase tracking-[0.14em] text-slate-500">All jobs</h2>
          <div className="card overflow-hidden">
            <table className="w-full text-sm">
              <thead className="border-b border-slate-100 text-left text-xs font-bold uppercase tracking-wider text-slate-500">
                <tr>
                  <th className="px-5 py-3">Job</th>
                  <th className="px-5 py-3">App</th>
                  <th className="px-5 py-3">Results</th>
                  <th className="px-5 py-3">Now</th>
                  <th className="px-5 py-3">Status</th>
                  <th className="px-5 py-3 text-right">Updated</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {jobs.map((j) => (
                  <tr key={j.id} className="cursor-pointer transition hover:bg-brand-50/40" onClick={() => nav(`/jobs/${j.id}`)}>
                    <td className="px-5 py-3.5">
                      <p className="font-bold text-slate-900">{j.name}</p>
                      <p className="font-mono text-xs text-slate-500">
                        {j.feature_key}
                        {j.dry_run && " · dry run"}
                      </p>
                    </td>
                    <td className="px-5 py-3.5 text-slate-600">
                      {APP_LABELS[j.app] ?? j.app} <span className="text-slate-400">· {j.environment.toUpperCase()}</span>
                    </td>
                    <td className="px-5 py-3.5"><Results r={j.results} /></td>
                    <td className="px-5 py-3.5 text-slate-600">{j.current_step_label ?? "—"}</td>
                    <td className="px-5 py-3.5"><StatusBadge status={j.status} /></td>
                    <td className="px-5 py-3.5 text-right text-slate-500">{timeAgo(j.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}

function JobCard({ j, onOpen }: { j: Job; onOpen: () => void }) {
  return (
    <button onClick={onOpen} className="card group flex flex-col gap-3 p-5 text-left transition hover:-translate-y-0.5 hover:border-brand-200 hover:shadow-brand">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="truncate text-base font-bold text-slate-900">{j.name}</p>
          <p className="font-mono text-xs text-slate-500">{j.feature_key} · {j.environment.toUpperCase()}</p>
        </div>
        <StatusBadge status={j.status} />
      </div>
      <p className="text-sm text-slate-700">
        <span className="text-slate-500">{j.status === "failed" ? "Stopped at" : "Waiting at"}</span> <b>{j.current_step_label ?? "—"}</b>
      </p>
      <div className="flex items-center justify-between">
        <Results r={j.results} />
        <span className="text-sm font-bold text-brand-600 group-hover:underline">Open →</span>
      </div>
    </button>
  );
}

/** Plan size, and each case's newest result on any device (cases that never ran aren't counted). */
function Results({ r }: { r?: { cases: number; passed: number; failed: number } }) {
  if (!r || (!r.cases && !r.passed && !r.failed)) return <span className="text-slate-400">—</span>;
  return (
    <div className="space-y-1">
      <p className="font-semibold text-slate-700">{r.cases} cases</p>
      {r.passed + r.failed > 0 ? (
        <div className="flex items-center gap-2 text-xs">
          <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-medium text-emerald-700">{r.passed} passed</span>
          <span className="rounded-full bg-red-50 px-2 py-0.5 font-medium text-red-700">{r.failed} failed</span>
        </div>
      ) : (
        <p className="text-xs text-slate-400">Not run yet</p>
      )}
    </div>
  );
}
