import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Flow, type JobFlow, type Platform } from "../api/client";
import { ErrorNote, Spinner } from "./ui";

const PLATFORMS: { key: Platform; label: string }[] = [
  { key: "ios", label: "iOS" },
  { key: "android", label: "Android" },
  { key: "web", label: "Web" },
];
// Tags that mean a flow sends a real message or needs special data/links (config.yaml excludeTags)
const RISKY = ["sends-message", "can-send"];
const PRIORITIES = ["P0", "P1", "P2", "P3"];
const STATE_STYLE: Record<string, string> = { passed: "text-emerald-700", blocked: "text-red-700" };

/** Choose platform, device and flows (this job's by priority, the default suite, or picked), then Run. */
export function RunPanel({ jobId, flows, jobFlows }: { jobId: string; flows: Flow[]; jobFlows: JobFlow[] }) {
  const qc = useQueryClient();
  const [platform, setPlatform] = useState<Platform>("ios");
  const [deviceId, setDeviceId] = useState("");
  const [mode, setMode] = useState<"job" | "default" | "pick">(jobFlows.length ? "job" : "default");
  const [picked, setPicked] = useState<string[]>([]);
  const [prios, setPrios] = useState<string[]>(["P0"]);
  const [unticked, setUnticked] = useState<string[]>([]);
  const [install, setInstall] = useState(true);
  const [headless, setHeadless] = useState(false);
  const [booting, setBooting] = useState(false);
  const [note, setNote] = useState("");

  const { data: devices = [], refetch, isFetching } = useQuery({
    queryKey: ["devices"],
    queryFn: api.devices,
    refetchInterval: (q) => (booting || q.state.data?.some((d) => d.state === "booting") ? 3000 : false), // only while one is starting
  });
  const { data: builds } = useQuery({ queryKey: ["builds", jobId], queryFn: () => api.builds(jobId) });

  const mine = devices.filter((d) => d.platform === platform);
  const booted = mine.filter((d) => d.state === "booted");
  const off = mine.filter((d) => d.state === "off");
  const starting = mine.filter((d) => d.state === "booting");
  useEffect(() => {
    if (!booted.some((d) => d.id === deviceId)) setDeviceId(booted[0]?.id ?? "");
    if (booting && booted.length) setBooting(false);
  }, [platform, devices]); // eslint-disable-line react-hooks/exhaustive-deps

  const forPlatform = useMemo(() => flows.filter((f) => (platform === "web" ? f.platform === "web" : f.platform === "mobile")), [flows, platform]);
  const defaultCount = platform === "web" ? forPlatform.length : forPlatform.filter((f) => f.default).length;
  // this job's flows on this platform (web runs the web wrapper), narrowed by the priority chips
  const mineJob = useMemo(
    () => jobFlows.filter((f) => platform !== "web" || f.web_file).map((f) => ({ ...f, run: platform === "web" ? f.web_file! : f.file })),
    [jobFlows, platform],
  );
  const jobPrios = PRIORITIES.filter((p) => mineJob.some((f) => f.priority === p));
  const inPrio = mineJob.filter((f) => prios.includes(f.priority ?? ""));
  const jobChosen = inPrio.filter((f) => !unticked.includes(f.file));
  const chosen =
    mode === "default" ? [] : mode === "job" ? jobChosen.map((f) => f.run) : picked.filter((p) => forPlatform.some((f) => f.file === p));
  const risky =
    mode === "job"
      ? jobChosen.filter((f) => f.tags.some((t) => RISKY.includes(t))).map((f) => f.tc_id)
      : forPlatform.filter((f) => chosen.includes(f.file) && f.tags.some((t) => RISKY.includes(t))).map((f) => f.stem);
  const pickPrios = PRIORITIES.filter((p) => forPlatform.some((f) => f.priority === p));

  const boot = useMutation({
    mutationFn: (id: string) => api.bootDevice(platform, id),
    onSuccess: (r) => {
      setNote(r.message);
      setBooting(true);
      refetch();
    },
  });
  const run = useMutation({
    mutationFn: () =>
      api.startRun(jobId, {
        platform, device_id: platform === "web" ? "chromium" : deviceId, flows: chosen, install_build: install, headless,
        ...(mode === "job" ? { source: "job" as const } : {}),
      }),
    onSuccess: () => {
      setNote("");
      qc.invalidateQueries({ queryKey: ["runs", jobId] });
    },
  });
  const studio = useMutation({ mutationFn: api.maestroStudio, onSuccess: (r) => setNote(r.message) });
  const buildInput = useRef<HTMLInputElement>(null);
  const addBuild = useMutation({
    mutationFn: (f: File) => api.addBuild(jobId, f),
    onSuccess: (r) => {
      setNote(
        r.note ??
          `Build added${r.app_id ? `: ${r.app_id}` : ""}${r.version ? ` ${r.version}` : ""}` +
            (r.warning ? ". This app ID is not listed in config.toml for this app." : ""),
      );
      qc.invalidateQueries({ queryKey: ["builds", jobId] });
    },
  });

  const build = platform !== "web" ? builds?.[platform] : undefined;
  const canRun = (platform === "web" || !!deviceId) && (mode === "default" || chosen.length > 0) && !run.isPending;

  return (
    <div className="card space-y-4 p-4">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold">Run flows</h3>
        <button className="text-xs text-indigo-600 hover:underline" disabled={studio.isPending} onClick={() => studio.mutate()}>
          Open Maestro Studio
        </button>
      </div>

      <div className="flex gap-1 rounded-lg bg-slate-100 p-0.5 text-sm">
        {PLATFORMS.map((p) => (
          <button
            key={p.key}
            onClick={() => setPlatform(p.key)}
            className={`flex-1 rounded-md px-3 py-1.5 ${platform === p.key ? "bg-white font-medium text-slate-900 shadow-sm" : "text-slate-500"}`}
          >
            {p.label}
          </button>
        ))}
      </div>

      {platform !== "web" ? (
        <div>
          <div className="flex items-center justify-between">
            <label className="label">Device</label>
            <button className="text-xs text-slate-400 hover:text-indigo-600" onClick={() => refetch()} disabled={isFetching}>
              {isFetching ? "Checking…" : "Refresh"}
            </button>
          </div>
          {starting.length > 0 && !booted.length && (
            <p className="mb-1.5 flex items-center gap-1.5 text-xs text-slate-500"><Spinner className="h-3 w-3" /> {starting[0].name} is starting…</p>
          )}
          {booted.length ? (
            <select className="input py-1.5" aria-label="Device" value={deviceId} onChange={(e) => setDeviceId(e.target.value)}>
              {booted.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} {d.os && `· ${d.os}`}
                </option>
              ))}
            </select>
          ) : (
            <BootPicker off={off} onBoot={(id) => boot.mutate(id)} busy={boot.isPending || booting} platform={platform} />
          )}
          {build && (
            <div className="mt-2 space-y-1 text-xs text-slate-500">
              <p>
                APP_ID: <span className="font-mono text-slate-700">{build.app_id || "flow default"}</span>
              </p>
              <p>
                {build.has_build ? (
                  <>Build: <span className="text-slate-700">{build.file}</span>{build.version && ` · ${build.version}`} · </>
                ) : (
                  <>No {platform === "ios" ? "iOS simulator build" : "APK"} in this job, so the app already on the device is tested. </>
                )}
                <button className="text-indigo-600 hover:underline" disabled={addBuild.isPending} onClick={() => buildInput.current?.click()}>
                  {addBuild.isPending ? "Uploading…" : build.has_build ? "Replace" : `Add ${platform === "ios" ? "iOS .app (zipped)" : "APK"}`}
                </button>
                <input
                  ref={buildInput}
                  type="file"
                  className="hidden"
                  accept={platform === "ios" ? ".zip" : ".apk"}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) addBuild.mutate(f);
                    e.target.value = "";
                  }}
                />
              </p>
              {build.has_build && (
                <label className="flex items-center gap-1.5">
                  <input type="checkbox" checked={install} onChange={(e) => setInstall(e.target.checked)} />
                  Install this job's build first (skipped if the device already has it)
                </label>
              )}
            </div>
          )}
        </div>
      ) : (
        <div className="space-y-1 text-xs text-slate-500">
          <p>Runs in Maestro's Chrome with the web/ flows. The job's web URL is passed as WEB_URL; it needs the app's ?e2e=1 switch.</p>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={headless} onChange={(e) => setHeadless(e.target.checked)} />
            Headless (no browser window)
          </label>
        </div>
      )}

      <div>
        <label className="label">Flows</label>
        <div className="space-y-1.5 text-sm">
          {jobFlows.length > 0 && (
            <label className="flex items-center gap-2">
              <input type="radio" checked={mode === "job"} onChange={() => setMode("job")} />
              This job's flows ({mineJob.length}, written by Test Pilot) by priority
            </label>
          )}
          <label className="flex items-center gap-2">
            <input type="radio" checked={mode === "default"} onChange={() => setMode("default")} />
            {platform === "web" ? `All web flows (${defaultCount})` : `Default suite (${defaultCount}, from config.yaml; never sends messages)`}
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" checked={mode === "pick"} onChange={() => setMode("pick")} />
            Pick flows
          </label>
        </div>
        {mode === "job" && (
          <div className="mt-2 space-y-2">
            <div className="flex flex-wrap gap-1.5">
              {jobPrios.map((p) => {
                const on = prios.includes(p);
                return (
                  <button
                    key={p}
                    className={`rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${on ? "bg-indigo-600 text-white ring-indigo-600" : "bg-white text-slate-600 ring-slate-300"}`}
                    onClick={() => setPrios((x) => (on ? x.filter((y) => y !== p) : [...x, p]))}
                  >
                    {p} · {mineJob.filter((f) => f.priority === p).length}
                  </button>
                );
              })}
              {jobPrios.length > 1 && (
                <button className="text-xs text-indigo-600 hover:underline" onClick={() => setPrios(jobPrios)}>
                  All
                </button>
              )}
            </div>
            {inPrio.length ? (
              <div className="max-h-64 space-y-0.5 overflow-y-auto rounded-lg border border-slate-200 p-1.5">
                {inPrio.map((f) => (
                  <label key={f.file} className="flex items-start gap-2 rounded px-1.5 py-1 text-sm hover:bg-slate-50">
                    <input
                      type="checkbox"
                      className="mt-1"
                      checked={!unticked.includes(f.file)}
                      onChange={() => setUnticked((u) => (u.includes(f.file) ? u.filter((x) => x !== f.file) : [...u, f.file]))}
                    />
                    <span className="min-w-0">
                      <span className="block truncate text-slate-800">
                        <span className="mr-1.5 font-mono text-xs text-indigo-600">{f.tc_id}</span>
                        {f.title}
                      </span>
                      <span className="block text-[11px] text-slate-400">
                        {f.priority} · <span className={STATE_STYLE[f.state] ?? ""}>step 7: {f.state}</span>
                        {f.results[platform] && ` · last run ${f.results[platform]!.status}`}
                      </span>
                    </span>
                  </label>
                ))}
              </div>
            ) : (
              <p className="text-xs text-slate-500">No flows at {prios.join(", ") || "any priority"}{platform === "web" ? " for web" : ""}. Pick another priority.</p>
            )}
          </div>
        )}
        {mode === "pick" && pickPrios.length > 0 && (
          <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
            Select all:
            {pickPrios.map((p) => (
              <button
                key={p}
                className="rounded-full bg-white px-2 py-0.5 font-medium text-slate-600 ring-1 ring-inset ring-slate-300 hover:ring-indigo-400"
                onClick={() => setPicked((x) => [...new Set([...x, ...forPlatform.filter((f) => f.priority === p).map((f) => f.file)])])}
              >
                {p}
              </button>
            ))}
            <button className="text-indigo-600 hover:underline" onClick={() => setPicked([])}>
              Clear
            </button>
          </div>
        )}
        {mode === "pick" && (
          <div className="mt-2 max-h-64 space-y-0.5 overflow-y-auto rounded-lg border border-slate-200 p-1.5">
            {forPlatform.map((f) => (
              <label key={f.file} className="flex items-start gap-2 rounded px-1.5 py-1 text-sm hover:bg-slate-50">
                <input
                  type="checkbox"
                  className="mt-1"
                  checked={picked.includes(f.file)}
                  onChange={() => setPicked((p) => (p.includes(f.file) ? p.filter((x) => x !== f.file) : [...p, f.file]))}
                />
                <span className="min-w-0">
                  <span className="block truncate text-slate-800">
                    {f.priority && <span className="mr-1.5 text-xs font-medium text-slate-500">{f.priority}</span>}
                    {f.name}
                  </span>
                  <span className="block truncate font-mono text-[11px] text-slate-400">
                    {f.file}
                    {f.excluded_by.length > 0 && <span className="ml-1 text-amber-700">· {f.excluded_by.join(", ")}</span>}
                  </span>
                </span>
              </label>
            ))}
          </div>
        )}
        {risky.length > 0 && (
          <p className="mt-2 rounded-lg bg-amber-50 px-2.5 py-2 text-xs text-amber-900">
            {risky.length} picked flow(s) can send a real WhatsApp message ({risky.join(", ")}). Use a test recipient.
          </p>
        )}
      </div>

      <button className="btn-primary w-full" disabled={!canRun} onClick={() => run.mutate()}>
        {run.isPending && <Spinner />} Run {mode === "default" ? "suite" : `${chosen.length} flow${chosen.length === 1 ? "" : "s"}`}
      </button>
      <ErrorNote error={run.error || boot.error || studio.error || addBuild.error} />
      {note && <p className="text-xs text-slate-500">{note}</p>}
    </div>
  );
}

function BootPicker({ off, onBoot, busy, platform }: { off: { id: string; name: string; os: string }[]; onBoot: (id: string) => void; busy: boolean; platform: Platform }) {
  const [id, setId] = useState(off[0]?.id ?? "");
  useEffect(() => setId(off[0]?.id ?? ""), [off.length]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!off.length)
    return (
      <p className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-500">
        No {platform === "ios" ? "iOS simulator" : "Android emulator"} found. Create one in {platform === "ios" ? "Xcode" : "Android Studio"}.
      </p>
    );
  return (
    <div className="space-y-1.5">
      <p className="text-xs text-amber-800">Nothing is running. Boot one; its window is the live view.</p>
      <div className="flex gap-2">
        <select className="input py-1.5" aria-label="Device to boot" value={id} onChange={(e) => setId(e.target.value)}>
          {off.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name} {d.os && `· ${d.os}`}
            </option>
          ))}
        </select>
        <button className="btn-secondary shrink-0 py-1.5" disabled={busy || !id} onClick={() => onBoot(id)}>
          {busy ? <Spinner /> : "Boot"}
        </button>
      </div>
    </div>
  );
}
