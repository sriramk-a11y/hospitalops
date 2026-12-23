# ADR-004: Plan then execute, not a tool-calling loop

Status: accepted, 2026-12-23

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
- A normal question takes 2 model calls, whatever the number of tools.
- The workflow cannot follow up on a surprising result within a run. Milestone 4 adds a bounded loop that can go back for missing data when the Verifier asks for it.
- If a plan is invalid, the Planner gets the errors and its last plan back, at most twice more.
