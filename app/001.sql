CREATE TABLE IF NOT EXISTS incidents (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    environment text NOT NULL,
    service text NOT NULL,
    opened_at timestamptz NOT NULL,
    cleared_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE UNIQUE INDEX IF NOT EXISTS active_scope ON incidents(environment, service)
    WHERE cleared_at IS NULL;

CREATE TABLE IF NOT EXISTS cycles (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    incident_id bigint NOT NULL REFERENCES incidents,
    environment text NOT NULL,
    service text NOT NULL,
    fingerprint text NOT NULL,
    alert_name text NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz,
    UNIQUE (environment, service, fingerprint, starts_at)
);
CREATE INDEX IF NOT EXISTS cycles_incident ON cycles(incident_id);
CREATE TABLE IF NOT EXISTS events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    cycle_id bigint NOT NULL REFERENCES cycles,
    status text NOT NULL CHECK (status IN ('firing','resolved')),
    received_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    payload jsonb NOT NULL,
    UNIQUE (cycle_id, status)
);
CREATE TABLE IF NOT EXISTS jobs (
    event_id bigint PRIMARY KEY REFERENCES events,
    due_at timestamptz NOT NULL DEFAULT now(),
    attempts integer NOT NULL DEFAULT 0,
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS ready_jobs ON jobs(due_at) WHERE finished_at IS NULL;
CREATE TABLE IF NOT EXISTS evidence (
    event_id bigint NOT NULL REFERENCES events,
    source text NOT NULL,
    collected_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text NOT NULL,
    query jsonb NOT NULL,
    snapshot jsonb NOT NULL,
    PRIMARY KEY(event_id, source)
);
