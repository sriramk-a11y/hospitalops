# ADR-003: Write our own MCP adapter

Status: accepted, 2026-12-19

## Context

Our tools run as MCP servers on version 2 of the MCP Python SDK. The usual bridge to LangGraph, `langchain-mcp-adapters`, required `mcp<2` when we checked on 6 December 2026.

## Decision

Build on `mcp` 2.x and write a small adapter that turns MCP tools into typed Python functions with an allow-list.

## Consequences

- We use the current protocol instead of starting on a version in maintenance.
- We own the adapter and its tests. It stays small because it covers only what we use.
- If the official adapter supports version 2 later, we can compare the two and switch.
