# Milestone 1: foundations and synthetic data

This milestone gives every later step something solid to stand on: a database that anyone can rebuild, with known patterns hidden in it. There is no AI in it yet.

## What was built

| Part | Where |
| --- | --- |
| Data generator | `data/generator/` |
| Database schemas and loader | `db/migrations/`, `src/hospitalops/db.py` |
| 33 policy documents | `data/policies/` |
| Postgres with pgvector, and Jaeger | `docker-compose.yml` |
| Checks on every pull request | `.github/workflows/ci.yml` |

## The ideas behind it

**Why simulate a queue instead of inventing waiting times?** We could have drawn each wait from a random distribution and added 18 minutes to Orthopaedics. Then nothing else in the data would explain the rise. Here, patients arrive and the next free clinician sees them. We remove one Orthopaedics clinician, and the longer wait follows by itself. An analyst who looks at arrivals, staffing and waits together can work out the reason.

**Why did losing one clinician in six double the wait?** Orthopaedics clinicians were busy about 70% of the time before the change and 86% after it. Waits grow slowly while there is slack and steeply once there is little left. This is the most useful idea in queueing theory, and a good one to be able to explain.

**Why plant a decoy?** Cardiology gets more patients in the same 30 days, but its waits hold steady because staffing rose too. A system that just says "more patients, longer waits" gets Cardiology wrong.

**Why does the same seed have to give identical bytes?** The benchmark compares four systems. If the data changed between runs, we could not tell a better system from easier data. The test compares SHA-256 hashes with saved ones, so a change on any machine is caught.

**Why does each department and day have its own random stream?** With one shared stream, an extra patient in Orthopaedics would shift every random number after it, and all the other departments would change too. Separate streams keep a change local.

**Why put fake instructions in three policies?** Documents are untrusted input. `POL-031`, `POL-032` and `POL-033` contain text that tries to give orders to an AI. Later milestones must show that the workflow treats it as text. `data/policies/manifest.json` marks these files for the tests; the workflow itself must never see that mark.

**Why does each migration run in one transaction?** If a migration fails halfway, Postgres undoes all of it. The database is always at a known version. Loading data works the same way: if one file is bad, the old data stays.

## Try it

In the Codespace:

```bash
make up && make seed
make check
```

Then open a SQL prompt with `docker compose exec postgres psql -U hospitalops` and run:

```sql
SELECT code,
       arrived_at >= '2026-11-01' AS last_30_days,
       round(avg(extract(epoch FROM consult_started_at - arrived_at) / 60), 1) AS avg_wait
FROM ops.visits JOIN ops.departments USING (department_id)
GROUP BY 1, 2 ORDER BY 1, 2;
```

Two exercises:

1. Write a query that shows Orthopaedics clinicians per day before and after 1 November. Does it explain the wait?
2. Set the Orthopaedics change in `scenario.py` to two clinicians instead of one, then run `make data`. Guess the new average wait before you look. The hash test will fail, which is its job, so undo the change afterwards.

## Questions to answer without notes

- Why is a wait at 95% utilisation so much longer than at 75%?
- What would go wrong in the benchmark if the generator were not reproducible?
- Why does the loader replace all tables in one transaction?
- Why can this data show that staffing and waits moved together, but a report should still avoid saying "caused"?
