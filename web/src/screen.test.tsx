import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import type { Detail, User } from "./api";
import { AnalysisPage } from "./AnalysisPage";
import { addStep, type StepRow } from "./progress";

const REVIEWER: User = { id: "reviewer", name: "Demo reviewer", role: "reviewer" };
const ANALYST: User = { id: "analyst", name: "Demo analyst", role: "analyst" };
const DETAIL: Detail = {
  id: "a1",
  question: "Why did waits rise?",
  asked_by: "analyst",
  status: "awaiting_review",
  reason: null,
  created_at: "2026-12-24T09:00:00Z",
  updated_at: "2026-12-24T09:01:00Z",
  review_round: 1,
  max_review_rounds: 3,
  draft_hash: "h1",
  draft: {
    summary: "Waits rose <img src=x onerror=alert(1)>",
    findings: [
      { text: "The wait rose by 19.1 minutes.", evidence: ["T-1"] },
      { text: "Staffing fell.", evidence: ["T-1"] },
    ],
    hypotheses: [],
    policy_points: [{ text: "The target is 20 minutes.", evidence: ["POL-001#2"] }],
    limitations: ["Synthetic data."],
    recommendations: [],
  },
  problems: [],
  evidence: {
    ledger: [
      {
        call_id: "T-1",
        tool: "compare_periods",
        arguments: { kpi: "avg_wait_min", department: "ORTHO" },
        output: { change: 19.14 },
        error: null,
      },
    ],
    passages: [
      {
        chunk_id: "POL-001#2",
        source_id: "POL-001",
        title: "Waiting time",
        section: "Standard",
        content: "The target is 20 minutes.",
      },
    ],
  },
  usage: null,
  report: null,
};

let sent: { path: string; body: unknown }[];
let answers: Record<string, [number, unknown]>;

beforeEach(() => {
  sent = [];
  answers = { "GET /api/analyses/a1": [200, DETAIL], "GET /api/analyses/a1/audit": [200, []] };
  vi.stubGlobal("fetch", async (path: string, init: RequestInit) => {
    if (init.body) sent.push({ path, body: JSON.parse(init.body as string) });
    const [status, body] = answers[`${init.method} ${path}`] ?? [200, {}];
    return new Response(JSON.stringify(body), { status });
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function open(user: User, changes: Partial<Detail> = {}) {
  answers["GET /api/analyses/a1"] = [200, { ...DETAIL, ...changes }];
  render(<AnalysisPage id="a1" user={user} report={(problem) => String(problem)} />);
  await screen.findByRole("heading", { name: DETAIL.question });
  return userEvent.setup();
}
const button = (name: string) => screen.getByRole("button", { name });

test("a draft is shown as plain text", async () => {
  await open(REVIEWER);
  expect(screen.getByText(/<img src=x/)).toBeTruthy();
  expect(document.querySelector(".report img")).toBeNull();
});

test("choosing a source opens the evidence behind it", async () => {
  const user = await open(REVIEWER);
  await user.click(screen.getAllByRole("button", { name: "Average wait change, ORTHO" })[0]!);
  const details = screen.getByText("19.14").closest("details");
  expect(details?.open).toBe(true);
});

test("a problem is shown beside its sentence, and an error stops a plain approval", async () => {
  const problem = {
    kind: "number" as const,
    text: "has the number 45, not found in its evidence",
    section: "findings",
    index: 1,
    blocks_approval: true,
  };
  await open(REVIEWER, { problems: [problem] });
  const claim = screen.getByText("Staffing fell.").closest("li");
  expect(claim?.textContent).toContain("Error: This has the number 45");
  expect((button("Approve report") as HTMLButtonElement).disabled).toBe(true);
});

test("approving sends the hash of the draft that was read", async () => {
  const user = await open(REVIEWER);
  await user.click(button("Approve report"));
  expect(sent).toEqual([
    { path: "/api/analyses/a1/approve", body: { draft_hash: "h1", report: null } },
  ]);
});

test("an edited draft is sent without the points that were cleared", async () => {
  const user = await open(REVIEWER);
  await user.click(button("Edit"));
  await user.clear(screen.getByRole("textbox", { name: "Findings 2" }));
  const summary = screen.getByRole("textbox", { name: "Summary" });
  await user.clear(summary);
  await user.type(summary, "Shorter.");
  await user.click(button("Approve edited report"));
  const body = sent[0]!.body as { report: NonNullable<Detail["draft"]> };
  expect(body.report.summary).toBe("Shorter.");
  expect(body.report.findings).toEqual([DETAIL.draft!.findings[0]]);
});

test("sending back needs notes, and a refusal is explained", async () => {
  answers["POST /api/analyses/a1/reject"] = [409, { detail: "the draft has changed" }];
  const user = await open(REVIEWER);
  await user.click(button("Send back with notes"));
  expect((button("Send back") as HTMLButtonElement).disabled).toBe(true);
  await user.type(screen.getByRole("textbox"), "Say more.");
  await user.click(button("Send back"));
  expect(sent[0]!.body).toEqual({ draft_hash: "h1", notes: "Say more.", final: false });
  expect((await screen.findByRole("alert")).textContent).toContain("the draft has changed");
});

test("the last draft cannot be sent back", async () => {
  await open(REVIEWER, { review_round: 3 });
  expect(screen.queryByRole("button", { name: "Send back with notes" })).toBeNull();
});

test("an analyst sees the draft but cannot decide", async () => {
  await open(ANALYST);
  expect(screen.queryByRole("button", { name: "Approve report" })).toBeNull();
  expect(screen.getByText(/A reviewer has to approve/)).toBeTruthy();
});

test("a stopped run says why and can be tried again", async () => {
  await open(ANALYST, { status: "stopped", reason: "Daily limit reached.", draft: null });
  expect(screen.getByText("Daily limit reached.")).toBeTruthy();
  expect(button("Try again")).toBeTruthy();
});

test("data calls share a row and a second draft gets its own", () => {
  const events: [string, boolean][] = [
    ["run_tool", false],
    ["run_tool", false],
    ["run_tool", true],
    ["analyst_writer", false],
    ["analyst_writer", true],
    ["analyst_writer", false],
  ];
  const rows = events.reduce<StepRow[]>(
    (all, [step, finished]) => addStep(all, { step, finished }),
    [],
  );
  expect(rows).toEqual([
    { step: "run_tool", started: 2, done: 1 },
    { step: "analyst_writer", started: 1, done: 1 },
    { step: "analyst_writer", started: 1, done: 0 },
  ]);
});

test("sending back works after a source was opened", async () => {
  // Chrome's scrollIntoView returns a promise, which React must not take for a cleanup.
  Element.prototype.scrollIntoView = (() => Promise.resolve()) as () => void;
  vi.stubGlobal(
    "EventSource",
    class {
      addEventListener() {}
      close() {}
    },
  );
  const user = await open(REVIEWER);
  await user.click(screen.getAllByRole("button", { name: "Average wait change, ORTHO" })[0]!);
  await user.click(button("Send back with notes"));
  await user.type(screen.getByRole("textbox"), "Say more.");
  answers["GET /api/analyses/a1"] = [200, { ...DETAIL, status: "queued" }];
  await user.click(button("Send back"));
  expect(await screen.findByText(/Waiting for its turn/)).toBeTruthy();
});

test("a comparison shows the two periods side by side", async () => {
  const period = (start: string, value: number) => ({ start, end: "x", value, records: 1950 });
  const ledger = [
    {
      ...DETAIL.evidence.ledger![0]!,
      output: { a: period("2026-10-01", 13.892034188), b: period("2026-11-01", 33.23), change: 19.3 },
    },
  ];
  const user = await open(REVIEWER, { evidence: { ...DETAIL.evidence, ledger } });
  await user.click(screen.getAllByRole("button", { name: "Average wait change, ORTHO" })[0]!);
  const cells = [...screen.getByRole("row", { name: /^value/ }).children].map((c) => c.textContent);
  expect(cells).toEqual(["value", "13.892", "33.23"]);
});
