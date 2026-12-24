import type { components } from "./api-types";

type Schemas = components["schemas"];
export type User = Schemas["User"];
export type Summary = Schemas["AnalysisSummary"];
export type Detail = Schemas["AnalysisDetail"];
export type Report = Schemas["Report"];
export type Claim = Schemas["Claim"];
export type Evidence = Schemas["Evidence"];
export type Problem = Schemas["ProblemView"];
export type AuditEntry = Schemas["AuditEntry"];

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The API's own message, or a plain one when it gave none that a person can read. */
function messageFrom(status: number, body: unknown): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === "string") return detail;
  if (status === 422) return "Something in what you entered is missing or too long.";
  return `The server could not do that (error ${status}). Try again.`;
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? null : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "The server can't be reached. Check that the API is running.");
  }
  const text = await response.text();
  let answer: unknown = null;
  try {
    answer = text ? JSON.parse(text) : null;
  } catch {
    // Not JSON, for example an error page from a proxy: messageFrom handles null.
  }
  if (!response.ok) throw new ApiError(response.status, messageFrom(response.status, answer));
  return answer as T;
}

const one = (id: string) => `/analyses/${encodeURIComponent(id)}`;

export const api = {
  me: () => call<User>("GET", "/me"),
  signIn: (user: string) => call<User>("POST", "/auth/dev-login", { user }),
  signOut: () => call<null>("POST", "/auth/logout"),
  list: () => call<Summary[]>("GET", "/analyses"),
  get: (id: string) => call<Detail>("GET", one(id)),
  ask: (question: string) => call<Summary>("POST", "/analyses", { question }),
  approve: (id: string, draft_hash: string, report: Report | null) =>
    call<unknown>("POST", `${one(id)}/approve`, { draft_hash, report }),
  reject: (id: string, draft_hash: string, notes: string, final: boolean) =>
    call<Summary>("POST", `${one(id)}/reject`, { draft_hash, notes, final }),
  retry: (id: string) => call<Summary>("POST", `${one(id)}/retry`),
  audit: (id: string) => call<AuditEntry[]>("GET", `${one(id)}/audit`),
  eventsUrl: (id: string) => `/api${one(id)}/events`,
  reportUrl: (id: string, format: "markdown" | "csv") =>
    `/api${one(id)}/report?file_format=${format}`,
};

export const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong. Try again.";
