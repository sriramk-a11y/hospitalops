# Data dictionary

The dataset is entirely synthetic. It covers 90 days, from 2 September to 30 November 2026, for eight departments and about 50,000 visits. `make data` writes it as CSV files and `make seed` loads those files into the Postgres schema `ops`.

All timestamps are hospital local time without a time zone. No table holds a patient name, contact detail or identifier.

## Tables

### departments

| Column | Meaning |
| --- | --- |
| department_id | Primary key |
| code | Short code, such as `ORTHO` |
| name | Full name |
| opens_at, closes_at | Opening hours. Emergency is 00:00 to 24:00 |
| open_sundays | True only for Emergency |

### clinicians

| Column | Meaning |
| --- | --- |
| clinician_id | Primary key |
| department_id | Home department |
| staff_code | Code such as `ORTHO-03`; there are no names |
| grade | `consultant`, `registrar` or `resident` |

### staff_shifts

One row per clinician per shift worked.

| Column | Meaning |
| --- | --- |
| shift_id | Primary key |
| clinician_id, department_id | Who worked, and where |
| starts_at, ends_at | Rostered times. Clinicians on the closing shift stay until the queue is empty, so consultations can end later |

### appointments

One row per booked outpatient appointment. Emergency has none.

| Column | Meaning |
| --- | --- |
| appointment_id | Primary key |
| department_id | Department booked |
| booked_on | Date the booking was made |
| scheduled_at | Appointment time |
| status | `completed`, `no_show` or `cancelled` |

### visits

One row per patient seen.

| Column | Meaning |
| --- | --- |
| visit_id | Primary key |
| department_id, clinician_id | Where, and by whom |
| appointment_id | The booking, or empty for a walk-in |
| arrival_mode | `appointment` or `walk_in` |
| triage_level | 1 (immediate) to 5 (non-urgent). Emergency only |
| arrived_at | Arrival at the hospital |
| consult_started_at | Start of the consultation |
| departed_at | End of the consultation |

### wait_events

The wait of each visit, split into stages. The stages of one visit follow each other without gaps.

| Column | Meaning |
| --- | --- |
| wait_event_id | Primary key |
| visit_id | The visit |
| stage | `registration`, `triage` (Emergency only) or `consultation` |
| started_at, ended_at | When the stage began and ended |

## Definitions

- **Waiting time** is `consult_started_at - arrived_at`.
- **No-show rate** is no-shows divided by all booked appointments, including cancelled ones.
- **Last 30 days** means 1 to 30 November 2026.

Policy `POL-020` gives the same definitions, so the workflow can cite them.

## Patterns planted in the data

The benchmark will check whether each system finds these. They are set in `data/generator/scenario.py` and checked in `tests/unit/test_generator.py`. The figures are for seed 42.

| Pattern | What happens | What the data shows |
| --- | --- | --- |
| Orthopaedics wait spike | One clinician fewer per session in the last 30 days, with the same demand | Average wait rises from 15 to 33 minutes |
| Cardiology decoy | Visits rise by about a fifth in the same 30 days, and one clinician is added | Average wait barely moves, from 15 to 17 minutes |
| Dermatology no-shows | Long booking lead times | 16% no-shows, against 8 to 9% elsewhere |
| Emergency evening peak | More arrivals from 17:00 to 22:00, with the same staffing | Average wait is 40 minutes in those hours and 15 outside them |

The data cannot answer questions about patient satisfaction, clinical outcomes or cost. The benchmark uses those as unanswerable questions.

## Limits of the simulation

- Demand for a department does not react to long waits, and no patient leaves before being seen.
- The Emergency queue starts empty at midnight each day.
- There are no public holidays.
- Every department gets small random variation, so not every difference has a planted reason.
