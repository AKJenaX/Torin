-- P3 is an append-only record of one narrowly scoped lab action.
CREATE TABLE IF NOT EXISTS observations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_id uuid NOT NULL,
    started_at timestamptz NOT NULL,
    ended_at timestamptz NOT NULL CHECK (ended_at > started_at),
    sample jsonb NOT NULL,
    UNIQUE(session_id, started_at)
);

CREATE TABLE IF NOT EXISTS proposals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id bigint NOT NULL REFERENCES incidents,
    investigation_id bigint NOT NULL REFERENCES investigations,
    session_id uuid NOT NULL,
    baseline_id bigint NOT NULL REFERENCES observations,
    fault_id bigint NOT NULL REFERENCES observations,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    revision text NOT NULL UNIQUE,
    plan jsonb NOT NULL,
    request_id uuid NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS proposal_incident ON proposals(incident_id, id DESC);

CREATE TABLE IF NOT EXISTS action_events (
    action_id bigint NOT NULL REFERENCES proposals,
    stage text NOT NULL CHECK(stage IN ('decision','claim','receipt','verification')),
    outcome text NOT NULL,
    actor text NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    detail jsonb NOT NULL,
    PRIMARY KEY(action_id,stage)
);

CREATE OR REPLACE FUNCTION reject_recovery_edit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Recovery records are append-only';
END $$;
CREATE OR REPLACE TRIGGER protect_proposals BEFORE UPDATE OR DELETE ON proposals
    FOR EACH ROW EXECUTE FUNCTION reject_recovery_edit();
CREATE OR REPLACE TRIGGER protect_action_events BEFORE UPDATE OR DELETE ON action_events
    FOR EACH ROW EXECUTE FUNCTION reject_recovery_edit();
CREATE OR REPLACE TRIGGER protect_observations BEFORE UPDATE OR DELETE ON observations
    FOR EACH ROW EXECUTE FUNCTION reject_recovery_edit();
