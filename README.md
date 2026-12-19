# HospitalOps

HospitalOps is a read-only analytics workflow for hospital operations, built with LangGraph. It plans an analysis, gets its figures from typed tools over SQL, drafts a report, and checks every number in the draft against the tool outputs before a person approves it. It uses synthetic data only.

**Status:** Milestone 1 of 6. The database, synthetic data and policy documents are ready. The AI workflow is not built yet.

## Getting started

Open the repo in a GitHub Codespace (2-core is enough), then run:

```bash
make up && make seed
```

This starts Postgres and Jaeger, generates 90 days of data and loads it. It needs no API key. `make check` runs the linters and all tests.

Milestone 3 onwards needs a free Groq API key, saved as a Codespaces secret named `GROQ_API_KEY`. Never commit it.

## Documents

- [Data dictionary](docs/data-dictionary.md): tables, definitions and the patterns planted in the data
- [Milestone 1 notes](docs/milestones/m1-foundations.md): the ideas behind the code, with exercises
- [Decision records](docs/adr/)
- [Project plan](https://claude.ai/artifact/Nf79rExCrdYQ2JPinamhVo)
