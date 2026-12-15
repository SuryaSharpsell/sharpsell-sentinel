import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { YamlEditor } from "./YamlEditor";
import { api } from "../api/client";
import { Spinner } from "./ui";

/** A flow's YAML: as this run ran it (its own copy of the suite, test data filled in), else the job's current file. */
export async function load(runId: number | null, jobId: string, file: string): Promise<{ text: string; asRun: boolean } | null> {
  if (runId) {
    const r = await fetch(`/api/runs/${runId}/files/suite/${file}`);
    if (r.ok) return { text: await r.text(), asRun: true };
  }
  if (jobId && jobId !== "suite") {
    try {
      return { text: (await api.suiteFile(jobId, file)).text, asRun: false };
    } catch {
      return null;
    }
  }
  return null;
}

export const inner = (wrapper: string, text: string): string | null => {
  const m = text.match(/runFlow:\s*(\S+\.ya?ml)/);
  if (!m) return null;
  const parts = wrapper.split("/").slice(0, -1);
  for (const p of m[1].split("/")) {
    if (p === "..") parts.pop();
    else if (p !== ".") parts.push(p);
  }
  return parts.join("/");
};

function FileBlock({ runId, jobId, file, title }: { runId: number | null; jobId: string; file: string; title?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["run-yaml", runId, jobId, file], queryFn: () => load(runId, jobId, file) });
  const [editing, setEditing] = useState(false);
  const canEdit = !!jobId && jobId !== "suite";
  if (isLoading) return <div className="flex justify-center py-6 text-slate-400"><Spinner className="h-5 w-5" /></div>;
  if (!data) return <p className="text-sm text-slate-500">{file} isn't available any more.</p>;
  const main = file.includes("/web/") ? inner(file, data.text) : null;
  return (
    <div className="space-y-2">
      <p className="flex flex-wrap items-center gap-2 text-xs">
        {title && <span className="font-semibold text-slate-700">{title}</span>}
        <span className="font-mono text-slate-600">{file}</span>
        <span className={`rounded px-1.5 py-0.5 ${data.asRun ? "bg-emerald-50 text-emerald-700" : "bg-amber-50 text-amber-800"}`}>
          {data.asRun ? "as this run ran it (test data filled in)" : "the job's current file (this run kept no copy)"}
        </span>
        <button className="text-brand-600 hover:underline" onClick={() => navigator.clipboard?.writeText(data.text)}>Copy</button>
        {canEdit && !editing && (
          <button className="btn-secondary px-2 py-0.5 text-xs" onClick={() => setEditing(true)} title="Edit the job's file: the next run uses it">✎ Edit</button>
        )}
        {!canEdit && <span className="text-slate-400">(edit it from its job's Runs or Flows tab)</span>}
      </p>
      {editing ? (
        <YamlEditor jobId={jobId} path={file} onDone={() => setEditing(false)} />
      ) : (
        <pre className="max-h-[50vh] overflow-auto rounded-lg bg-slate-50 p-3 font-mono text-[12px] leading-relaxed text-slate-800">{data.text}</pre>
      )}
      {editing && data.asRun && <p className="text-[11px] text-slate-500">You're editing the job's file. The one above ran with test data written into its env:; don't copy that block back.</p>}
      {main && <FileBlock runId={runId} jobId={jobId} file={main} title="It runs:" />}
    </div>
  );
}

/** The YAML behind one case of a run, over the page. */
export function RunYaml({ runId, jobId, file, label, onClose, onOpenFlow }: {
  runId: number | null; jobId: string; file: string; label: string; onClose: () => void; onOpenFlow?: (path: string) => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const flowPath = file.includes("/web/") ? null : file;
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-slate-900/30" onClick={onClose}>
      <div className="flex h-full w-full max-w-3xl flex-col bg-white shadow-xl" onClick={(e) => e.stopPropagation()}>
        <header className="flex items-center justify-between gap-3 border-b border-slate-100 px-5 py-3">
          <p className="min-w-0 truncate text-sm font-semibold">{label}</p>
          <div className="flex shrink-0 items-center gap-3">
            {onOpenFlow && (
              <button className="text-xs text-brand-600 hover:underline" onClick={() => onOpenFlow(flowPath ?? file.replace(/\/web\//, "/"))}>
                Open on the Flows tab →
              </button>
            )}
            <button className="text-slate-400 hover:text-slate-700" onClick={onClose} aria-label="Close">✕</button>
          </div>
        </header>
        <div className="flex-1 overflow-y-auto px-5 py-4">
          <FileBlock runId={runId} jobId={jobId} file={file} />
        </div>
      </div>
    </div>
  );
}
