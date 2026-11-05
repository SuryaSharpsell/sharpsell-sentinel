import type { CaseFields, TestCase } from "../api/client";

export const TYPES = ["auto_e2e", "auto_lower", "auto_stubbed", "manual_assisted", "manual_exploratory"] as const;
export const PRIORITIES = ["P0", "P1", "P2", "P3"] as const;
export const PLATFORMS = ["android", "ios", "web"] as const;

export const TYPE_LABEL: Record<string, string> = {
  auto_e2e: "Auto · E2E",
  auto_lower: "Auto · lower level",
  auto_stubbed: "Auto · stubbed",
  manual_assisted: "Manual · assisted",
  manual_exploratory: "Manual · exploratory",
};

export const TYPE_HELP: Record<string, string> = {
  auto_e2e: "Maestro flow on Android, iOS and web",
  auto_lower: "Unit or API test covers the combinations; one E2E covers the main case",
  auto_stubbed: "Automated up to an outside system or hardware, which is stubbed",
  manual_assisted: "A person checks it; the AI helps (e.g. compares screenshots with Figma)",
  manual_exploratory: "Time-boxed exploratory session; findings become new cases",
};

export const PLATFORM_LABEL: Record<string, string> = { android: "Android", ios: "iOS", web: "Web" };

export const FIELD_LABEL: Record<string, string> = {
  tc_id: "ID",
  title: "Title",
  group: "Feature",
  requirement_ids: "Requirement",
  priority: "Priority",
  type: "Type",
  reason: "Reason",
  platforms: "Platforms",
  preconditions: "Preconditions",
  steps: "Steps",
  expected: "Expected result",
  test_data: "Test data",
  fixtures: "Fixtures",
  automation_path: "Path to automation",
  notes: "Notes",
};

export const isManual = (t: string) => t.startsWith("manual_");

export function TypeBadge({ type }: { type: string }) {
  if (!type) return <span className="text-xs text-slate-400">Not set</span>;
  const manual = isManual(type);
  return (
    <span
      title={TYPE_HELP[type]}
      className={`inline-flex whitespace-nowrap rounded-md px-1.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
        manual ? "bg-amber-50 text-amber-800 ring-amber-200" : "bg-indigo-50 text-indigo-700 ring-indigo-200"
      }`}
    >
      {TYPE_LABEL[type] ?? type}
    </span>
  );
}

const PRIO_STYLE: Record<string, string> = {
  P0: "bg-red-600 text-white",
  P1: "bg-orange-100 text-orange-800",
  P2: "bg-slate-100 text-slate-700",
  P3: "bg-slate-50 text-slate-500 ring-1 ring-inset ring-slate-200",
};

export function PriorityBadge({ priority }: { priority: string }) {
  if (!priority) return <span className="text-xs text-slate-400">–</span>;
  return <span className={`rounded px-1.5 py-0.5 text-xs font-semibold tabular-nums ${PRIO_STYLE[priority] ?? ""}`}>{priority}</span>;
}

/** One field as text, for diffs and read-only views. */
export function fieldText(c: TestCase | null, f: string): string {
  if (!c) return "";
  const v = (c as unknown as Record<string, unknown>)[f];
  if (f === "steps") return (v as string[]).map((s, i) => `${i + 1}. ${s}`).join("\n");
  if (f === "platforms") return (v as string[]).map((p) => PLATFORM_LABEL[p] ?? p).join(", ");
  if (f === "type") return TYPE_LABEL[v as string] ?? String(v ?? "");
  if (Array.isArray(v)) return v.join(", ");
  return String(v ?? "");
}

export const EMPTY_CASE: CaseFields = {
  tc_id: "",
  title: "",
  group: "",
  requirement_ids: [],
  priority: "P2",
  type: "auto_e2e",
  reason: "",
  platforms: ["android", "ios", "web"],
  preconditions: "",
  steps: [],
  expected: "",
  test_data: "",
  fixtures: "",
  automation_path: "",
  notes: "",
};
