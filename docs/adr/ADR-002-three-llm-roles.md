# ADR-002: Three LLM roles instead of six agents

Status: accepted, 2026-12-19

## Context

The first design had six agents: supervisor, data analyst, knowledge researcher, analyst, verifier and reporter. Each handoff costs tokens and can lose context. Several of those jobs, such as fetching a KPI, do not need a model at all.

## Decision

Use three LLM roles: Planner, Analyst-Writer and Verifier. Ordinary code does routing, KPI queries, retrieval, number checks and rendering.

## Consequences

- A model never produces a number. Numbers come from tools, and the Verifier recomputes them.
- The plan is one typed object, so it can be validated and tested.
- If the benchmark shows that a role is weak, it can be split again with evidence.
