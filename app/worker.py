import logging
import time

import httpx
from psycopg.types.json import Jsonb

from evidence import collect
from investigations import run
from store import connect
import podpolicy


def claim():
    with connect() as db:
        job = db.execute("""
            WITH next_job AS (
                SELECT event_id FROM jobs WHERE finished_at IS NULL AND due_at <= now()
                ORDER BY due_at FOR UPDATE SKIP LOCKED LIMIT 1
            )
            UPDATE jobs j SET attempts=attempts+1, due_at=now()+interval '60 seconds'
            FROM next_job n JOIN events e ON e.id=n.event_id JOIN cycles c ON c.id=e.cycle_id
            WHERE j.event_id=n.event_id
            RETURNING j.event_id,j.attempts,e.received_at,c.starts_at,c.environment,c.service,c.alert_name
        """).fetchone()
        if job:
            job["saved"] = {
                row["source"]: row["snapshot"] for row in db.execute("""
                    SELECT source, snapshot FROM evidence
                    WHERE event_id=%s AND state='complete'
                """, (job["event_id"],))
            }
        return job


def gather(client, job):
    session = podpolicy.session(job["environment"])
    if not session or job["service"] != "web" or job["alert_name"] != "PodFailure":
        return collect(client, job)
    with connect() as db:
        row = db.execute("""SELECT id,sample FROM observations WHERE session_id=%s
            AND started_at=%s AND sample->>'kind'=%s""",
            (session, job["starts_at"], podpolicy.VERSION)).fetchone()
    if not row:
        return [(podpolicy.SOURCE, "empty", {}, {})]
    return [(podpolicy.SOURCE, "complete", {"observation": row["id"]}, row["sample"])]


def save(job, results):
    with connect() as db:
        current = db.execute("""
            SELECT event_id FROM jobs WHERE event_id=%s AND attempts=%s
            AND finished_at IS NULL FOR UPDATE
        """, (job["event_id"], job["attempts"])).fetchone()
        if not current:
            return
        for source, state, query, snapshot in results:
            db.execute("""
                INSERT INTO evidence(event_id, source, state, query, snapshot)
                VALUES (%s,%s,%s,%s,%s)
                ON CONFLICT (event_id,source) DO UPDATE
                SET state=excluded.state,query=excluded.query,snapshot=excluded.snapshot,
                    collected_at=clock_timestamp()
                WHERE evidence.state <> 'complete'
            """, (job["event_id"], source, state, Jsonb(query), Jsonb(snapshot)))
        retry = job["attempts"] < 4 and any(r[1] in ("empty", "unavailable") for r in results)
        db.execute("""
            UPDATE jobs SET finished_at=CASE WHEN %s THEN NULL ELSE now() END,
              due_at=now()+make_interval(secs => %s) WHERE event_id=%s
        """, (retry, 2 ** job["attempts"], job["event_id"]))
        if not retry:
            run(db, None, job["event_id"])


if __name__ == "__main__":
    with httpx.Client(timeout=4, trust_env=False) as client:
        while True:
            try:
                job = claim()
                if job:
                    save(job, gather(client, job))
                else:
                    time.sleep(1)
            except Exception:
                logging.exception("Evidence worker failed")
                time.sleep(3)
