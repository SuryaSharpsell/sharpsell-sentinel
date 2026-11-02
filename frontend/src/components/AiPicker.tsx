import { useQuery } from "@tanstack/react-query";
import { api, type AiProvider, type ModelKind } from "../api/client";

const KIND_LABEL: Record<ModelKind, string> = { plan: "requirements and plan", write: "IDs and flows", fast: "small tasks" };

/** Claude, a local model, or the config's mix; with a warning when the local server or a model is missing. */
export function AiPicker({ value, onChange, disabled, compact = false }: {
  value: AiProvider | null;
  onChange: (v: AiProvider | null) => void;
  disabled?: boolean;
  compact?: boolean;
}) {
  const { data: st } = useQuery({ queryKey: ["ai-status"], queryFn: api.aiStatus, staleTime: 15_000 });
  const routing = value ? { plan: value, write: value, fast: value } : st?.routing;
  const usesLocal = routing && Object.values(routing).includes("local");
  const usesClaude = routing && Object.values(routing).includes("claude");
  const mixed = st && new Set(Object.values(st.routing)).size > 1;
  return (
    <div className={compact ? "text-xs" : "text-sm"}>
      <select
        className={compact ? "rounded-md border border-slate-300 bg-white px-2 py-1 text-xs" : "input"}
        aria-label="AI"
        value={value ?? ""}
        disabled={disabled}
        onChange={(e) => onChange((e.target.value || null) as AiProvider | null)}
      >
        <option value="">{`Config default${st ? ` (${mixed ? "mixed" : st.routing.plan === "local" ? "local" : "Claude"})` : ""}`}</option>
        <option value="claude">Claude (Anthropic API)</option>
        <option value="local">Local model on this Mac</option>
      </select>
      {!compact && routing && st && (
        <p className="hint mt-1">
          {(Object.keys(KIND_LABEL) as ModelKind[]).map((k, i) => (
            <span key={k}>
              {i > 0 && " · "}
              {KIND_LABEL[k]}: <span className="font-mono">{routing[k] === "local" ? st.local.configured[k] : st.claude_models[k]}</span>
            </span>
          ))}
        </p>
      )}
      {st && usesLocal && !st.local.reachable && (
        <p className="mt-1 text-xs text-amber-800">No local model server at {st.local.base_url}. Open the Ollama app (or run `ollama serve`).</p>
      )}
      {st && usesLocal && st.local.reachable && st.local.missing.length > 0 && (
        <p className="mt-1 text-xs text-amber-800">Not pulled yet: {st.local.missing.map((m) => `ollama pull ${m}`).join(" · ")}</p>
      )}
      {st && usesClaude && !st.claude_key && <p className="mt-1 text-xs text-amber-800">No ANTHROPIC_API_KEY set.</p>}
    </div>
  );
}
