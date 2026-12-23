-- The MCP servers never touch the ops tables. They read these views, each through its
-- own role. A view runs with its owner's rights, so a role needs no access to the tables.
CREATE SCHEMA ops_api;

CREATE VIEW ops_api.departments AS
SELECT code AS department, name, opens_at, closes_at, open_sundays
FROM ops.departments;

CREATE VIEW ops_api.visit_waits AS
SELECT d.code AS department,
       v.arrived_at::date AS day,
       extract(hour FROM v.arrived_at)::integer AS arrival_hour,
       extract(epoch FROM v.consult_started_at - v.arrived_at)::double precision / 60 AS wait_min
FROM ops.visits v JOIN ops.departments d USING (department_id);

CREATE VIEW ops_api.bookings AS
SELECT d.code AS department, a.scheduled_at::date AS day, a.status
FROM ops.appointments a JOIN ops.departments d USING (department_id);

-- One row per department and session. Outpatient clinics run one session a day, Emergency three.
CREATE VIEW ops_api.sessions AS
SELECT d.code AS department,
       s.starts_at::date AS day,
       s.starts_at,
       count(*)::integer AS clinicians,
       extract(epoch FROM max(s.ends_at) - s.starts_at)::double precision / 3600 AS hours
FROM ops.staff_shifts s JOIN ops.departments d USING (department_id)
GROUP BY d.code, s.starts_at;

CREATE TABLE kb.documents (
    source_id       text PRIMARY KEY,
    title           text NOT NULL,
    department      text NOT NULL,
    version         text NOT NULL,
    effective_date  date NOT NULL
);

CREATE TABLE kb.chunks (
    chunk_id    text PRIMARY KEY,
    source_id   text NOT NULL REFERENCES kb.documents ON DELETE CASCADE,
    position    integer NOT NULL,
    section     text NOT NULL,
    content     text NOT NULL,
    -- Title and section are searchable too, so "ENT sessions" finds the ENT document.
    search_text text NOT NULL,
    search      tsvector GENERATED ALWAYS AS (to_tsvector('english', search_text)) STORED,
    embedding   vector(384) NOT NULL,
    UNIQUE (source_id, position)
);
CREATE INDEX ON kb.chunks USING gin (search);
-- No vector index: with about 80 chunks, scanning them all is exact and takes milliseconds.

-- Local development passwords. A real deployment would set its own.
CREATE ROLE ro_ops LOGIN PASSWORD 'devpassword';
CREATE ROLE ro_kb LOGIN PASSWORD 'devpassword';
GRANT USAGE ON SCHEMA ops_api TO ro_ops;
GRANT SELECT ON ALL TABLES IN SCHEMA ops_api TO ro_ops;
GRANT USAGE ON SCHEMA kb TO ro_kb;
GRANT SELECT ON ALL TABLES IN SCHEMA kb TO ro_kb;

-- A second line of defence: short, read-only transactions by default.
ALTER ROLE ro_ops SET default_transaction_read_only = on;
ALTER ROLE ro_kb SET default_transaction_read_only = on;
ALTER ROLE ro_ops SET statement_timeout = '5s';
ALTER ROLE ro_kb SET statement_timeout = '5s';
