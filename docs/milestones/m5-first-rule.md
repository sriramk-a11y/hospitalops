# Milestone 5, part 1: one rule, from the SOP to a saved verdict

This part takes one rule of the hospital's SOP, the 85% waiting-time target, and judges it for five departments over six months. It uses no AI. The hospital, its SOP and its records are fictional.

## Try it

In the Codespace, after `make up && make seed`:

```bash
make compliance
uv run python -m hospitalops.compliance show ORTH 2026-06
```

The first command checks every month and saves the results. The second shows one verdict with everything behind it. Before you run them, do exercise 1.

## What was built

```
rules file (JSON) --> Policy ----------+
                                       v
records (CSV) --> stored as text --> sort --> judge --> saved, never changed
```

| Part | What it does |
| --- | --- |
| `compliance/policy.py` | Reads the rules, refuses what the code can't do, and picks the version for a month |
| `compliance/records.py` | Puts every record in one group: counted, excluded, unusable or duplicate |
| `compliance/engine.py` | Judges the target, and works out what could change the result |
| `compliance/store.py` | Saves policies, records and results |
| `db/migrations/006_compliance.sql` | The tables, and the triggers that refuse changes |

One rule needs 35 of the SOP's 72. Before you can say "85% were on time", 32 rules decide what a usable record is and how long the patient waited. One more makes the counts add up, and one checks that the data is complete enough.

## The ideas behind it

**Why sort every record instead of dropping bad ones?** A dropped row leaves no trace, and a department could look better by not recording its worst waits. Here each row lands in exactly one group with the rule that put it there. If the groups don't add up to the rows received, there are no results at all.

**Where is a rule written, in the file or in the code?** The file decides the numbers, such as 85% or 60 minutes, and most of the conditions. The code decides the methods, such as how duplicates are joined. If a file asks for a method the code doesn't have, loading fails. The dangerous case is a rule that is quietly ignored, and this prevents it.

**Why is the order of the sorting rules important?** A cancelled visit has no consultation start. If "missing start" were checked first, every cancellation would count as bad data. The SOP's order puts cancellations first.

**What does "could change" mean?** Some records are unusable, so we don't know if those patients were seen on time. The verdict says how many of them it would take to change the result. It assumes that each one could have been on time, late, or not countable at all, and that the counted records are right.

**Is that the same as a confidence interval?** No. A confidence interval is about chance: another month could have gone differently. This is about missing information within one month. It gives a range of what could be true and never says how likely any of it is.

**Why show this beside the SOP's result and not change it?** The SOP has its own test, but only when less than 90% of the data is usable. Above that, it calls a department compliant even if a few unusable records could tip it. Our job is to report the SOP's answer, and to be open about what it rests on.

**How is the policy version chosen?** From the month being judged. Clause 14.3 says past months are judged by the version in force at the time. A version that starts in the middle of a month stops the check, because the SOP doesn't say what should happen then.

**What stops history from being rewritten?** Each check saves its inputs: a fingerprint of the rules, one of the patient file, and one of the code. A new SOP, a corrected record or a code fix gives a new check beside the old one. The database refuses to change or delete a saved row, even for its owner.

**What is the difference between a version and a revision?** A version is the hospital's: the SOP changed. A revision is ours: we wrote the same SOP down wrongly and corrected it. A revision needs a reason.

**Why fractions instead of decimals?** 84.99% rounds to 85.0%, and it is still a violation. The limit is compared with exact fractions, and rounding happens only on the way to the screen.

## Results

- The expected answers stayed closed until the engine had run once on all six months and that code was committed. The first run then matched all 4,575 records and all 30 department-months.
- That match proves less than it seems to. The answers were made from the same rules file, so a mistake in the file would be in both. The SOP's own worked examples (Appendix A) and your cases from exercise 1 are more independent.
- The number that could change a result was checked by trying every combination on small cases.
- Ten deliberate mistakes in the code were each caught by a test.

## Limits

- Nobody approves the rules yet, so these results are not official. Approval comes with the verdict page.
- Records with no recognisable department are shown beside each verdict but belong to none.
- Visits that were never recorded can't be seen by any check like this.
- The rules file has one version. The second version is made up and lives only in the tests.

## Exercises

1. **Before looking at any result:** pick 20 rows of the patient file. With only the SOP open, write down the group each belongs to and the waiting time. Then compare with `compliance.record_results`. Where you disagree, who is right?
2. A department has 40 counted records, 34 of them on time, and 2 unusable ones. What is the verdict, and how many records could change it? Check with `needed_to_change`.
3. Try to change a verdict as the database owner: `docker compose exec postgres psql -U hospitalops -c "UPDATE compliance.verdicts SET result = 'COMPLIANT'"`. What stops you?
4. Copy the rules file, change the waiting limit in `KPI-01` to 90, and run `check --rules` with your copy. Why is it refused? What two ways forward does the message give?
5. In `records.py`, move the duplicate check after the sorting rules. Which tests fail, and what would go wrong for the hospital?
