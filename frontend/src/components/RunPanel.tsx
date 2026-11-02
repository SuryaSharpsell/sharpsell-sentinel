import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Flow, type Platform } from "../api/client";
import { ErrorNote, Spinner } from "./ui";

const PLATFORMS: { key: Platform; label: string }[] = [
  { key: "ios", label: "iOS" },
  { key: "android", label: "Android" },
  { key: "web", label: "Web" },
];
// Tags that mean a flow sends a real message or needs special data/links (config.yaml excludeTags)
const RISKY = ["sends-message", "can-send"];

/** Choose platform, device and flows, then Run. The Simulator / emulator / Chrome window is the live view. */
export function RunPanel({ jobId, flows }: { jobId: string; flows: Flow[] }) {
  const qc = useQueryClient();
  const [platform, setPlatform] = useState<Platform>("ios");
  const [deviceId, setDeviceId] = useState("");
  const [mode, setMode] = useState<"default" | "pick">("default");
  const [picked, setPicked] = useState<string[]>([]);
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
  const chosen = mode === "default" ? [] : picked.filter((p) => forPlatform.some((f) => f.file === p));
  const risky = forPlatform.filter((f) => chosen.includes(f.file) && f.tags.some((t) => RISKY.includes(t)));

  const boot = useMutation({
    mutationFn: (id: string) => api.bootDevice(platform, id),
    onSuccess: (r) => {
      setNote(r.message);
      setBooting(true);
      refetch();
    },
  });
  const run = useMutation({
    mutationFn: () => api.startRun(jobId, { platform, device_id: platform === "web" ? "chromium" : deviceId, flows: chosen, install_build: install, headless }),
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
          <label className="flex items-center gap-2">
            <input type="radio" checked={mode === "default"} onChange={() => setMode("default")} />
            {platform === "web" ? `All web flows (${defaultCount})` : `Default suite (${defaultCount}, from config.yaml; never sends messages)`}
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" checked={mode === "pick"} onChange={() => setMode("pick")} />
            Pick flows
          </label>
        </div>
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
                  <span className="block truncate text-slate-800">{f.name}</span>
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
            {risky.length} picked flow(s) can send a real WhatsApp message ({risky.map((f) => f.stem).join(", ")}). Use a test recipient.
          </p>
        )}
      </div>

      <button className="btn-primary w-full" disabled={!canRun} onClick={() => run.mutate()}>
        {run.isPending && <Spinner />} Run {mode === "pick" ? `${chosen.length} flow${chosen.length === 1 ? "" : "s"}` : "suite"}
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
