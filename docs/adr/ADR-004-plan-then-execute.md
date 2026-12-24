# ADR-004: Plan then execute, not a tool-calling loop

Status: accepted, 2026-12-23; updated 2026-12-24

## Context

A common agent design lets the model call tools in a loop: it asks for a tool, reads the result, asks for another, and decides when to stop. HospitalOps has three constraints that make that a poor fit:

- Numbers must never come from a model, and every tool call should be checkable before it runs.
- Policy text is untrusted. An injected passage must not be able to trigger a tool call.
- The Groq free plan allows 100 requests a day for each model, so every model call counts.

## Decision

The Planner returns one AnalysisPlan, using only fixed lists of analyses, KPIs, departments and periods. Plain code checks the plan, turns it into MCP calls and runs them in parallel. The Analyst-Writer then sees only the results and the wrapped policy passages, and it has no tools.

## Consequences

- A model can never invent a tool call or its arguments. The checks in `graph/planning.py` decide what runs.
- The Writer reads untrusted text but cannot act on it, and the Planner never sees it.
- A normal question takes 2 model calls, whatever the number of tools. The Verifier's judge (ADR-005) adds a third.
- The workflow cannot follow up on a surprising result within a run. An earlier version of this record planned a loop that went back for missing data when the Verifier asked. We dropped it: the judge reads policy text, so an injected passage could then have triggered a tool call. A gap is named in the report's limitations, and the reviewer can ask a new question.
- If a plan is invalid, the Planner gets the errors and its last plan back, at most twice more.
