import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { explain, stepOf } from "../lib/plainError";
import { inner, load } from "./RunYaml";

/** A flow's text as a run ran it, with the case flow a web wrapper runs appended (so its # Step notes count). */
async function flowText(runId: number | null, jobId: string, file: string): Promise<string> {
  const top = await load(runId, jobId, file);
  if (!top) return "";
  const main = file.includes("/web/") ? inner(file, top.text) : null;
  const sub = main ? await load(runId, jobId, main) : null;
  return sub ? `${top.text}\n${sub.text}` : top.text;
}

/** Why a case failed, in plain words: the test-case step it stopped at, what went wrong, the likely cause, and
 *  Maestro's own message behind a toggle. `compact` is one line for a list row. */
export function PlainError({ error, at, cause, runId, jobId, file, compact = false }: {
  error: string; at?: string; cause?: string; runId?: number | null; jobId?: string; file?: string; compact?: boolean;
}) {
  const [raw, setRaw] = useState(false);
  const p = explain(error);
  const { data: yaml } = useQuery({
    queryKey: ["flow-text", runId ?? null, jobId ?? "", file ?? ""],
    queryFn: () => flowText(runId ?? null, jobId ?? "", file!),
    enabled: !!file && !compact && !!jobId,
    staleTime: 60_000,
  });
  const step = compact ? null : stepOf(yaml, at ?? "", error);
  const original = [at && `At "${at}"`, error].filter(Boolean).join(": ");
  const lead = [cause, p.platform].filter(Boolean).join(" · ");

  if (compact) {
    return (
      <p className="line-clamp-2 text-xs text-red-700" title={original}>
        {lead && <span className="font-semibold">{lead}: </span>}
        {p.headline || "Failed (no message in the log)"}
      </p>
    );
  }
  return (
    <div className="space-y-1 text-xs">
      {step && <p className="font-semibold text-slate-800">Stopped at {step}</p>}
      <p className="text-sm text-red-700">
        {lead && <span className="font-semibold">{lead}: </span>}
        {p.headline || "Failed (no message in the log)"}
      </p>
      {p.hint && <p className="text-slate-600">{p.hint}</p>}
      {p.known && (
        <>
          <button className="text-slate-500 underline-offset-2 hover:text-brand-700 hover:underline" onClick={() => setRaw((r) => !r)}>
            {raw ? "▾ Hide Maestro's message" : "▸ Maestro's message"}
          </button>
          {raw && <pre className="whitespace-pre-wrap break-words rounded bg-white/70 p-2 font-mono text-[11px] text-slate-600">{original}</pre>}
        </>
      )}
    </div>
  );
}
