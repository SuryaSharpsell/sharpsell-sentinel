import { useQuery } from "@tanstack/react-query";
import { PlainError } from "../components/PlainError";
import { api, type Job, type Platform, type Report, type ReportFlow } from "../api/client";
import { TYPE_LABEL } from "../components/caseMeta";
import { Empty, ErrorNote, timeAgo } from "../components/ui";

const PLATFORM_LABEL: Record<Platform, string> = { ios: "iOS", android: "Android", web: "Web" };
const CAUSE_LABEL: Record<string, string> = {
  missing_id: "missing ID",
  app_bug: "app bug",
  test_data: "test data",
  environment: "environment",
  lint: "lint",
  admin_setup: "admin setup failed",
};
const STATE_STYLE: Record<string, string> = {
  passed: "bg-emerald-50 text-emerald-700",
  blocked: "bg-red-50 text-red-700",
};

/** The report (step 8): plan, flows with each one's latest evidence, step 7's suite runs and the manual cases. */
export default function JobReport({ job }: { job: Job }) {
  const s9 = job.steps?.find((s) => s.key === "s9_report");
  const { data: report, error, isLoading } = useQuery({
    queryKey: ["report", job.id, s9?.ended_at],
    queryFn: () => api.report(job.id),
    enabled: s9?.status === "done" || s9?.status === "failed",
    retry: false,
  });
  if (!s9 || (s9.status !== "done" && s9.status !== "failed"))
    return <Empty title="No report yet">Step 8 writes the report once step 7 has run the suite.</Empty>;
  if (error) return <ErrorNote error={error} />;
  if (isLoading || !report) return null;

  const manual = report.manual.length;
  const passed = report.flows.filter((f) => f.state === "passed").length;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <p className="text-sm text-slate-500">
          Plan v{report.plan_version}
          {report.generated_at && ` · written ${timeAgo(report.generated_at)}`}
          {report.branch && (
            <>
              {" · "}committed to local branch <span className="font-mono text-slate-700">{report.branch.name}</span>
              {report.branch.commit && <span className="font-mono"> @ {report.branch.commit}</span>} (not pushed)
            </>
          )}
        </p>
        <a className="btn-secondary py-1.5 text-xs" href={`/api/jobs/${job.id}/summary.md`}>
          Download summary.md
        </a>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Tile label="Test cases" value={report.cases} note={`${report.cases - manual} automated · ${manual} manual`} />
        <Tile
          label="Requirements covered"
          value={`${report.coverage.covered} / ${report.coverage.requirements}`}
          note={report.coverage.uncovered.length ? `Not covered: ${report.coverage.uncovered.join(", ")}` : "All covered"}
        />
        <Tile label="Flows passed" value={`${passed} / ${report.flows.length}`} note={blockedNote(report.flows)} />
        <Tile
          label="Suite run (step 7)"
          value={report.runs.map((r) => `${r.passed}/${r.passed + r.failed}`).join(" · ") || "-"}
          note={report.runs.map((r) => `${PLATFORM_LABEL[r.platform]} · ${r.device}`).join(" · ") || "No run"}
        />
      </div>

      <div className="card overflow-hidden">
        <h3 className="border-b border-slate-100 px-4 py-2.5 text-sm font-semibold">Plan by type</h3>
        <ul className="flex flex-wrap gap-x-6 gap-y-1 px-4 py-3 text-sm">
          {Object.entries(report.by_type).map(([t, n]) => (
            <li key={t}>
              <span className="text-slate-500">{TYPE_LABEL[t] ?? t}:</span> <span className="font-medium">{n}</span>
            </li>
          ))}
        </ul>
      </div>

      {report.flows.length > 0 && (
        <div className="card overflow-hidden">
          <h3 className="border-b border-slate-100 px-4 py-2.5 text-sm font-semibold">Flows written by Test Pilot</h3>
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-500">
              <tr>
                <th className="px-4 py-2">Case</th>
                <th className="px-3 py-2">Result</th>
                <th className="px-3 py-2">Fixes</th>
                <th className="px-3 py-2">Evidence (latest run)</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {report.flows.map((f) => (
                <FlowRow key={f.tc_id} f={f} evidence={report.evidence} />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="card overflow-hidden">
        <h3 className="border-b border-slate-100 px-4 py-2.5 text-sm font-semibold">Suite runs (step 7, before any fix)</h3>
        {report.runs.length ? (
          <ul className="divide-y divide-slate-100 text-sm">
            {report.runs.map((r) => (
              <li key={r.run_id} className="flex items-center justify-between gap-3 px-4 py-2.5">
                <span>
                  Run {r.run_id} · {PLATFORM_LABEL[r.platform]} · {r.device}:{" "}
                  <span className="font-medium">
                    {r.passed} passed, {r.failed} failed
                  </span>
                </span>
                <EvidenceLink runId={r.run_id} evidence={report.evidence} label="Evidence report" />
              </li>
            ))}
          </ul>
        ) : (
          <p className="px-4 py-3 text-sm text-slate-500">No run.</p>
        )}
      </div>

      {manual > 0 && (
        <div className="card overflow-hidden">
          <h3 className="border-b border-slate-100 px-4 py-2.5 text-sm font-semibold">Manual cases ({manual})</h3>
          <ul className="divide-y divide-slate-100 text-sm">
            {report.manual.map((c) => (
              <li key={c.id} className="px-4 py-2.5">
                <p>
                  <span className="mr-2 font-mono text-xs text-brand-600">{c.id}</span>
                  {c.title} <span className="text-xs text-slate-500">({TYPE_LABEL[c.type] ?? c.type})</span>
                </p>
                <p className="mt-0.5 text-xs text-slate-500">{c.reason}</p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function blockedNote(flows: ReportFlow[]): string {
  const causes: Record<string, number> = {};
  for (const f of flows) if (f.state === "blocked") causes[f.blocked_reason ?? "other"] = (causes[f.blocked_reason ?? "other"] ?? 0) + 1;
  const parts = Object.entries(causes).map(([c, n]) => `${n} ${CAUSE_LABEL[c] ?? c}`);
  return parts.length ? `Blocked: ${parts.join(", ")}` : "None blocked";
}

function Tile({ label, value, note }: { label: string; value: string | number; note: string }) {
  return (
    <div className="card p-4">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      <p className="mt-1 text-xs text-slate-500">{note}</p>
    </div>
  );
}

function FlowRow({ f, evidence }: { f: ReportFlow; evidence: Report["evidence"] }) {
  const platforms = Object.entries(f.platforms ?? {}) as [Platform, NonNullable<ReportFlow["platforms"]>[Platform]][];
  const reason = platforms.map(([, r]) => r?.reason).find(Boolean) ?? f.last_error;
  return (
    <tr className="align-top">
      <td className="px-4 py-2.5">
        <p>
          <span className="mr-2 font-mono text-xs text-brand-600">{f.tc_id}</span>
          {f.title}
        </p>
        {f.state === "blocked" && reason && <div className="mt-0.5"><PlainError compact error={reason} /></div>}
      </td>
      <td className="whitespace-nowrap px-3 py-2.5">
        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${STATE_STYLE[f.state] ?? "bg-slate-100 text-slate-600"}`}>{f.state}</span>
        {f.state === "blocked" && f.blocked_reason && (
          <span className="ml-1.5 text-xs text-red-700">{CAUSE_LABEL[f.blocked_reason] ?? f.blocked_reason}</span>
        )}
      </td>
      <td className="px-3 py-2.5 tabular-nums">{f.fixes}</td>
      <td className="whitespace-nowrap px-3 py-2.5">
        {platforms.length ? (
          <span className="flex flex-col gap-0.5">
            {platforms.map(([p, r]) =>
              r?.run_id ? <EvidenceLink key={p} runId={r.run_id} evidence={evidence} label={`${PLATFORM_LABEL[p]} · run ${r.run_id}`} /> : null,
            )}
          </span>
        ) : (
          <span className="text-xs text-slate-400">Not run</span>
        )}
      </td>
    </tr>
  );
}

function EvidenceLink({ runId, evidence, label }: { runId: number; evidence: Report["evidence"]; label: string }) {
  if (!evidence[String(runId)]) return <span className="text-xs text-slate-400">{label} (no evidence)</span>;
  return (
    <a className="text-xs text-brand-600 hover:underline" href={`/api/runs/${runId}/files/evidence.html`} target="_blank" rel="noreferrer">
      {label}
    </a>
  );
}
