# ADR-005: The Verifier checks with code first, then with a judge model

Status: accepted, 2026-12-24

## Context

Every draft must be checked before a person reviews it. Some checks are exact: does this number appear in the evidence, does this id exist? Others need reading: does the evidence support this sentence? A model can do the second kind, but it can be wrong, it costs a request from a small daily limit, and it reads untrusted policy text.

## Decision

The Verifier has two stages.

1. Code checks the cited ids, every number (including those in the summary), the direction of each change, and causal language.
2. A judge model reads each claim with the evidence it cites, and answers supported, partly or unsupported. It runs only when the code checks found nothing that blocks approval.

The judge comes from a different model family than the Writer. The Verifier may send a draft back twice. After that, the draft goes to the reviewer with its open problems.

## Consequences

- Only code can block an approval. The judge can send a draft back or show a warning, so a wrong verdict, or an injected instruction that sways it, cannot approve anything.
- A claim without a verdict is shown as "not judged". If the judge cannot be reached, the run goes on to the reviewer, who is told.
- No request is spent on judging a draft that code already knows is wrong.
- The direction check covers only results of compare_periods, and only clear wording. The rest is left to the judge and the reviewer.
- The judge model, Qwen 3.8 27B, is a preview model on Groq. If it is withdrawn, the `JUDGE_` settings switch it to another.
- Groq's free plan lets Qwen write only 1,000 tokens a minute. So the judge runs without reasoning, gives reasons only for problems, and is called at most once a minute.
