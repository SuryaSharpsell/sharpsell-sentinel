import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api/client";
import { ErrorNote, Spinner } from "./ui";

/** Edit one YAML file of the job's draft suite: the file later runs use (not a run's own copy). Save checks that
 *  the YAML parses, keeps the old text (artifacts/edits/) and lints a job flow; a flow that breaks a rule is saved
 *  but held back from step 7 until it's fixed. */
export function YamlEditor({ jobId, path, onDone }: { jobId: string; path: string; onDone?: () => void }) {
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["suite-file", jobId, path], queryFn: () => api.suiteFile(jobId, path) });
  const [text, setText] = useState<string | null>(null);
  useEffect(() => { if (data && text === null) setText(data.text); }, [data, text]);
  const save = useMutation({
    mutationFn: () => api.saveSuiteFile(jobId, path, text ?? ""),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["suite-file", jobId] });
      qc.invalidateQueries({ queryKey: ["generated", jobId] });
      qc.invalidateQueries({ queryKey: ["suite-tree", jobId] });
      qc.invalidateQueries({ queryKey: ["run-yaml"] });
      qc.invalidateQueries({ queryKey: ["plan", jobId] }); // a priority tag changed here moves the test case too
      qc.invalidateQueries({ queryKey: ["versions", jobId] });
    },
  });
  if (error) return <ErrorNote error={error} />;
  if (text === null) return <div className="flex justify-center py-6 text-slate-400"><Spinner className="h-5 w-5" /></div>;
  const dirty = data && text !== data.text;
  const errs = save.data?.issues.filter((i) => i.level === "error") ?? [];
  const warns = save.data?.issues.filter((i) => i.level !== "error") ?? [];
  return (
    <div className="space-y-2">
      <textarea
        className="h-[55vh] w-full resize-y rounded-lg border border-slate-300 bg-slate-50 p-3 font-mono text-[12px] leading-relaxed text-slate-800 focus:border-brand-400 focus:outline-none"
        value={text} spellCheck={false}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if ((e.metaKey || e.ctrlKey) && e.key === "s") { e.preventDefault(); if (dirty) save.mutate(); }
          if (e.key === "Tab") { // two spaces, as YAML wants
            e.preventDefault();
            const el = e.currentTarget, s = el.selectionStart, end = el.selectionEnd;
            setText(text.slice(0, s) + "  " + text.slice(end));
            requestAnimationFrame(() => { el.selectionStart = el.selectionEnd = s + 2; });
          }
        }}
      />
      <div className="flex flex-wrap items-center gap-2">
        <button className="btn-primary px-3 py-1.5 text-xs" disabled={!dirty || save.isPending} onClick={() => save.mutate()} title="⌘S">
          {save.isPending ? "Saving…" : "Save"}
        </button>
        <button className="btn-secondary px-3 py-1.5 text-xs" disabled={save.isPending} onClick={() => { setText(data?.text ?? ""); onDone?.(); }}>
          {dirty ? "Discard changes" : "Close editor"}
        </button>
        <span className="text-[11px] text-slate-500">
          Saves {path} in this job's suite: the next run uses it. The old version is kept in artifacts/edits/. Changing the P0–P3 tag changes the test case's priority.
        </span>
      </div>
      <ErrorNote error={save.error} />
      {save.data?.saved && !errs.length && <p className="text-xs text-emerald-700">Saved{warns.length ? ` · ${warns.length} lint warning(s)` : " · lint passes"}.</p>}
      {save.data?.priority_note && <p className="text-xs text-brand-700">{save.data.priority_note}</p>}
      {save.data && !save.data.saved && <p className="text-xs text-slate-500">No changes to save.</p>}
      {errs.length > 0 && (
        <div className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-800">
          <p className="font-medium">Saved, but it breaks {errs.length === 1 ? "a rule" : `${errs.length} rules`}, so step 7 won't run it until it's fixed:</p>
          <ul className="mt-1 list-disc pl-4">{errs.map((i, n) => <li key={n}>{i.line ? `line ${i.line}: ` : ""}{i.message}</li>)}</ul>
        </div>
      )}
      {warns.length > 0 && <ul className="list-disc pl-4 text-xs text-amber-700">{warns.map((i, n) => <li key={n}>{i.line ? `line ${i.line}: ` : ""}{i.message}</li>)}</ul>}
    </div>
  );
}
