import { useMemo, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate } from "react-router-dom";
import { api, type AiProvider } from "../api/client";
import { AiPicker } from "../components/AiPicker";
import { FilePick } from "../components/FilePick";
import { ErrorNote, Spinner } from "../components/ui";
import { SetupChecks } from "./Home";

export default function NewJob() {
  const nav = useNavigate();
  const qc = useQueryClient();
  const { data: meta } = useQuery({ queryKey: ["meta"], queryFn: api.meta });

  const [name, setName] = useState("");
  const [featureKey, setFeatureKey] = useState("");
  const [target, setTarget] = useState<"mobile" | "web">("mobile"); // the Sharpsell app, or the admin web app
  const [mobileApp, setMobileApp] = useState("common");
  const [environment, setEnvironment] = useState("dev");
  const [dryRun, setDryRun] = useState(false);
  const [figmaLinks, setFigmaLinks] = useState("");
  const [prdLinks, setPrdLinks] = useState("");
  const [webUrl, setWebUrl] = useState("");
  const [adminUrl, setAdminUrl] = useState("");
  const [ai, setAi] = useState<AiProvider | null>(null);
  const [prd, setPrd] = useState<File[]>([]);
  const [pngs, setPngs] = useState<File[]>([]);
  const [source, setSource] = useState<"prd" | "testcases">("prd");
  const [cases, setCases] = useState<File[]>([]);
  const [idList, setIdList] = useState<File[]>([]);
  const [apk, setApk] = useState<File[]>([]);
  const [ios, setIos] = useState<File[]>([]);

  const mobileApps = (meta?.apps ?? []).filter((a) => a.kind !== "web");
  const adminApp = meta?.apps.find((a) => a.kind === "web");
  const isAdmin = target === "web" && !!adminApp;
  const app = isAdmin ? adminApp.key : mobileApp;

  const envs = useMemo(() => {
    if (!meta) return ["dev", "uat"];
    const list = app === "both" ? meta.apps.filter((a) => a.kind !== "web").flatMap((a) => a.environments) : meta.apps.find((a) => a.key === app)?.environments ?? [];
    return Array.from(new Set(list)).filter((e) => e !== "prod");
  }, [meta, app]);

  const create = useMutation({
    mutationFn: () => {
      const f = new FormData();
      f.append("name", name);
      f.append("feature_key", featureKey);
      f.append("app", app);
      f.append("environment", envs.includes(environment) ? environment : envs[0] ?? "dev");
      f.append("dry_run", String(dryRun));
      f.append("figma_links", figmaLinks);
      f.append("prd_links", prdLinks);
      f.append("web_url", webUrl);
      if (!isAdmin && adminUrl.trim()) f.append("admin_url", adminUrl.trim());
      f.append("ai_provider", ai ?? "");
      f.append("source", source);
      prd.forEach((p) => f.append("prd", p));
      pngs.forEach((p) => f.append("figma_pngs", p));
      if (cases[0]) f.append("testcases", cases[0]);
      if (idList[0]) f.append("semantics_ids", idList[0]);
      if (!isAdmin && apk[0]) f.append("apk", apk[0]);
      if (!isAdmin && ios[0]) f.append("ios_app", ios[0]);
      return api.createJob(f);
    },
    onSuccess: (job) => {
      qc.invalidateQueries({ queryKey: ["jobs"] });
      nav(`/jobs/${job.id}`);
    },
  });

  const missing: string[] = [];
  if (!name.trim()) missing.push("job name");
  if (!dryRun) {
    if (source === "prd" && !prd.length && !prdLinks.trim()) missing.push("PRD file or Notion link");
    if (source === "testcases" && !cases.length) missing.push("test case sheet");
    if (!figmaLinks.trim() && !pngs.length) missing.push("Figma link or PNGs");
    if (isAdmin) {
      if (!webUrl.trim()) missing.push("admin web app URL");
    } else if (!apk.length && !ios.length && !webUrl.trim()) missing.push("a build or web URL");
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!missing.length) create.mutate();
  };

  return (
    <form onSubmit={submit} className="mx-auto max-w-3xl">
      <SetupChecks />
      <Link to="/" className="text-sm font-medium text-slate-500 hover:text-brand-700">
        ← All jobs
      </Link>
      <p className="eyebrow mt-4">New job</p>
      <h1 className="mt-1 text-3xl font-extrabold tracking-tight">Test one feature, end to end</h1>
      <p className="mt-1 text-sm text-slate-600">One job = one feature. Tell Test Pilot what to test and give it a build or a web URL; it plans, writes, runs and reports. Fields marked * are required.</p>

      <section className="card mt-6 space-y-4 p-5">
        <h2 className="flex items-center gap-2.5 text-base font-bold text-slate-900"><span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-600 text-sm text-white">1</span>Feature</h2>
        {adminApp && (
          <div role="radiogroup" aria-label="What do you want to test?">
            <span className="label">What do you want to test?</span>
            <div className="grid gap-2 sm:grid-cols-2">
              {([["mobile", "Sharpsell app", "The app sellers use, on Android, iOS or web"],
                 ["web", adminApp.label, "The admin panel, in a desktop browser"]] as const).map(([k, label, hint]) => (
                <button key={k} type="button" role="radio" aria-checked={target === k} onClick={() => setTarget(k)}
                  className={`rounded-lg border px-3 py-2 text-left text-sm ${target === k ? "border-brand-400 bg-brand-50" : "border-slate-200 hover:bg-slate-50"}`}>
                  <span className="block font-medium">{label}</span>
                  <span className="text-xs text-slate-500">{hint}</span>
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="grid gap-4 sm:grid-cols-[1fr_160px]">
          <div>
            <label className="label" htmlFor="name">
              Job name <span className="text-red-500">*</span>
            </label>
            <input id="name" className="input" placeholder="e.g. CommWiz share flow" value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div>
            <label className="label" htmlFor="fk">
              Feature key
            </label>
            <input
              id="fk"
              className="input uppercase"
              placeholder="auto"
              maxLength={8}
              value={featureKey}
              onChange={(e) => setFeatureKey(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, ""))}
            />
            <p className="hint">Used in IDs: REQ-{featureKey || "CW"}-01</p>
          </div>
        </div>
        <div className="grid gap-4 sm:grid-cols-2">
          {!isAdmin && <div>
            <span className="label">Which app?</span>
            <div className="flex gap-2">
              {[...mobileApps, { key: "both", label: "Both" }].map((a) => (
                <button
                  type="button"
                  key={a.key}
                  onClick={() => setMobileApp(a.key)}
                  className={`btn flex-1 border ${app === a.key ? "border-brand-500 bg-brand-50 text-brand-700" : "border-slate-300 bg-white text-slate-700 hover:bg-slate-50"}`}
                >
                  {a.label}
                </button>
              ))}
            </div>
          </div>}
          <div>
            <label className="label" htmlFor="env">
              Environment
            </label>
            <select id="env" className="input" value={envs.includes(environment) ? environment : envs[0]} onChange={(e) => setEnvironment(e.target.value)}>
              {envs.map((e) => (
                <option key={e} value={e}>
                  {e.toUpperCase()}
                </option>
              ))}
            </select>
            <p className="hint">Prod is blocked for test runs.</p>
          </div>
        </div>
        {!dryRun && (
          <div>
            <label className="label">AI</label>
            <AiPicker value={ai} onChange={setAi} />
            <p className="hint">Claude gives the best plans; a local model costs nothing per call but is slower and less thorough. You can switch on the job page any time, e.g. after a step fails.</p>
          </div>
        )}
      </section>

      <section className="card mt-4 space-y-4 p-5">
        <h2 className="flex items-center gap-2.5 text-base font-bold text-slate-900"><span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-600 text-sm text-white">2</span>Inputs</h2>
        <div>
          <label className="label">Start from</label>
          <div className="flex flex-wrap gap-2">
            {([["prd", "PRD + Figma", "Test Pilot writes the test cases from the PRD"],
               ["testcases", "My test cases + Figma", "Your cases are the plan; Figma (and an optional PRD) show what they miss"]] as const).map(([k, label, hint]) => (
              <button key={k} type="button" onClick={() => setSource(k)}
                className={`rounded-lg border px-3 py-2 text-left text-sm ${source === k ? "border-brand-400 bg-brand-50" : "border-slate-200 hover:bg-slate-50"}`}>
                <span className="block font-medium">{label}</span>
                <span className="text-xs text-slate-500">{hint}</span>
              </button>
            ))}
          </div>
        </div>
        {source === "testcases" && (
          <FilePick label="Test cases" required={!dryRun} accept=".xlsx,.xlsm,.csv"
            hint="XLSX or CSV. Columns are matched automatically. A Feature (or Module) column groups the cases into suite folders; cases without one are grouped by the AI. You review the plan before any flow is written."
            files={cases} onChange={setCases} />
        )}
        <FilePick
          label="PRD documents"
          required={source === "prd" && !dryRun && !prdLinks.trim()}
          accept=".pdf,.docx,.md,.txt"
          multiple
          hint={(source === "testcases" ? "With a PRD, Test Pilot also checks your cases against its requirements and suggests the missing ones. " : "")
            + "PDF, DOCX or Markdown. Add as many as the feature needs (PRD, addendum, rules sheet); they are read as one PRD. Text PDFs only, not scans."}
          files={prd}
          onChange={setPrd}
        />
        <div>
          <label className="label" htmlFor="notion">
            PRD Notion links <span className="font-normal text-slate-400">(optional, instead of or as well as files)</span>
          </label>
          <textarea
            id="notion"
            rows={2}
            className="input font-mono text-xs"
            placeholder="https://www.notion.so/sharpsell/Feature-PRD-0123456789abcdef0123456789abcdef   (one per line; sub-pages are read too)"
            value={prdLinks}
            onChange={(e) => setPrdLinks(e.target.value)}
          />
          {meta && !meta.checks.notion_token ? (
            <p className="hint text-amber-700">
              Needs NOTION_TOKEN in .env: Notion → Settings → Connections → Develop or manage integrations → New internal integration
              (read content only). Then share the PRD page with it (••• → Connections) and restart Test Pilot.
            </p>
          ) : (
            <p className="hint">Share each page with your Test Pilot integration first (••• → Connections).</p>
          )}
        </div>
        <div>
          <label className="label" htmlFor="figma">
            Figma links {!dryRun && <span className="font-normal text-slate-400">(a link or PNGs below is required)</span>}
          </label>
          <textarea
            id="figma"
            rows={2}
            className="input font-mono text-xs"
            placeholder="https://www.figma.com/design/FILE_KEY/Name?node-id=12-34   (one per line; a link without node-id uses the whole file)"
            value={figmaLinks}
            onChange={(e) => setFigmaLinks(e.target.value)}
          />
        </div>
        <FilePick label="Figma PNG exports" accept=".png,.jpg,.jpeg" multiple hint="Use instead of a link if there's no Figma token. File names become screen names." files={pngs} onChange={setPngs} />
        {source === "prd" && (
          <FilePick label="Existing test cases" accept=".xlsx,.xlsm,.csv" hint="XLSX or CSV. Columns are matched automatically." files={cases} onChange={setCases} />
        )}
        <FilePick label="Semantics ID list (optional)" accept=".csv,.json,.txt" hint="When the app code isn't on this Mac: CSV with semantics_id,screen,element (template on the Flows tab > Element IDs > Format). Flows use only these IDs." files={idList} onChange={setIdList} />
      </section>

      <section className="card mt-4 space-y-4 p-5">
        <div>
          <h2 className="flex items-center gap-2.5 text-base font-bold text-slate-900"><span className="flex h-7 w-7 items-center justify-center rounded-full bg-brand-600 text-sm text-white">3</span>{isAdmin ? adminApp.label : "Builds"}</h2>
          <p className="hint">
            {isAdmin
              ? "Tested in Chrome from its URL; no APK or iOS build needed. Use a test company: admin tests change its settings."
              : "At least one is required. Used from step 7 on; step 1 checks the app ID."}
          </p>
        </div>
        {!isAdmin && <div className="grid gap-4 sm:grid-cols-2">
          <FilePick label="Android APK" accept=".apk" files={apk} onChange={setApk} />
          <FilePick label="iOS simulator .app (zipped)" accept=".zip,.ipa" hint="Zip the .app folder. An IPA won't run on the Simulator." files={ios} onChange={setIos} />
        </div>}
        <div>
          <label className="label" htmlFor="web">
            Web URL {isAdmin && !dryRun && <span className="text-red-500">*</span>}
          </label>
          <input id="web" className="input" placeholder={isAdmin ? "https://<company host>/admin/" : "https://dev.sharpsell.ai/..."} value={webUrl} onChange={(e) => setWebUrl(e.target.value)} />
          {isAdmin && <p className="hint">Paste the normal link. Test Pilot adds #e2e=1, which lets Maestro read the page; the deployed panel must have that switch.</p>}
        </div>
        {!isAdmin && adminApp && (
          <div>
            <label className="label" htmlFor="admin-url">Admin web app URL (optional)</label>
            <input id="admin-url" className="input" placeholder="https://<company host>/admin/" value={adminUrl} onChange={(e) => setAdminUrl(e.target.value)} />
            <p className="hint">For cases that need admin settings first, such as a source being Locked. Test Pilot sets them in a hidden browser before the app starts, then puts them back. Use the test seller's company. You can add it later on the Run &amp; fix tab.</p>
          </div>
        )}
      </section>

      <div className="mt-5 flex flex-wrap items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" className="h-4 w-4 rounded border-slate-300" checked={dryRun} onChange={(e) => setDryRun(e.target.checked)} />
          Dry run: walk through all 8 steps with stubs (no AI, no uploads needed)
        </label>
        <div className="flex items-center gap-3">
          {missing.length > 0 && <span className="text-xs text-slate-500">Still needed: {missing.join(", ")}</span>}
          <button type="submit" className="btn-primary px-5" disabled={missing.length > 0 || create.isPending}>
            {create.isPending && <Spinner />}
            {create.isPending ? "Uploading…" : "Start"}
          </button>
        </div>
      </div>
      <div className="mt-3">
        <ErrorNote error={create.error} />
      </div>
    </form>
  );
}
