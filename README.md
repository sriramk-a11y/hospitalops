# HospitalOps

HospitalOps is a read-only analytics workflow for hospital operations, built with LangGraph. It plans an analysis, gets its figures from typed tools over SQL, drafts a report, and checks every number in the draft against the tool outputs before a person approves it. It uses synthetic data only.

**Status:** Milestone 0, development environment setup. The workflow itself is not built yet.

Plan: [Research, Architecture and Plan](https://claude.ai/artifact/Nf79rExCrdYQ2JPinamhVo)

## Getting started

Open the repo in a GitHub Codespace (2-core is enough). It installs Python 3.13, uv, Docker and Node 24. Add a free Groq API key as a Codespaces secret named `GROQ_API_KEY`; never commit it.
