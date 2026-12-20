CREATE TABLE IF NOT EXISTS investigations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id bigint NOT NULL REFERENCES jobs(event_id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    version text NOT NULL,
    inputs jsonb NOT NULL,
    report jsonb NOT NULL
);
CREATE INDEX IF NOT EXISTS investigations_event ON investigations(event_id, id DESC);
