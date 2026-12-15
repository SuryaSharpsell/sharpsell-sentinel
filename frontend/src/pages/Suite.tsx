import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type JobFlow, type Platform, type Suite } from "../api/client";
import { useJobLive } from "../api/live";
import { PriorityBadge } from "../components/caseMeta";
import { Empty, ErrorNote, Spinner, timeAgo } from "../components/ui";
import { LiveRun, RunList } from "./JobFlows";
import { FixQueue } from "../components/FixQueue";

const PLATFORM_LABEL: Record<Platform, string> = { ios: "iOS", android: "Android", web: "Web" };

/** The shared suite: every flow that passed step 7, from every job, grouped by feature. Run a group or all of it. */
export default function SuitePage() {
  const qc = useQueryClient();
  const { data: suite, error } = useQuery({ queryKey: ["suite"], queryFn: api.suite });
  const { data: runs = [] } = useQuery({ queryKey: ["runs", "suite"], queryFn: api.suiteRuns });
  const { events } = useJobLive("suite");
  const [shown, setShown] = useState<number | null>(null);
  const rebuild = useMutation({ mutationFn: api.rebuildSuite, onSuccess: (s) => qc.setQueryData(["suite"], s) });
  const commit = useMutation({ mutationFn: api.commitSuite });

  if (error) return <ErrorNote error={error} />;
  if (!suite) return <div className="flex justify-center py-16 text-slate-400"><Spinner className="h-6 w-6" /></div>;
  const nFlows = suite.groups.reduce((n, g) => n + g.flows.length, 0);
  const live = runs.find((r) => r.status === "running") ?? runs.find((r) => r.status === "queued") ?? (shown ? runs.find((r) => r.id === shown) : runs[0]);
  const titles = suite.groups.flatMap((g) => g.flows.map((f) => ({ tc_id: f.tc_id, title: f.title }))) as unknown as JobFlow[];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="eyebrow">Shared across jobs</p>
          <h1 className="mt-1 text-3xl font-extrabold tracking-tight">Test suite</h1>
          <p className="text-sm text-slate-500">
            {nFlows} flow{nFlows === 1 ? "" : "s"} in {suite.groups.length} feature group{suite.groups.length === 1 ? "" : "s"}, from every job ·
            a flow joins when step 7 passes it · built {timeAgo(suite.built_at)}
          </p>
        </div>
        <div className="flex gap-2">
          <button className="btn-secondary py-1.5 text-xs" disabled={rebuild.isPending} onClick={() => rebuild.mutate()}>
            {rebuild.isPending ? "Rebuilding…" : "Rebuild"}
          </button>
          <button className="btn-secondary py-1.5 text-xs" disabled={commit.isPending || !nFlows} onClick={() => commit.mutate()}
            title={`Commits the group folders and suite files to the local branch ${suite.branch} in the app repo (never pushed)`}>
            {commit.isPending ? "Committing…" : `Commit to ${suite.branch}`}
          </button>
        </div>
      </div>
      <ErrorNote error={rebuild.error ?? commit.error} />
      {commit.data && (
        <p className="text-sm text-emerald-700">
          {commit.data.new_commit ? "Committed" : "Already committed"} {commit.data.files} files to local branch{" "}
          <span className="font-mono">{commit.data.branch}</span> @ <span className="font-mono">{commit.data.commit}</span> (not pushed).
        </p>
      )}

      {!nFlows ? (
        <Empty title="No flows in the suite yet">
          Flows join the suite when step 7 passes them. Each lands in its feature group's folder, from the Feature column of the test cases.
        </Empty>
      ) : (
        <div className="grid gap-5 lg:grid-cols-[minmax(320px,380px)_1fr]">
          <SuiteRunPanel suite={suite} />
          {live ? <LiveRun jobId="suite" run={live} events={events} jobFlows={titles} jobRunning={false} /> : (
            <Empty title="No runs yet">Pick a device and the groups to run. The app keeps running between the flows of a group.</Empty>
          )}
        </div>
      )}
      <FixQueue />
      <RunList runs={runs} onShow={setShown} shownId={live?.id} />
      {suite.groups.map((g) => <GroupCard key={g.slug} suite={suite} slug={g.slug} />)}
      <p className="text-xs text-slate-500">
        From the command line, in the suite folder ({suite.root}, or {suite.maestro_suite}/ on the {suite.branch} branch):{" "}
        <span className="font-mono">maestro test --config &lt;group&gt;/_suite.yaml &lt;group&gt;</span> runs one group;{" "}
        <span className="font-mono">maestro test --config testpilot_suite.yaml .</span> runs them all. Pass{" "}
        <span className="font-mono">-e APP_ID=…</span> as for any flow.
      </p>
    </div>
  );
}

function SuiteRunPanel({ suite }: { suite: Suite }) {
  const qc = useQueryClient();
  const [platform, setPlatform] = useState<Platform>("android");
  const [deviceId, setDeviceId] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set(suite.groups.map((g) => g.slug)));
  const [sends, setSends] = useState(false);
  const [booting, setBooting] = useState(false);
  const { data: devices = [], refetch } = useQuery({
    queryKey: ["devices"],
    queryFn: api.devices,
    refetchInterval: (q) => (booting || q.state.data?.some((d) => d.state === "booting") ? 3000 : false),
  });
  const mine = devices.filter((d) => d.platform === platform);
  const booted = mine.filter((d) => d.state === "booted");
  const off = mine.filter((d) => d.state === "off");
  useEffect(() => {
    if (!booted.some((d) => d.id === deviceId)) setDeviceId(booted[0]?.id ?? "");
    if (booting && booted.length) setBooting(false);
  }, [platform, devices]); // eslint-disable-line react-hooks/exhaustive-deps
  const boot = useMutation({ mutationFn: (id: string) => api.bootDevice(platform, id), onSuccess: () => { setBooting(true); refetch(); } });

  const count = useMemo(() => {
    let n = 0;
    for (const g of suite.groups) {
      if (!picked.has(g.slug)) continue;
      for (const f of g.flows) {
        if (f.sends && !sends) continue;
        if (f.platforms.length && !f.platforms.includes(platform)) continue;
        if (platform === "web" ? f.web_file : true) n++;
      }
    }
    return n;
  }, [suite, picked, sends, platform]);
  const all = picked.size === suite.groups.length;
  const run = useMutation({
    mutationFn: () => api.runSuite({ platform, device_id: deviceId, groups: all ? [] : [...picked], include_sends: sends, headless: false }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["runs", "suite"] }),
  });
  const toggle = (slug: string) => setPicked((s) => {
    const next = new Set(s);
    if (next.has(slug)) next.delete(slug);
    else next.add(slug);
    return next;
  });

  return (
    <div className="card space-y-4 p-4">
      <h3 className="text-sm font-semibold">Run the suite</h3>
      <div className="flex rounded-lg bg-slate-100 p-1 text-sm">
        {(["ios", "android", "web"] as Platform[]).map((p) => (
          <button key={p} onClick={() => setPlatform(p)} className={`flex-1 rounded-md py-1.5 ${platform === p ? "bg-white font-medium shadow-sm" : "text-slate-600"}`}>
            {PLATFORM_LABEL[p]}
          </button>
        ))}
      </div>
      <div>
        <label className="label">Device</label>
        {booted.length ? (
          <select className="input" value={deviceId} onChange={(e) => setDeviceId(e.target.value)}>
            {booted.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </select>
        ) : (
          <div className="flex gap-2">
            <p className="flex-1 text-xs text-amber-700">Nothing is running. Boot one; its window shows the run live.</p>
            {off[0] && <button className="btn-secondary py-1 text-xs" disabled={boot.isPending || booting} onClick={() => boot.mutate(off[0].id)}>Boot {off[0].name}</button>}
          </div>
        )}
        <p className="hint">Uses the app already installed on the device (install a job's build from its Flows tab).</p>
      </div>
      <div>
        <div className="mb-1 flex items-center justify-between">
          <label className="label mb-0">Feature groups</label>
          <button className="text-xs text-brand-600 hover:underline" onClick={() => setPicked(all ? new Set() : new Set(suite.groups.map((g) => g.slug)))}>
            {all ? "None" : "All"}
          </button>
        </div>
        <ul className="space-y-1">
          {suite.groups.map((g) => (
            <li key={g.slug}>
              <label className="flex items-center gap-2 text-sm">
                <input type="checkbox" checked={picked.has(g.slug)} onChange={() => toggle(g.slug)} />
                <span className="flex-1">{g.name}</span>
                <span className="text-xs text-slate-400">{g.flows.length} flow{g.flows.length === 1 ? "" : "s"}</span>
              </label>
            </li>
          ))}
        </ul>
      </div>
      <label className="flex items-start gap-2 text-xs text-slate-600">
        <input type="checkbox" className="mt-0.5" checked={sends} onChange={(e) => setSends(e.target.checked)} />
        Include flows that send a real WhatsApp message (use a test recipient)
      </label>
      <ErrorNote error={run.error} />
      <button className="btn-primary w-full" disabled={!deviceId || !count || run.isPending} onClick={() => run.mutate()}>
        {run.isPending ? "Starting…" : all ? `Run the whole suite (${count} flows)` : `Run ${picked.size} group${picked.size === 1 ? "" : "s"} (${count} flows)`}
      </button>
      <p className="hint">One Maestro session: each group's flows run in order, starting from the group's start subflow, so the app restarts only when a case needs it.</p>
    </div>
  );
}

function GroupCard({ suite, slug }: { suite: Suite; slug: string }) {
  const g = suite.groups.find((x) => x.slug === slug)!;
  return (
    <div className="card overflow-x-auto">
      <div className="flex flex-wrap items-baseline justify-between gap-2 border-b border-slate-100 px-4 py-2.5">
        <h3 className="text-sm font-semibold">
          {g.name} <span className="font-normal text-slate-500">· {g.flows.length} flow{g.flows.length === 1 ? "" : "s"}</span>
        </h3>
        <span className="font-mono text-xs text-slate-400">{suite.maestro_suite}/{g.slug}/_suite.yaml</span>
      </div>
      <table className="w-full min-w-[640px] text-left text-sm">
        <tbody className="divide-y divide-slate-100">
          {g.flows.map((f, i) => (
            <tr key={f.tc_id} className="align-top">
              <td className="w-8 px-3 py-2 text-xs text-slate-400">{i + 1}</td>
              <td className="px-3 py-2">
                <span className="mr-2 font-mono text-xs text-brand-600">{f.tc_id}</span>
                {f.title}
                {f.fresh_app && <span className="ml-2 rounded-full bg-amber-50 px-2 py-0.5 text-[11px] text-amber-800" title="Tagged fresh-app: restarts the app">fresh app</span>}
                {f.sends && <span className="ml-2 rounded-full bg-red-50 px-2 py-0.5 text-[11px] text-red-700">sends a message</span>}
              </td>
              <td className="px-3 py-2"><PriorityBadge priority={f.priority} /></td>
              <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">{f.platforms.map((p) => PLATFORM_LABEL[p as Platform] ?? p).join(" · ")}</td>
              <td className="whitespace-nowrap px-3 py-2 text-xs">
                <Link className="text-brand-600 hover:underline" to={`/jobs/${f.job_id}`}>{f.job_name}</Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

