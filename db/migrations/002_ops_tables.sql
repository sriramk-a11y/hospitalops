-- All timestamps are hospital local time without a zone. See docs/data-dictionary.md.
CREATE TABLE ops.departments (
    department_id  integer PRIMARY KEY,
    code           text NOT NULL UNIQUE,
    name           text NOT NULL,
    opens_at       time NOT NULL,
    closes_at      time NOT NULL,
    open_sundays   boolean NOT NULL
);

CREATE TABLE ops.clinicians (
    clinician_id   integer PRIMARY KEY,
    department_id  integer NOT NULL REFERENCES ops.departments,
    staff_code     text NOT NULL UNIQUE,
    grade          text NOT NULL CHECK (grade IN ('consultant', 'registrar', 'resident'))
);

CREATE TABLE ops.staff_shifts (
    shift_id       integer PRIMARY KEY,
    clinician_id   integer NOT NULL REFERENCES ops.clinicians,
    department_id  integer NOT NULL REFERENCES ops.departments,
    starts_at      timestamp NOT NULL,
    ends_at        timestamp NOT NULL,
    CHECK (ends_at > starts_at)
);

CREATE TABLE ops.appointments (
    appointment_id integer PRIMARY KEY,
    department_id  integer NOT NULL REFERENCES ops.departments,
    booked_on      date NOT NULL,
    scheduled_at   timestamp NOT NULL,
    status         text NOT NULL CHECK (status IN ('completed', 'no_show', 'cancelled')),
    CHECK (booked_on <= scheduled_at::date)
);

CREATE TABLE ops.visits (
    visit_id            integer PRIMARY KEY,
    department_id       integer NOT NULL REFERENCES ops.departments,
    clinician_id        integer NOT NULL REFERENCES ops.clinicians,
    appointment_id      integer UNIQUE REFERENCES ops.appointments,
    arrival_mode        text NOT NULL CHECK (arrival_mode IN ('appointment', 'walk_in')),
    triage_level        smallint CHECK (triage_level BETWEEN 1 AND 5),
    arrived_at          timestamp NOT NULL,
    consult_started_at  timestamp NOT NULL,
    departed_at         timestamp NOT NULL,
    CHECK (arrived_at <= consult_started_at AND consult_started_at < departed_at),
    CHECK ((arrival_mode = 'appointment') = (appointment_id IS NOT NULL))
);

CREATE TABLE ops.wait_events (
    wait_event_id  integer PRIMARY KEY,
    visit_id       integer NOT NULL REFERENCES ops.visits,
    stage          text NOT NULL CHECK (stage IN ('registration', 'triage', 'consultation')),
    started_at     timestamp NOT NULL,
    ended_at       timestamp NOT NULL,
    UNIQUE (visit_id, stage),
    CHECK (ended_at >= started_at)
);

CREATE INDEX ON ops.staff_shifts (department_id, starts_at);
CREATE INDEX ON ops.appointments (department_id, scheduled_at);
CREATE INDEX ON ops.visits (department_id, arrived_at);
