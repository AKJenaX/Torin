from psycopg.types.json import Jsonb

from ranking import assess, validate, VERSION
import podpolicy


def run(db, incident_id, event_id):
    # A new run supersedes an approval. Serialize publication with the final fixture check.
    db.execute("SELECT pg_advisory_xact_lock(78105)")
    # Only finished jobs have stable snapshots. Never read from a different incident.
    event = db.execute("""
        SELECT j.event_id, c.environment, c.service, c.alert_name,
               extract(epoch FROM c.starts_at)::double precision AS start
        FROM jobs j JOIN events e ON e.id=j.event_id JOIN cycles c ON c.id=e.cycle_id
        WHERE j.event_id=%s AND j.finished_at IS NOT NULL
          AND (%s::bigint IS NULL OR c.incident_id=%s)
    """, (event_id, incident_id, incident_id)).fetchone()
    if not event:
        return None
    event["sources"] = {
        row.pop("source"): row for row in db.execute("""
            SELECT source,state,query,snapshot,collected_at::text AS collected_at
            FROM evidence WHERE event_id=%s AND source IN ('Prometheus','Jaeger','OpenSearch','PodProbe')
        """, (event_id,))
    }
    if podpolicy.session(event["environment"]):
        version, report = podpolicy.VERSION, podpolicy.report(event)
    else:
        version = VERSION
        report = validate(event, assess(event).model_dump()).model_dump()
    return db.execute("""
        INSERT INTO investigations(event_id,version,inputs,report)
        VALUES (%s,%s,%s,%s) RETURNING id,event_id,created_at,version,report
    """, (event_id, version, Jsonb(event), Jsonb(report))).fetchone()


def history(db, incident_id):
    return db.execute("""
        SELECT r.id,r.event_id,r.created_at,r.version,r.report
        FROM investigations r JOIN events e ON r.event_id=e.id
        JOIN cycles c ON e.cycle_id=c.id WHERE c.incident_id=%s
        ORDER BY r.id DESC LIMIT 20
    """, (incident_id,)).fetchall()
