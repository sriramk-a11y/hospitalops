import type { Evidence, Summary } from "./api";

export const STATUS: Record<Summary["status"], string> = {
  queued: "Waiting to start",
  running: "Running",
  stopped: "Stopped",
  refused: "Refused",
  planning_failed: "Could not plan",
  budget_spent: "Over budget",
  failed: "Failed",
  awaiting_review: "Ready for review",
  approved: "Approved",
  rejected: "Rejected",
};

export const isActive = (status: Summary["status"]) => status === "queued" || status === "running";

const KPI: Record<string, string> = {
  visits: "Visits",
  avg_wait_min: "Average wait",
  p90_wait_min: "90th percentile wait",
  arrivals_per_hour: "Arrivals an hour",
  staff_on_shift: "Clinicians on shift",
  no_show_rate: "No-show rate",
  cancellation_rate: "Cancellation rate",
};

const TOOL: Record<string, string> = {
  compute_kpi: "",
  compare_periods: "change",
  detect_anomalies: "unusual days",
  trend_test: "trend",
  get_waits_by_hour: "Waits by hour",
  search_policies: "Policy search",
};

type ToolResult = NonNullable<Evidence["ledger"]>[number];

/** A short name for a tool result, such as "Average wait change, ORTHO". */
export function resultLabel(result: ToolResult): string {
  const { kpi, department } = result.arguments;
  const tool = TOOL[result.tool] ?? result.tool;
  const name = kpi ? [KPI[kpi] ?? kpi, tool].filter(Boolean).join(" ") : tool;
  return department ? `${name}, ${department}` : name;
}

/** The name of any cited id, or the id itself when nothing here has it. */
export function evidenceLabel(id: string, evidence: Evidence): string {
  const result = evidence.ledger?.find((item) => item.call_id === id);
  if (result) return resultLabel(result);
  const passage = evidence.passages?.find((item) => item.chunk_id === id);
  return passage ? `${passage.source_id}, ${passage.section}` : id;
}

export const STEP: Record<string, string> = {
  input_guard: "Checking the question",
  planner: "Planning what to look up",
  validate_plan: "Checking the plan",
  run_tool: "Fetching hospital data",
  retrieve_knowledge: "Searching the policies",
  collect_evidence: "Collecting the evidence",
  analyst_writer: "Writing the draft",
  verifier: "Checking the draft",
};

export const ACTION: Record<string, string> = {
  asked: "asked the question",
  draft_ready: "finished a draft",
  sent_back: "sent the draft back",
  approved: "approved the report",
  rejected: "rejected the analysis",
  retried: "started the run again",
  stopped: "stopped the run",
  resumed_after_restart: "picked the run up after a restart",
};

export const when = (iso: string) =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
