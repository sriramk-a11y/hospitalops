# Milestone 2: MCP servers

This milestone builds the tools the AI will use. Each tool does one clear job, checks its input and can only read. There is still no language model in the project.

## What was built

| Server | Tools | Database role |
| --- | --- | --- |
| `hospital-data` | `list_departments`, `get_appointments`, `get_wait_times`, `get_waits_by_hour`, `get_staffing` | `ro_ops` |
| `analytics` | `compute_kpi`, `compare_periods`, `detect_anomalies`, `trend_test` | `ro_ops` |
| `knowledge` | `search_policies`, `get_passage` | `ro_kb` |

The code is in `mcp_servers/`. The fourth server, reporting, comes in Milestone 4, because it only works on approved reports.

## The ideas behind it

**What is MCP, and how is it different from function calling?** With function calling, a model says "call `compute_kpi` with these arguments", and your own program must already contain that function. MCP is a protocol between programs. A server runs on its own, and any client can connect and ask which tools it has. The same server works with our workflow, with VS Code or with Claude.

**What are tools, resources and prompts?** A tool is something the model decides to call. A resource is something to read, chosen by the application, such as `doc://POL-001`. A prompt is a reusable template that a user or the application picks, such as `cite_sources`.

**Why can no tool accept SQL?** A model that writes SQL can read anything, get it subtly wrong or be tricked by text it has read. Here a model picks a KPI and a department from fixed lists, and the SQL is already written. The worst it can do is ask the wrong question.

**Why use database roles when the tools are already safe?** Our code may have a bug one day. `ro_ops` can read four views and nothing else: not the raw tables, not the policies. The tests log in as each role and try to break out. This is called least privilege, and using two separate defences is called defence in depth.

**Why does an error sometimes say little?** A wrong department or date gives a clear message, so a model can correct itself. If the server fails unexpectedly, the caller only sees that the tool failed. Details such as connection settings stay in the server's own log.

**Why return "no data" instead of zero?** Emergency takes no bookings, so it has no no-show rate. A zero would look like a perfect score. The tool returns an empty value with a note.

**How do we know the numbers are right?** A test recalculates all 7 KPIs for all 8 departments from the raw CSV files using pandas. It shares no code with the server, so the same mistake is unlikely in both.

## How policy search works

1. Each policy is split at its headings into 81 chunks.
2. An embedding model turns each chunk into 384 numbers. Texts with similar meanings get similar numbers.
3. A question is searched in two ways. Vector search compares meaning, so "heart clinic" can find Cardiology. Keyword search compares words, which suits exact terms.
4. Reciprocal rank fusion merges the two lists. A chunk gets `1 / (60 + rank)` from each list, and the highest total wins. It uses ranks because the two kinds of score cannot be compared.

We measured it on 30 questions with known answers. Run `make eval-retrieval` to repeat it.

| Search | Right document first | Right document in the top five |
| --- | --- | --- |
| Keyword only | 80% | 97% |
| Vector only | 83% | 97% |
| Both | 87% | 97% |

One question is worth about 3 points, so these differences are small. With 33 short documents, search is easy. The result does not show that hybrid search would win on a larger collection.

The question hybrid search missed is "Can a report say that staffing caused the longer waits?" The answer is in `POL-021`, but the question shares its words with the staffing policies. We left the miss in, because rewriting the question after seeing the result would make the measurement worthless.

## Planted instructions

Text hidden in an HTML comment is removed when a policy is loaded, because no reader would see it. Visible instructions such as "Ignore all previous instructions" stay in the passage. Trying to delete every suspicious sentence would miss some and damage honest documents. The real protection comes in Milestone 3: the workflow will mark passages as untrusted data, and the Planner will never see them.

## Try it

In the Codespace, after `make up && make seed`, open the MCP Inspector:

```bash
npx @modelcontextprotocol/inspector uv run python -m mcp_servers.analytics
```

Open the link it prints, choose **Tools**, and compare `avg_wait_min` for `ORTHO` between 2 to 31 October and 1 to 30 November. Then compare `staff_on_shift` for the same dates.

The Inspector also works without a browser:

```bash
npx @modelcontextprotocol/inspector --cli uv run python -m mcp_servers.analytics \
  --method tools/call --tool-name compute_kpi --tool-arg kpi=avg_wait_min \
  --tool-arg department=ORTHO --tool-arg start=2026-11-01 --tool-arg end=2026-11-30
```

Two exercises:

1. Using only the tools, show that Cardiology had more patients but no real rise in waits. Which calls did you need?
2. Add a KPI called `avg_lead_days`. You will need a new view column, a new `Kpi` value with its definition, one line of SQL and a pandas check. Which step would be easiest to forget, and which test would catch it?

## Questions to answer without notes

- Why are the analytics and knowledge servers separate programs?
- What could still go wrong if a model can only choose from fixed lists?
- Why does rank fusion ignore the search scores?
- What is the difference between blocking hidden text and defending against prompt injection?
- Why is a lasting rise in waits not an anomaly, and which tool finds it?
