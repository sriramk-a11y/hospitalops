# HospitalOps

HospitalOps is a read-only analytics workflow for hospital operations, built with LangGraph. It plans an analysis, gets its figures from typed tools over SQL, drafts a report, and checks every number in the draft against the tool outputs before a person approves it. It uses synthetic data only.

**Status:** Milestone 2 of 6. The data, the policy documents and three MCP servers that expose them are ready. The AI workflow is not built yet.

## Getting started

Open the repo in a GitHub Codespace (2-core is enough), then run:

```bash
make up && make seed
```

This starts Postgres and Jaeger, generates 90 days of data, loads it and indexes the policies. It needs no API key. `make check` runs the linters and all tests.

Milestone 3 onwards needs a free Groq API key, saved as a Codespaces secret named `GROQ_API_KEY`. Never commit it.

## Documents

- [Data dictionary](docs/data-dictionary.md): tables, definitions and the patterns planted in the data
- [Milestone 1 notes](docs/milestones/m1-foundations.md): the ideas behind the code, with exercises
- [Milestone 2 notes](docs/milestones/m2-mcp-servers.md): the MCP servers, their limits and policy search
- [Decision records](docs/adr/)
- [Project plan](https://claude.ai/artifact/Nf79rExCrdYQ2JPinamhVo)
