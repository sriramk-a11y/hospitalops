# Milestone 4: verification, review and the web screen

Milestone 3 ended with a draft. This milestone puts a check and a person between the draft and the final report. The Verifier tests every draft, a reviewer approves it or sends it back, and only an approved report is saved. You do this in a web screen.

## Try it

In the Codespace, after `make up && make seed`:

```bash
make web
make api
```

Open port 8000 from the Ports tab. Sign in as the analyst and ask a question. Then sign out, sign in as the reviewer, and decide.

An analysis asked here uses your Groq key. To try the screen without Groq, run `uv run python -m tests.browser_api` and open port 8123 instead. It has scripted answers for the Orthopaedics question only.

## What was built

```
collect_evidence -> analyst_writer <--> verifier -> human_review -> approved or rejected
                          ^                              |
                          +------ sent back with notes --+
```

| Part | What it does |
| --- | --- |
| `graph/checks.py` | The code checks: ids, numbers, direction of change, causal words |
| `graph/judge.py` | Turns the judge model's verdicts into problems |
| `graph/review.py` | What a reviewer can decide, and the draft hash |
| `reviews/decisions.py` | Approve and reject, each in one transaction |
| `reviews/store.py` | The SQL for analyses, reports and the audit log |
| `api/app.py` | The endpoints |
| `api/auth.py` | The two demo users and the session cookie |
| `api/runner.py` | Runs queued analyses one at a time, and resumes them after a restart |
| `api/progress.py` | Live progress for the event stream |
| `mcp_servers/reporting.py` | Turns an approved report into Markdown or CSV |
| `web/` | The screen, in React and TypeScript |

The migration `005_reviews_and_audit.sql` adds three tables and two roles. `rw_app` is the API's role. `ro_reports` can read approved reports and nothing else.

## The ideas behind it

**Why check with code first, and then with a model?** Code is exact and free, so it handles what can be computed, such as whether a number is in the evidence. Only a model can judge whether a sentence is a fair reading of its source. It costs a request and can be wrong, so its verdict is advice: it can send a draft back or show a warning, but it never blocks or approves. The judge comes from a different model family than the Writer, so it is less likely to share its blind spots. See [ADR-005](../adr/ADR-005-two-stage-verifier.md).

**What does `interrupt()` do?** It stops the graph and saves the state to Postgres. The run ends, so nothing waits in memory. Hours later, `Command(resume=...)` with the same thread id delivers the decision, even in a new process.

**Why does the paused step run again from its first line?** LangGraph saves the state between steps, not inside them, so it has no way to return to the middle of a function. Anything before `interrupt()` would therefore happen twice. Our `human_review` step has no side effects before that call.

**What does the draft hash protect against?** A reviewer might read draft 1 while someone else sends it back and draft 2 arrives. Approving would then approve text the reviewer never saw. The screen sends the hash of the draft it showed, and a mismatch is refused.

**Why is the report saved before the graph is resumed?** These are two separate saves, and the process can die between them. If the report is saved first, the worst case is a workflow that closes a little late: the decision stays on the analysis row until it is delivered. The other way round, the workflow could say "approved" with no report saved.

**What does idempotent mean here?** Doing it twice has the same result as doing it once. The same approval sent again returns the first report, so a double click or a retry after a lost connection is harmless. A different second approval is refused.

**How are two reviewers kept apart?** Each decision starts with `SELECT ... FOR UPDATE`, which locks the analysis row. The second reviewer waits for the first to finish, then finds that the analysis is no longer waiting for review.

**How do we know approving uses no model?** The `reviews` package cannot reach one: a test imports it in a new process and checks that no model code was loaded. A second test approves a draft in an API whose model factory raises an error if it is called.

**Why is the audit log append-only?** A record that can be edited proves little. The API's role has no right to change or delete rows. A trigger also refuses changes by the database owner, who has every right. The owner could still remove the trigger, so this guards against mistakes and bugs, not against a hostile administrator.

**What are server-sent events?** One HTTP response that stays open while the server writes small messages to it. The browser's `EventSource` reads them and reconnects by itself. Progress only flows one way, so this is simpler than a WebSocket.

**What happens when the API restarts?** The queue is a table, so it survives. The runner puts any analysis marked "running" back in the queue, and the workflow carries on from its last checkpoint. Live progress is kept in memory and is lost, which costs nothing.

**Why is the session in an HttpOnly cookie?** Page scripts can't read it, so injected code can't steal it. `SameSite=Strict` stops other sites from using it. The token holds only the user's id, and the role comes from our own list.

## Tests for "done"

| Test | Where it is proved |
| --- | --- |
| A wrong number is caught | `test_checks.py` changes each number of a correct report in turn |
| Approving uses no model | `test_reviews_imports.py` and `test_api.py` |
| Rejecting with notes gives a revised draft | `test_review.py`, `test_api.py` and the browser test |
| A reviewer can approve after a restart | `test_api_restart.py` kills the API, starts it without a key, and approves |

The browser test in `web/e2e` walks through the whole story: ask, send back, read the new draft, try an edit with a wrong number, approve, download.

## Results

The [golden questions](../../evals/runs/golden-summary.md) pass 10 of 10. A clean question takes 7 to 17 seconds. One where the judge runs twice takes over a minute, because Groq allows the judge model only 1,000 output tokens a minute.

The judge is often fussy about words such as "large" or "moderate". It has also been wrong: in one run it said Cardiology had more no-shows than Dermatology, when the data says 9.2% against 16.4%. Read its warnings as a reason to look, not as a verdict.

The browser test found a crash that the unit tests had missed. In current Chrome, `scrollIntoView()` returns a promise, and React took that for a clean-up function.

## Limits

- The demo users have no passwords, and the demo sign-in works only when `APP_ENV` is `dev`. Real accounts are not part of this project yet.
- Run only one API process. Two would each resume the other's runs.
- The direction check covers only results of `compare_periods`.
- When a reviewer edits a draft, the code checks run again but the judge does not.

## Exercises

1. Approve a report, then try to change its audit row as the database owner: `docker compose exec postgres psql -U hospitalops -c "UPDATE app.audit_log SET actor = 'me'"`. What stops you?
2. Open the same draft as the reviewer in two browser tabs. Send it back in one, then approve it in the other. Which check answers?
3. Start an analysis and press Ctrl+C in the API's terminal while it runs. Start the API again and watch the analysis. Then find both parts of the run in Jaeger.
4. Edit a draft so that a true sentence cites the wrong evidence, for example by swapping the text of two findings. What do the code checks catch, and what do they miss?
5. In `reviews/decisions.py`, suppose `save_decision` ran after the `with` block of `approve`, on a connection of its own. What would the database hold if the process died in between? Would any of our tests notice?

## Still to do

- An MCP Inspector screenshot for Milestone 2 is still owed.
- Milestone 5: the benchmark, and Azure.
