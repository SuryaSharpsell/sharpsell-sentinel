import { useEffect, useRef, useState } from "react";
import type { JobEvent } from "../api/client";

const LEVEL_DOT: Record<string, string> = {
  info: "bg-slate-300",
  warn: "bg-amber-400",
  error: "bg-red-500",
};

function line(e: JobEvent): string | null {
  if (e.type === "ping") return null;
  if (e.type === "step.status" && e.status === "running") return `▶ ${e.message.replace(/: running$/, "")} started`;
  if (e.type === "step.status") return e.message;
  if (e.type === "job.status") return e.message || null;
  return e.message;
}

export function ActivityLog({ events, connected }: { events: JobEvent[]; connected: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const [follow, setFollow] = useState(true);
  const [open, setOpen] = useState<number | null>(null);

  useEffect(() => {
    if (follow && box.current) box.current.scrollTop = box.current.scrollHeight;
  }, [events, follow]);

  const rows = events.filter((e) => line(e));
  return (
    <div className="card flex h-full min-h-[420px] flex-col">
      <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
        <h3 className="text-sm font-semibold">Activity</h3>
        <span className="flex items-center gap-1.5 text-xs text-slate-500">
          <span className={`h-2 w-2 rounded-full ${connected ? "bg-emerald-500" : "bg-slate-300"}`} />
          {connected ? "Live" : "Reconnecting…"}
        </span>
      </div>
      <div
        ref={box}
        className="flex-1 overflow-y-auto px-2 py-2 font-mono text-[12.5px] leading-relaxed"
        onScroll={(e) => {
          const el = e.currentTarget;
          setFollow(el.scrollHeight - el.scrollTop - el.clientHeight < 40);
        }}
      >
        {rows.length === 0 && <p className="px-2 py-6 text-center font-sans text-sm text-slate-400">No activity yet</p>}
        {rows.map((e) => (
          <div key={e.id}>
            <button
              className={`flex w-full items-start gap-2 rounded px-2 py-0.5 text-left hover:bg-slate-50 ${
                e.level === "error" ? "text-red-700" : e.level === "warn" ? "text-amber-800" : "text-slate-700"
              } ${e.type === "step.status" || e.type === "job.status" ? "font-semibold" : ""}`}
              onClick={() => setOpen(open === e.id ? null : e.id)}
            >
              <span className="shrink-0 tabular-nums text-slate-400">{new Date(e.at).toLocaleTimeString()}</span>
              <span className={`mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full ${LEVEL_DOT[e.level]}`} />
              <span className="min-w-0 whitespace-pre-wrap break-words">{line(e)}</span>
            </button>
            {open === e.id && (
              <pre className="mx-2 mb-1 overflow-x-auto rounded bg-slate-900 p-2 text-[11.5px] text-slate-100">
                {JSON.stringify({ type: e.type, step: e.step, status: e.status, data: e.data }, null, 2)}
              </pre>
            )}
          </div>
        ))}
      </div>
      {!follow && (
        <button
          className="border-t border-slate-100 py-1.5 text-xs text-indigo-600 hover:bg-slate-50"
          onClick={() => setFollow(true)}
        >
          Jump to latest
        </button>
      )}
    </div>
  );
}
