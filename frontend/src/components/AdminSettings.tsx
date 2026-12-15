import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { ErrorNote, Spinner } from "./ui";

/** App jobs: the admin panel where the cases' "Admin:" settings are set before a run, and their normal values. */
export function AdminSettings({ jobId }: { jobId: string }) {
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["admin-setup", jobId], queryFn: () => api.adminSetup(jobId), refetchInterval: 15000, retry: false });
  const [url, setUrl] = useState("");
  const [normal, setNormal] = useState<Record<string, Record<string, string>>>({});
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!data) return;
    setUrl(data.url);
    setNormal(Object.fromEntries(data.settings.map((s) => [s.setting, Object.fromEntries(s.params.map((p) => [p.name, p.normal]))])));
  }, [data]);
  const save = useMutation({
    mutationFn: (body: { url?: string; normal?: Record<string, Record<string, string>> }) => api.saveAdminSetup(jobId, body),
    onSuccess: (d) => qc.setQueryData(["admin-setup", jobId], d),
  });
  if (error || !data) return null; // no admin panel in config.toml, or still loading

  const used = data.settings.filter((s) => s.params.some((p) => p.used_by.length));
  const unset = data.settings.flatMap((s) => s.params.filter((p) => p.used_by.length && !p.normal).map((p) => `${s.setting} ${p.name}`));
  const warn = data.problems.length > 0 || unset.length > 0 || !!data.changed || (used.length > 0 && !data.url);
  const summary = !used.length
    ? "no case needs an admin setting."
    : !data.url ? `${used.length} setting(s) needed by cases, but no admin URL yet: those cases can't run.`
    : unset.length ? `${unset.length} setting(s) have no normal value, so their cases can't run.`
    : `${used.length} setting(s) are set before the runs that need them, and put back after.`;
  const dirty = url.trim() !== data.url || data.settings.some((s) => s.params.some((p) => (normal[s.setting]?.[p.name] ?? "") !== p.normal));

  return (
    <section className={`rounded-2xl border px-4 py-3 text-sm ${warn ? "border-sun-300 bg-sun-50 text-amber-950" : "border-slate-200 bg-white"}`} aria-label="Admin settings">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <span>
          <b>Admin settings:</b> {summary}
          {data.busy && <span className="ml-2 text-slate-500"><Spinner className="mr-1 inline h-3 w-3" />in use by a run</span>}
        </span>
        <button type="button" className="font-semibold text-brand-700 hover:underline" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Close" : used.length || data.url ? "Edit →" : "Set up →"}
        </button>
      </div>
      {data.changed && !data.busy && (
        <p className="mt-2">
          Still changed from an earlier run (the put back failed, or Test Pilot was stopped). Normal is <b>{data.changed}</b>.
          Use <b>Put back</b> on the home page, or set it in the admin panel by hand.
        </p>
      )}
      {data.problems.length > 0 && (
        <ul className="mt-2 list-disc space-y-0.5 pl-5">
          {data.problems.slice(0, 6).map((p, i) => <li key={i}><b>{p.tc_id}:</b> {p.text}</li>)}
        </ul>
      )}
      {open && (
        <div className="mt-3 space-y-4 border-t border-slate-200 pt-3 text-slate-800">
          <div>
            <label className="label" htmlFor="admin-url">Admin web app URL</label>
            <input id="admin-url" className="input" placeholder="https://<company host>/admin/" value={url} onChange={(e) => setUrl(e.target.value)} />
            <p className="hint">The admin panel of the same test company as the app's test seller. It needs the #e2e=1 switch, and ADMIN_LOGIN_EMAIL and ADMIN_LOGIN_OTP in .env.
              {data.missing_login.length > 0 && <span className="font-semibold text-amber-800"> Not set yet: {data.missing_login.join(", ")}.</span>}</p>
          </div>
          {data.settings.length > 0 ? (
            <div>
              <p className="label">Normal values</p>
              <p className="hint mb-2">What the company has when no test needs anything else. Settings go back to these after the runs. A setting without one is never changed.</p>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[480px] text-left text-sm">
                  <thead className="text-xs uppercase tracking-wide text-slate-400">
                    <tr><th className="py-1 pr-3 font-medium">Setting</th><th className="py-1 pr-3 font-medium">Normal</th><th className="py-1 font-medium">Cases that change it</th></tr>
                  </thead>
                  <tbody>
                    {data.settings.flatMap((s) => s.params.map((p, i) => (
                      <tr key={s.setting + p.name} className="border-t border-slate-100 align-top">
                        <td className="py-1.5 pr-3"><span className="font-mono text-xs">{s.setting} · {p.name}</span>
                          {s.warning && i === 0 && <p className="text-xs text-amber-800">{s.warning}</p>}</td>
                        <td className="py-1.5 pr-3">
                          <select className="input py-1" aria-label={`Normal ${p.name} for ${s.setting}`} value={normal[s.setting]?.[p.name] ?? ""}
                            onChange={(e) => setNormal({ ...normal, [s.setting]: { ...normal[s.setting], [p.name]: e.target.value } })}>
                            <option value="">Not set</option>
                            {p.allowed.map((v) => <option key={v} value={v}>{v}</option>)}
                          </select>
                        </td>
                        <td className="py-1.5 text-xs text-slate-600">{p.used_by.join(", ") || "–"}</td>
                      </tr>
                    )))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <p className="text-slate-600">No case asks for an admin setting yet. A case asks in its preconditions, one line per setting, as below.</p>
          )}
          <details>
            <summary className="cursor-pointer text-xs font-semibold text-slate-500">How a case asks for a setting ({data.actions.length} actions)</summary>
            <ul className="mt-2 space-y-1.5">
              {data.actions.map((a) => <li key={a.name}><code className="break-all text-xs">{a.example}</code><p className="text-xs text-slate-500">{a.does}</p></li>)}
            </ul>
          </details>
          <div className="flex flex-wrap items-center gap-3">
            <button type="button" className="btn-primary py-1.5 text-xs" disabled={!dirty || save.isPending}
              onClick={() => save.mutate({ ...(url.trim() !== data.url ? { url } : {}), ...(url.trim() && data.settings.length ? { normal } : {}) })}>
              {save.isPending && <Spinner />} Save
            </button>
            <ErrorNote error={save.error} />
          </div>
        </div>
      )}
    </section>
  );
}

/** Home page: admin panels whose settings Test Pilot changed and could not put back. */
export function AdminLeftChanged() {
  const qc = useQueryClient();
  const { data = [] } = useQuery({ queryKey: ["admin-changed"], queryFn: api.adminChanged, refetchInterval: 30000 });
  const back = useMutation({ mutationFn: (url: string) => api.adminPutBack(url), onSuccess: () => qc.invalidateQueries({ queryKey: ["admin-changed"] }) });
  if (!data.length) return null;
  return (
    <div role="alert" className="space-y-2 rounded-2xl border border-sun-300 bg-sun-50 px-4 py-3 text-sm text-amber-950">
      {data.map((x) => (
        <div key={x.url} className="flex flex-wrap items-center justify-between gap-3">
          <span><b>Admin settings left changed</b> at <span className="break-all">{x.url}</span>. Normal: {x.text}.</span>
          <button className="btn-secondary py-1.5 text-xs" disabled={back.isPending} onClick={() => back.mutate(x.url)}>
            {back.isPending && <Spinner />} Put back
          </button>
        </div>
      ))}
      <ErrorNote error={back.error} />
    </div>
  );
}
