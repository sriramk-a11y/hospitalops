-- The analyses people ask for, the reports a reviewer approved, and who did what.
CREATE TABLE app.analyses (
    id            uuid PRIMARY KEY,
    question      text NOT NULL,
    asked_by      text NOT NULL,
    status        text NOT NULL DEFAULT 'queued' CHECK (status IN (
        'queued', 'running', 'stopped',             -- the API's own; a stopped run can be retried
        'refused', 'planning_failed', 'budget_spent', 'failed',
        'awaiting_review', 'approved', 'rejected')),
    reason        text,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    queued_at     timestamptz NOT NULL DEFAULT now(),
    -- A copy of what the workflow handed to the reviewer, so that approving reads
    -- only this table and never the workflow's own state.
    review_round  integer NOT NULL DEFAULT 1,
    draft         jsonb,
    draft_hash    text,
    problems      jsonb NOT NULL DEFAULT '[]',
    evidence      jsonb NOT NULL DEFAULT '{"ledger": [], "passages": []}',
    usage         jsonb,
    -- A decision that is saved here but that the workflow has not received yet.
    decision      jsonb
);
CREATE INDEX ON app.analyses (queued_at) WHERE status = 'queued' OR decision IS NOT NULL;
CREATE INDEX ON app.analyses (created_at);

-- Policy POL-024: keep the approved version, the reviewer and the time for two years.
-- The primary key means that an analysis can be approved only once.
CREATE TABLE app.reports (
    analysis_id     uuid PRIMARY KEY REFERENCES app.analyses,
    question        text NOT NULL,
    draft           jsonb NOT NULL,   -- as the workflow wrote it
    draft_hash      text NOT NULL,
    draft_problems  jsonb NOT NULL,   -- what the Verifier found in the draft
    report          jsonb NOT NULL,   -- as the reviewer approved it, with any edits
    report_hash     text NOT NULL,
    problems        jsonb NOT NULL,   -- what the code checks found in the approved report
    evidence        jsonb NOT NULL,
    approved_by     text NOT NULL,
    approved_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE app.audit_log (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    analysis_id  uuid NOT NULL REFERENCES app.analyses,
    at           timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor        text NOT NULL,
    action       text NOT NULL,
    details      jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX ON app.audit_log (analysis_id, id);

-- Grants stop the API's role. This trigger also stops the owner, who has every grant.
CREATE FUNCTION app.refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'rows in % are never changed or deleted', TG_TABLE_NAME;
END $$;
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON app.audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION app.refuse_change();
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON app.reports
    FOR EACH STATEMENT EXECUTE FUNCTION app.refuse_change();

-- Local development passwords. A real deployment would set its own.
CREATE ROLE rw_app LOGIN PASSWORD 'devpassword';
CREATE ROLE ro_reports LOGIN PASSWORD 'devpassword';
GRANT USAGE ON SCHEMA app TO rw_app, ro_reports;
GRANT SELECT, INSERT, UPDATE ON app.analyses TO rw_app;
GRANT SELECT, INSERT ON app.reports, app.audit_log TO rw_app;
GRANT SELECT ON app.reports TO ro_reports;
ALTER ROLE rw_app SET statement_timeout = '10s';
ALTER ROLE ro_reports SET default_transaction_read_only = on;
ALTER ROLE ro_reports SET statement_timeout = '5s';
