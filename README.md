# HospitalOps

HospitalOps is a read-only analytics workflow for hospital operations, built with LangGraph. It plans an analysis, gets its figures from typed tools over SQL, drafts a report, and checks every number in the draft against the tool outputs before a person approves it. It uses synthetic data only.

**Status:** Milestone 5 has started. It checks hospital records against an SOP, with no AI: run `make compliance` after `make seed`. Milestone 4 is complete. You ask a question in a web screen, a Verifier checks the draft, and a reviewer edits, approves or rejects it. The workflow uses three MCP servers and the Groq free plan. A fourth server turns approved reports into files.

## Getting started

Open the repo in a GitHub Codespace (2-core is enough), then run:

```bash
make up && make seed
```

This starts Postgres and Jaeger, generates 90 days of data, loads it and indexes the policies. It needs no API key. `make check` runs the linters and all tests.

Asking a question needs a free Groq API key, saved as a Codespaces secret named `GROQ_API_KEY`. Never commit it. Then build the screen, start the API and open port 8000:

```bash
make web
make api
```

Or ask on the command line, which stops at the draft:

```bash
uv run hospitalops ask "Why did Orthopaedics waits go up in November compared with October?"
```

The tests never call Groq, so `make check` works without a key. `make web-check` tests the web screen, and `make e2e` runs the browser test.

## Documents

- [Data dictionary](docs/data-dictionary.md): tables, definitions and the patterns planted in the data
- [Milestone 1 notes](docs/milestones/m1-foundations.md): the ideas behind the code, with exercises
- [Milestone 2 notes](docs/milestones/m2-mcp-servers.md): the MCP servers, their limits and policy search
- [Milestone 3 notes](docs/milestones/m3-langgraph-core.md): the workflow, checkpoints, budgets and tracing
- [Milestone 4 notes](docs/milestones/m4-review-and-screen.md): the Verifier, review, the API and the screen
- [Milestone 5 notes, part 1](docs/milestones/m5-first-rule.md): one SOP rule, from the policy to a saved verdict
- [Golden questions: latest run](evals/runs/golden-summary.md)
- [Decision records](docs/adr/)
- [Project plan](https://claude.ai/artifact/Nf79rExCrdYQ2JPinamhVo)
