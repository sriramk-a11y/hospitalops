-- The compliance engine: policy versions, records as received, and saved results.
-- Nothing here is ever changed. A correction or a re-check adds rows beside the old ones.
CREATE SCHEMA compliance;

-- A revision corrects how we wrote an SOP version as rules. The SOP itself is unchanged.
CREATE TABLE compliance.policies (
    fingerprint     text PRIMARY KEY,
    policy_id       text NOT NULL,
    version         text NOT NULL,
    revision        integer NOT NULL,
    effective_from  date NOT NULL,
    reason          text,           -- why a revision was needed
    document        jsonb NOT NULL,
    loaded_at       timestamptz NOT NULL DEFAULT now(),
    UNIQUE (policy_id, version, revision),
    CHECK (revision = 1 OR reason IS NOT NULL)
);

CREATE TABLE compliance.extracts (
    fingerprint  text PRIMARY KEY,
    file_name    text NOT NULL,
    row_count    integer NOT NULL,
    loaded_at    timestamptz NOT NULL DEFAULT now()
);

-- Every column is text, exactly as received. A blank stays a blank.
CREATE TABLE compliance.raw_records (
    extract                       text NOT NULL REFERENCES compliance.extracts,
    record_id                     text NOT NULL,
    patient_id                    text NOT NULL,
    appointment_id                text NOT NULL,
    department                    text NOT NULL,
    registration_timestamp        text NOT NULL,
    appointment_timestamp         text NOT NULL,
    consultation_start_timestamp  text NOT NULL,
    consultation_end_timestamp    text NOT NULL,
    patient_category              text NOT NULL,
    visit_type                    text NOT NULL,
    consultation_status           text NOT NULL,
    delay_reason                  text NOT NULL,
    consultant_code               text NOT NULL,
    data_source                   text NOT NULL,
    record_creation_timestamp     text NOT NULL,
    PRIMARY KEY (extract, record_id)
);

-- One check of one extract. The same policies, data and code always give the same results, so
-- the inputs are unique and running the check again adds nothing.
CREATE TABLE compliance.runs (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    extract         text NOT NULL REFERENCES compliance.extracts,
    policies        text[] NOT NULL,
    engine_version  text NOT NULL,
    ran_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (extract, policies, engine_version)
);

-- Where each record went, and why.
CREATE TABLE compliance.record_results (
    run_id           bigint NOT NULL REFERENCES compliance.runs,
    record_id        text NOT NULL,
    policy           text NOT NULL REFERENCES compliance.policies,
    department       text,
    month            date NOT NULL,
    record_group     text NOT NULL
        CHECK (record_group IN ('counted', 'excluded', 'unusable', 'duplicate')),
    outcome          text NOT NULL,
    rule_id          text,
    duplicate_of     text,
    booking_class    text,
    waiting_minutes  integer,
    target_minutes   integer,
    on_time          boolean,
    PRIMARY KEY (run_id, record_id),
    CHECK ((record_group = 'counted') = (on_time IS NOT NULL)),
    CHECK ((record_group = 'counted') = (rule_id IS NULL)),
    CHECK ((record_group = 'duplicate') = (duplicate_of IS NOT NULL))
);
CREATE INDEX ON compliance.record_results (run_id, department, month);

CREATE TABLE compliance.verdicts (
    run_id            bigint NOT NULL REFERENCES compliance.runs,
    rule_id           text NOT NULL,
    department        text NOT NULL,
    month             date NOT NULL,
    policy            text NOT NULL REFERENCES compliance.policies,
    result            text NOT NULL CHECK (
        result IN ('COMPLIANT', 'VIOLATION', 'INDETERMINATE', 'INSUFFICIENT_DATA')),
    severity          text,
    threshold         numeric NOT NULL,
    counted           integer NOT NULL,
    on_time           integer NOT NULL,
    excluded          integer NOT NULL,
    unusable          integer NOT NULL,
    duplicates        integer NOT NULL,
    unassigned        integer NOT NULL,
    needed_to_change  integer,
    PRIMARY KEY (run_id, rule_id, department, month),
    CHECK ((result = 'VIOLATION') = (severity IS NOT NULL)),
    CHECK (on_time <= counted)
);

DO $$
DECLARE name text;
BEGIN
    FOREACH name IN ARRAY ARRAY[
        'policies', 'extracts', 'raw_records', 'runs', 'record_results', 'verdicts']
    LOOP
        EXECUTE format(
            'CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON compliance.%I '
            'FOR EACH STATEMENT EXECUTE FUNCTION app.refuse_change()', name);
    END LOOP;
END $$;

-- Local development password. A real deployment would set its own.
CREATE ROLE rw_compliance LOGIN PASSWORD 'devpassword';
GRANT USAGE ON SCHEMA compliance TO rw_compliance;
GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA compliance TO rw_compliance;
ALTER ROLE rw_compliance SET statement_timeout = '30s';
