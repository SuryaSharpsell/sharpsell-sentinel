import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { api, type Job } from "../api/client";
import { ErrorNote, Spinner } from "./ui";

/** Confirms deleting a job: says what goes (rows, files, suite flows) and what stays (its local branch). */
export function DeleteJobDialog({ job, onClose }: { job: Job; onClose: () => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [typed, setTyped] = useState("");
  const { data: pre, error } = useQuery({ queryKey: ["delete-preview", job.id], queryFn: () => api.deletePreview(job.id) });
  const del = useMutation({
    mutationFn: () => api.deleteJob(job.id),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ["job", job.id] });
      qc.invalidateQueries({ queryKey: ["jobs"] });
      qc.invalidateQueries({ queryKey: ["suite"] });
      navigate("/");
    },
  });
  const ok = typed.trim() === job.name.trim();
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-6" onClick={onClose}>
      <div className="w-full max-w-md rounded-xl bg-white p-5 shadow-2xl" onClick={(e) => e.stopPropagation()}>
        <h2 className="text-lg font-semibold">Delete “{job.name}”?</h2>
        {!pre && !error && <div className="flex justify-center py-6 text-slate-400"><Spinner /></div>}
        <ErrorNote error={error ?? del.error} />
        {pre && (
          <>
            {pre.blocked ? (
              <p className="mt-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-800">{pre.blocked}</p>
            ) : (
              <>
                <p className="mt-3 text-sm text-slate-600">This can't be undone. It removes:</p>
                <ul className="mt-2 list-disc space-y-1 pl-5 text-sm text-slate-700">
                  <li>the job, its inputs, requirements, test plan versions and activity</li>
                  <li>{plural(pre.flows, "flow")} and {plural(pre.runs, "run")} with their evidence</li>
                  {pre.suite_flows > 0 && (
                    <li className="text-red-700">{plural(pre.suite_flows, "flow")} from the shared test suite (it is rebuilt without them)</li>
                  )}
                </ul>
                {pre.branch && (
                  <p className="mt-3 text-sm text-slate-600">
                    Kept: the local branch <span className="font-mono">{pre.branch}</span> in the app repo. Delete it there if you no longer need it.
                  </p>
                )}
                <label className="label mt-4">Type the job name to confirm</label>
                <input className="input" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={job.name}
                  onKeyDown={(e) => e.key === "Enter" && ok && !del.isPending && del.mutate()} />
              </>
            )}
          </>
        )}
        <div className="mt-5 flex justify-end gap-2">
          <button className="btn-secondary" onClick={onClose}>Close</button>
          {pre && !pre.blocked && (
            <button className="btn-danger" disabled={!ok || del.isPending} onClick={() => del.mutate()}>
              {del.isPending ? "Deleting…" : "Delete job"}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
