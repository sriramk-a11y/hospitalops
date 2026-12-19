# ADR-001: LangGraph runs the workflow; Foundry is optional

Status: accepted, 2026-12-19

## Context

The workflow has several steps, can loop back when a check fails, and pauses for a human reviewer who may answer hours later. Both LangGraph and Microsoft Foundry Agent Service can run agents.

## Decision

LangGraph owns the workflow: state, routing, checkpoints and the pause for review. Foundry is used later for cloud models, evaluation and possibly hosting. No Azure resource is created before Milestone 5.

## Consequences

- The whole project runs for free in a Codespace, with models from the Groq free plan.
- Checkpoints live in our own Postgres, so a run can resume after a crash.
- We maintain the orchestration code ourselves.
- Every model sits behind one OpenAI-compatible interface, so moving to Foundry is a configuration change.
