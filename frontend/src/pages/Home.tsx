import { useQuery } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { api } from "../api/client";
import { APP_LABELS, Empty, ErrorNote, StatusBadge, timeAgo } from "../components/ui";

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

  return (
    <div>
      <SetupChecks />
      <div className="mb-5 flex items-end justify-between">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Jobs</h1>
          <p className="mt-1 text-sm text-slate-500">Each job takes one feature from PRD and Figma to tested Maestro flows.</p>
        </div>
        <Link to="/new" className="btn-primary">
          <span className="text-lg leading-none">+</span> New job
        </Link>
      </div>
      <ErrorNote error={error} />
      {!isLoading && jobs?.length === 0 && (
        <Empty title="No jobs yet">
          Start one with <b>New job</b>: upload a PRD, add Figma and a build. Tick <i>Dry run</i> to see the pipeline without
          using AI.
        </Empty>
      )}
      {!!jobs?.length && (
        <div className="card overflow-hidden">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2.5">Job</th>
                <th className="px-4 py-2.5">App</th>
                <th className="px-4 py-2.5">Test cases</th>
                <th className="px-4 py-2.5">Current step</th>
                <th className="px-4 py-2.5">Status</th>
                <th className="px-4 py-2.5 text-right">Updated</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {jobs.map((j) => (
                <tr key={j.id} className="cursor-pointer hover:bg-slate-50" onClick={() => nav(`/jobs/${j.id}`)}>
                  <td className="px-4 py-3">
                    <p className="font-medium text-slate-900">{j.name}</p>
                    <p className="text-xs text-slate-500">
                      {j.feature_key}
                      {j.dry_run && " · dry run"}
                    </p>
                  </td>
                  <td className="px-4 py-3 text-slate-600">
                    {APP_LABELS[j.app] ?? j.app} <span className="text-slate-400">· {j.environment}</span>
                  </td>
                  <td className="px-4 py-3">
                    <Results r={j.results} />
                  </td>
                  <td className="px-4 py-3 text-slate-600">{j.current_step_label ?? "—"}</td>
                  <td className="px-4 py-3">
                    <StatusBadge status={j.status} />
                  </td>
                  <td className="px-4 py-3 text-right text-slate-500">{timeAgo(j.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

/** Plan size, and each case's newest result on any device (cases that never ran aren't counted). */
function Results({ r }: { r?: { cases: number; passed: number; failed: number } }) {
  if (!r || (!r.cases && !r.passed && !r.failed)) return <span className="text-slate-400">—</span>;
  return (
    <div className="space-y-1">
      <p className="text-slate-700">{r.cases} cases</p>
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
