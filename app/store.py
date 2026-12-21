from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


def connect():
    password = Path("/run/secrets/db_password").read_text().strip()
    return psycopg.connect(password=password, row_factory=dict_row, connect_timeout=4)


def migrate():
    with connect() as db:
        db.execute("SELECT pg_advisory_xact_lock(78101)")
        db.execute(Path(__file__).with_name("001.sql").read_text())
        db.execute(Path(__file__).with_name("002.sql").read_text())
        db.execute(Path(__file__).with_name("003.sql").read_text())


def ingest(db, alerts):
    # Always acquire scope locks in the same order, including multi-service batches.
    ordered = sorted(alerts, key=lambda a: (a.labels.environment, a.labels.service, a.startsAt))
    accepted = 0
    for alert in ordered:
        scope = (alert.labels.environment, alert.labels.service)
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", scope)
        identity = (*scope, alert.fingerprint, alert.startsAt)
        cycle = db.execute("""
            SELECT id, incident_id FROM cycles
            WHERE environment=%s AND service=%s AND fingerprint=%s AND starts_at=%s
        """, identity).fetchone()
        end = alert.endsAt if alert.status == "resolved" else None
        if not cycle:
            # A late, already-ended cycle cannot clear an unrelated active incident.
            incident = db.execute("""
                SELECT id FROM incidents WHERE environment=%s AND service=%s
                AND cleared_at IS NULL AND opened_at <= COALESCE(%s, 'infinity'::timestamptz)
            """, (*scope, end)).fetchone()
            if not incident:
                incident = db.execute("""
                    INSERT INTO incidents(environment, service, opened_at, cleared_at)
                    VALUES (%s,%s,%s,%s) RETURNING id
                """, (*scope, alert.startsAt, end)).fetchone()
            cycle = db.execute("""
                INSERT INTO cycles(environment, service, fingerprint, starts_at,
                                   incident_id, alert_name, ends_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id, incident_id
            """, (*identity, incident["id"], alert.labels.alertname, end)).fetchone()
        event = db.execute("""
            INSERT INTO events(cycle_id, status, payload) VALUES (%s,%s,%s)
            ON CONFLICT DO NOTHING RETURNING id
        """, (cycle["id"], alert.status, Jsonb(alert.model_dump(mode="json")))).fetchone()
        if not event:
            continue
        accepted += 1
        if end:
            db.execute("UPDATE cycles SET ends_at=%s WHERE id=%s", (end, cycle["id"]))
        else:
            db.execute("INSERT INTO jobs(event_id) VALUES (%s)", (event["id"],))
        db.execute("""
            UPDATE incidents SET opened_at=summary.first_start, cleared_at=summary.last_end
            FROM (SELECT incident_id, min(starts_at) first_start,
                  CASE WHEN bool_and(ends_at IS NOT NULL) THEN max(ends_at) END last_end
                  FROM cycles WHERE incident_id=%s GROUP BY incident_id) summary
            WHERE incidents.id=summary.incident_id
        """, (cycle["incident_id"],))
    return accepted


def incident_list(db):
    return db.execute("""
        SELECT i.*, array_agg(DISTINCT c.alert_name) AS alerts
        FROM incidents i JOIN cycles c ON c.incident_id=i.id
        GROUP BY i.id ORDER BY i.id DESC LIMIT 100
    """).fetchall()


def detail(db, incident_id):
    incident = db.execute("SELECT * FROM incidents WHERE id=%s", (incident_id,)).fetchone()
    if not incident:
        return None
    incident["events"] = db.execute("""
        SELECT e.id, e.received_at, e.payload, e.status, j.attempts, j.finished_at
        FROM events e JOIN cycles c ON e.cycle_id=c.id LEFT JOIN jobs j ON j.event_id=e.id
        WHERE c.incident_id=%s ORDER BY e.id
    """, (incident_id,)).fetchall()
    incident["evidence"] = db.execute("""
        SELECT v.* FROM evidence v JOIN events e ON v.event_id=e.id
        JOIN cycles c ON e.cycle_id=c.id WHERE c.incident_id=%s ORDER BY v.event_id,v.source
    """, (incident_id,)).fetchall()
    return incident
