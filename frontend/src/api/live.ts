import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { api, type JobEvent } from "./client";

/**
 * Loads the job's activity log, then keeps it live over the WebSocket.
 * Reconnects with backoff and asks the server to replay anything newer than the last event seen.
 * Also refreshes the job, requirements, gaps and test plan queries when the matching events arrive.
 */
export function useJobLive(jobId: string) {
  const qc = useQueryClient();
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [connected, setConnected] = useState(false);
  const lastId = useRef(0);

  useEffect(() => {
    let ws: WebSocket | null = null;
    let stopped = false;
    let retry = 0;
    let timer: number | undefined;
    lastId.current = 0;
    setEvents([]);

    const add = (incoming: JobEvent[]) => {
      const fresh = incoming.filter((e) => e.id > lastId.current);
      if (!fresh.length) return;
      lastId.current = fresh[fresh.length - 1].id;
      setEvents((prev) => [...prev, ...fresh].slice(-3000));
      const types = new Set(fresh.map((e) => e.type));
      if (types.has("step.status") || types.has("job.status") || types.has("requirements.updated") || types.has("gaps.updated")) {
        qc.invalidateQueries({ queryKey: ["job", jobId] });
        qc.invalidateQueries({ queryKey: ["jobs"] });
      }
      if (types.has("requirements.updated")) qc.invalidateQueries({ queryKey: ["requirements", jobId] });
      if (types.has("gaps.updated")) qc.invalidateQueries({ queryKey: ["gaps", jobId] });
      if (types.has("step.status")) qc.invalidateQueries({ queryKey: ["screens", jobId] });
      if (types.has("run.status") || types.has("run.flow") || types.has("run.finished")) {
        qc.invalidateQueries({ queryKey: ["runs", jobId] });
        qc.invalidateQueries({ queryKey: ["run"] });
        if (types.has("run.finished")) qc.invalidateQueries({ queryKey: ["flows", jobId] });
      }
      if (types.has("flow.state") || (types.has("step.status") && fresh.some((e) => e.step && ["s5_ids", "s6_write_flows", "s7_verify"].includes(e.step)))) {
        qc.invalidateQueries({ queryKey: ["generated", jobId] });
        qc.invalidateQueries({ queryKey: ["genflow"] });
        qc.invalidateQueries({ queryKey: ["ids", jobId] });
      }
      if ([...types].some((t) => t.startsWith("testcases."))) {
        qc.invalidateQueries({ queryKey: ["plan", jobId] });
        qc.invalidateQueries({ queryKey: ["versions", jobId] });
        qc.invalidateQueries({ queryKey: ["diff", jobId] });
        qc.invalidateQueries({ queryKey: ["job", jobId] });
      }
    };

    const connect = () => {
      if (stopped) return;
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws/jobs/${jobId}?after=${lastId.current}`);
      ws.onopen = () => {
        retry = 0;
        setConnected(true);
      };
      ws.onmessage = (m) => {
        const ev = JSON.parse(m.data);
        if (ev.type === "ping") return;
        add([ev as JobEvent]);
      };
      ws.onclose = () => {
        setConnected(false);
        if (stopped) return;
        retry = Math.min(retry + 1, 6);
        timer = window.setTimeout(connect, 300 * 2 ** retry);
      };
    };

    api
      .events(jobId)
      .then(add)
      .catch(() => undefined)
      .finally(connect);

    return () => {
      stopped = true;
      window.clearTimeout(timer);
      ws?.close();
    };
  }, [jobId, qc]);

  return { events, connected };
}
