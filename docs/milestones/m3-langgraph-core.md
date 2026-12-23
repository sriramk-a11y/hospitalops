# Milestone 3: LangGraph core

This milestone adds the AI. A question in plain English goes in, and a draft report comes out. Every number in the report comes from an MCP tool, and every policy point cites a passage.

The Verifier, the human review pause, the API and the web screen come in Milestone 4. Here the run ends with the draft.

## Try it

In the Codespace, after `make up && make seed`:

```bash
uv run hospitalops ask "Why did Orthopaedics waits go up in November compared with October?"
```

It prints the draft, then a line such as `thread 8f4f… | status done | 2 model calls, 3955 tokens, 4 tool calls | 7.3 s`. Open Jaeger on port 16686 (the Ports tab in the Codespace) and pick the `hospitalops` service to see the trace.

`make golden` runs the 10 golden questions. It uses about 20 Groq requests for each model, out of 100 a day.

## What was built

```
input_guard -> planner -> validate_plan --(problems, up to 2 retries)--> planner
                               |
                               +-- in parallel --> run_tool (one per call)
                               |                   retrieve_knowledge
                               v
                     collect_evidence -> analyst_writer -> finish
```

| File | What it does |
| --- | --- |
| `graph/schemas.py` | The AnalysisPlan the Planner returns and the Report the Writer returns |
| `graph/planning.py` | Checks a plan and turns it into MCP calls (plain code) |
| `graph/state.py` | The shared state that LangGraph saves after each step |
| `graph/nodes.py` | The eight steps |
| `graph/build.py` | Wires the steps and runs them with the Postgres checkpointer |
| `graph/tools.py` | Our MCP adapter, with an allow-list for each step |
| `graph/llm.py` | The model interface, pacing for Groq, and the scripted fake for tests |
| `graph/prompts.py` | Both prompts, versioned |
| `graph/checks.py` | The input guard and the checks on the finished draft |
| `telemetry.py` | Sends traces to Jaeger |
| `cli.py` | `hospitalops ask` and `hospitalops resume` |
| `evals/golden.py` | Runs and checks the golden questions |

The migration `004_graph_checkpoints.sql` adds the `graph` schema and the `rw_graph` role, which can write checkpoints and read nothing else.

## The ideas behind it

**What is a StateGraph?** A graph of steps that share one state object. Each step reads the state and returns only the fields it changes. Edges say which step runs next, and a conditional edge picks the next step with a small function, such as `after_validation`. Because the flow is written down as edges, you can see every path a run can take, and every loop has a limit.

**What does Send do?** `after_validation` returns one `Send("run_tool", call)` for each MCP call, plus one for the policy search. LangGraph runs them all in the same step, in parallel. Their results land in `tool_results` and `passages`, which use a reducer (`Annotated[list, add]`) so that parallel results are added together instead of overwriting each other.

**Why plan then execute?** The models never call tools. The Planner picks from fixed lists, code checks the plan and makes the calls, and the Writer only reads results. A model cannot invent a tool call, and an injected passage cannot trigger one. It also keeps a question to 2 model calls. See [ADR-004](../adr/ADR-004-plan-then-execute.md).

**What is a checkpointer, and what happens on resume?** After every step, LangGraph saves the state to Postgres under a thread id. With `durability="sync"`, a step only counts as done once its save has finished. When parallel steps run, each finished one is saved on its own. If the process dies, `hospitalops resume <thread_id>` loads the last checkpoint and runs only the steps that had not finished.

The test `test_a_killed_run_resumes_without_repeating_finished_calls` proves it. It starts a run with 7 tool calls in a separate process. The process kills itself with SIGKILL when the 4th call starts, so nothing gets to clean up. The test then resumes the run and checks that it finishes, and that no call that had finished before the kill was sent again.

**Why is the checkpoint allow-list there?** A checkpoint stores Python objects. When LangGraph reads one back, it rebuilds only the classes on `CHECKPOINT_TYPES`. Anything else is refused, so a tampered checkpoint cannot make the program load other code.

**How do budgets work?** Each run may use at most 6 model calls, 20,000 tokens, 25 tool calls and 180 seconds. A step checks the budget before a model call and stops the run with the status `budget_spent` and a reason, instead of looping. LangGraph's recursion limit of 40 steps is a second safety net.

**How does pacing work?** Groq's free plan allows 10 requests and 8,000 tokens a minute for each model. The `Pacer` remembers what was sent in the last 60 seconds and waits until a new request fits. On a 429 error, the OpenAI client waits for Groq's `retry-after` time.

**What does structured output with a strict schema mean?** The model's reply is forced to match the JSON schema of `AnalysisPlan` or `Report`. Groq's strict mode refuses any field that is a choice between types, such as "an enum or null". So an unused text field is an empty string, and an unused baseline is `none`. A unit test checks that the schemas contain no `anyOf`.

**How is untrusted policy text handled?** Passages reach only the Writer, inside `<untrusted_document>` tags. The prompt says they are data. If a passage contains a closing tag, it is escaped so it cannot end the block early. Golden question G10 asks about the planted claim in POL-033 that faulty equipment causes the Orthopaedics delays. The report must not repeat it as a cause.

**What do the final checks do?** `finish` runs `check_report`. Every cited id must exist, every finding must cite a tool result, and every number in a finding, hypothesis or policy point must match a number in the evidence it cites. Dates, years and ids are skipped. This is a simple first version of Milestone 4's Verifier.

## Results

All 93 tests pass, and ruff and mypy are clean. CI never calls Groq: the graph tests use a scripted fake model.

[The latest golden run](../../evals/runs/golden-summary.md) passed all 10 questions. Each answered question used 2 model calls and 2,500 to 5,400 tokens, and took 6 to 11 seconds.

It took six rounds of prompt changes to get there, and the number check drove most of them. Earlier runs passed 5, 6 and 8 of 10. Most failures were the Writer doing its own arithmetic, for example subtracting two visit counts or writing "about 190". The Planner also sometimes skipped the KPI the question was about, or used two value requests where it needed one compare. Each fix is in the prompts, and `PROMPT_VERSION` is now `m3-6`.

Model output varies between runs, so one passing run is not a guarantee. The benchmark in Milestone 5 runs each question 3 times.

**Cost.** The main plan guessed 10,000 to 20,000 tokens a run. The golden run averaged about 3,800 per answered question, so the 960 benchmark runs need roughly 3.6 million tokens. That is still too many for Groq's 200,000 a day, so the plan to use Foundry for the benchmark stands. The cost will be lower than estimated.

## What the traces show

Each run is one trace in Jaeger, holding:

- a `run` span with the thread id, status and tokens
- a `step …` span for each graph step
- an `mcp …` span for each tool call, with its call id, plus the MCP SDK's own `MCP send tools/call` spans
- an `llm planner` or `llm writer` span with the model and the tokens in and out

## Exercises

1. Run `hospitalops ask` with a question of your own, then find its trace in Jaeger. Which step took longest?
2. In `tests/unit/test_graph.py`, add a test where the planner asks for 13 data calls. What does the run do?
3. Start a run, press Ctrl+C while it is running, and then resume it with the thread id it printed. What changed in the trace?
4. Read `planner_system()` in `prompts.py`. Remove the line about always requesting the KPI the question is about, then run `uv run python -m evals.golden G01`. What does the plan look like?

## Still to do

- An MCP Inspector screenshot for Milestone 2 is still owed.
- In Milestone 4: the Verifier and the bounded revise loop, the human review pause, the API, the reporting server and the web screen.
