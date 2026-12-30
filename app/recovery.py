"""P0 Ad policy and durable decision records. No fixture write access here."""
import hashlib
import json
from datetime import timedelta

from psycopg.types.json import Jsonb

import ranking
import podpolicy
from verification import VERIFY, classify

# Exact pinned LF and CRLF files, with only adFailure.defaultVariant switched on.
REVISIONS = {
    "64cdc07cd5facd8dc623ad5a5981467c45a6cb859b4c62a758a142e68b992467":
        "0cb894e0df03c8827f84dd9b4c6fad2ab04f71090a051d6d01cbac9c6be84acb",
    "5aa9eeaaa2f972792fb4ed96723d197c28684c61a70f8a7266806d4d9256d764":
        "15416e2c818eb5b44cea168957b9a7a1a20c48323c5b2014e96ec91b676511d6",
}
LOCK = 78103


class Conflict(Exception):
    pass


def require(condition, message):
    if not condition:
        raise Conflict(message)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def current_run(db, incident):
    row = db.execute("""
        SELECT r.*,c.starts_at,c.ends_at,c.alert_name,i.environment,i.service,i.cleared_at
        FROM investigations r JOIN events e ON e.id=r.event_id
        JOIN cycles c ON c.id=e.cycle_id JOIN incidents i ON i.id=c.incident_id
        WHERE i.id=%s ORDER BY r.id DESC LIMIT 1
    """, (incident,)).fetchone()
    require(row and not row["cleared_at"] and not row["ends_at"], "Requires an active investigation")
    cluster = podpolicy.session(row["environment"])
    if cluster:
        require((row["service"], row["alert_name"]) == ("web", "PodFailure"), "Wrong cluster alert")
    else:
        require((row["environment"], row["service"], row["alert_name"]) ==
                ("p0", "ad", "AdHighErrorRate"), "Wrong Ad alert")
    active = db.execute("""SELECT count(*) n FROM cycles
        WHERE incident_id=%s AND ends_at IS NULL""", (incident,)).fetchone()
    require(active["n"] == 1, "Competing active alerts")
    ctx = row["inputs"]
    require(row["version"] == (podpolicy.VERSION if cluster else ranking.VERSION)
            and ctx["event_id"] == row["event_id"] and ctx["environment"] == row["environment"]
            and ctx["service"] == row["service"], "Wrong evidence scope")
    evidence = {r["source"]: r for r in db.execute(
        "SELECT source,state,snapshot,query FROM evidence WHERE event_id=%s", (row["event_id"],))}
    for source in ((podpolicy.SOURCE,) if cluster else ranking.SOURCES):
        saved = ctx["sources"].get(source, {})
        require(saved.get("state") == "complete" and source in evidence and
                all(saved.get(k) == evidence[source][k] for k in ("state", "snapshot", "query")),
                "Missing or changed evidence")
    if cluster:
        require(row["report"] == podpolicy.report(ctx) and row["report"]["outcome"] == "ranked",
                "Unsupported cluster diagnosis")
        return row
    # Integrity and deterministic compatibility alone never establish the flag state.
    try:
        report = ranking.validate(ctx, row["report"])
    except ValueError as exc:
        raise Conflict("Investigation no longer validates") from exc
    require(report.outcome == "ranked" and report.ranking[0].service == "ad"
            and report.ranking[0].mechanism == "GetAds unavailable", "Unsupported diagnosis")
    return row


def windows(db, session):
    return db.execute("""SELECT * FROM observations WHERE session_id=%s
                         ORDER BY started_at""", (session,)).fetchall()


def measurements(db, session, run, now):
    samples = windows(db, session)
    if run["version"] == podpolicy.VERSION:
        require(session == podpolicy.session(run["environment"]), "Wrong cluster session")
        return podpolicy.measurements(samples, run, now, require)
    require(len(samples) >= 2, "Need independent baseline and fault windows")
    last = samples[-1]
    # Keep cold-start and dropout windows in the record. Only a complete healthy
    # window before the alert can become the reference.
    base = next((s for s in reversed(samples[:-1]) if s["ended_at"] <= run["starts_at"]
                 and classify(s["sample"]) == "healthy"), None)
    require(base and base["ended_at"] <= last["started_at"]
            and last["ended_at"] >= run["starts_at"]
            and timedelta(0) <= now-last["ended_at"] <= timedelta(seconds=45)
            and now-base["started_at"] <= timedelta(minutes=12)
            and classify(last["sample"], base["sample"]) == "fault",
            "No fresh matched observation of active fault under load")
    return base, last


def event(db, action, stage, outcome, actor, detail):
    db.execute("""INSERT INTO action_events(action_id,stage,outcome,actor,detail)
                  VALUES (%s,%s,%s,%s,%s)""", (action, stage, outcome, actor, Jsonb(detail)))


def now(db):
    return db.execute("SELECT clock_timestamp() t").fetchone()["t"]


def get(db, action):
    p = db.execute("SELECT * FROM proposals WHERE id=%s", (action,)).fetchone()
    if not p:
        return None
    p["events"] = {e["stage"]: e for e in db.execute(
        "SELECT * FROM action_events WHERE action_id=%s ORDER BY recorded_at", (action,))}
    p["state"] = "pending"
    for stage in ("decision", "claim", "receipt", "verification"):
        if stage in p["events"]:
            p["state"] = p["events"][stage]["outcome"]
    if p["state"] in ("pending", "approved") and now(db) >= p["expires_at"]:
        p["state"] = "expired"
    return p


def plan(run, request_id, incident, session, base, fault, before, expiry):
    if run["version"] == podpolicy.VERSION:
        state = run["inputs"]["sources"][podpolicy.SOURCE]["snapshot"]["final"]
        require(before == digest(state), "Stale cluster target")
        return dict(action=podpolicy.ACTION, target=podpolicy.TARGET, expected="injected", desired="absent",
                    before=before, resource=state, request_id=str(request_id), actor="proposer",
                    incident=incident, investigation=run["id"], event=run["event_id"],
                    evidence_sha256=digest(run["inputs"]), report_sha256=digest(run["report"]),
                    session=str(session), baseline=base, fault=fault, expires=expiry.timestamp(),
                    impact="End only the named PodChaos injection", verify=podpolicy.VERIFY)
    require(before in REVISIONS, "Only the pinned Ad fault revision is permitted")
    return dict(action="restore_ad_flag", target="p0/ad/adFailure", expected="on", desired="off",
                before=before, after=REVISIONS[before], request_id=str(request_id),
                actor="proposer", incident=incident, investigation=run["id"], event=run["event_id"],
                evidence_sha256=digest(run["inputs"]), report_sha256=digest(run["report"]),
                session=str(session), baseline=base, fault=fault, expires=expiry.timestamp(),
                impact="Disable injected GetAds errors without restarting Ad or flagd", verify=VERIFY)


def propose(db, incident, body):
    db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
    prior = db.execute("SELECT * FROM proposals WHERE request_id=%s", (body.request_id,)).fetchone()
    if prior:
        require((incident, body.investigation_id, body.session_id, body.before) ==
                (prior["incident_id"], prior["investigation_id"], prior["session_id"],
                 prior["plan"]["before"]), "Request ID already bound")
        return get(db, prior["id"])
    run = current_run(db, incident)
    action = podpolicy.ACTION if run["version"] == podpolicy.VERSION else "restore_ad_flag"
    latest = db.execute("SELECT id FROM proposals WHERE plan->>'action'=%s ORDER BY id DESC LIMIT 1",
                        (action,)).fetchone()
    if latest:
        require(get(db, latest["id"])["state"] not in
                ("pending", "approved", "executing", "applied", "reconciled", "unknown"),
                "Target already reserved or requires reconciliation")
    require(run["id"] == body.investigation_id, "Stale investigation")
    require(not db.execute("""SELECT 1 FROM proposals p JOIN action_events a ON p.id=a.action_id
        WHERE p.investigation_id=%s AND a.stage='claim'""", (run["id"],)).fetchone(),
        "Already attempted for this investigation")
    t = now(db)
    base, fault = measurements(db, body.session_id, run, t)
    expiry = t + timedelta(seconds=120)
    if action == podpolicy.ACTION:
        expiry = min(expiry, podpolicy.safe_deadline(fault["sample"]["final"]))
        uid = fault["sample"]["final"]["experiment"]["uid"]
        require(not db.execute("""SELECT 1 FROM proposals p JOIN action_events a ON a.action_id=p.id
            WHERE a.stage='claim' AND p.plan#>>'{resource,experiment,uid}'=%s""", (uid,)).fetchone(),
            "Experiment already claimed")
    payload = plan(run, body.request_id, incident, body.session_id, base["id"], fault["id"],
                   body.before, expiry)
    row = db.execute("""INSERT INTO proposals(incident_id,investigation_id,session_id,
        baseline_id,fault_id,expires_at,revision,plan,request_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
        (incident, run["id"], body.session_id, base["id"], fault["id"], expiry,
         digest(payload), Jsonb(payload), body.request_id)).fetchone()
    return get(db, row["id"])


def recheck(db, p):
    run = current_run(db, p["incident_id"])
    payload = plan(run, p["request_id"], p["incident_id"], p["session_id"], p["baseline_id"],
                   p["fault_id"], p["plan"]["before"], p["expires_at"])
    require(payload == p["plan"] and digest(payload) == p["revision"], "Stale proposal")
    t = now(db)
    require(t < p["expires_at"], "Expired proposal")
    base, _ = measurements(db, p["session_id"], run, t)
    require(base["id"] == p["baseline_id"], "Baseline changed")


def decide(db, action, revision, outcome):
    db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
    p = get(db, action)
    require(p and revision == p["revision"], "Unknown or stale proposal")
    prior = p["events"].get("decision")
    if prior:
        require(prior["outcome"] == outcome, "Decision is final")
        return p
    require(p["state"] == "pending", "Proposal no longer pending")
    if outcome == "approved":
        recheck(db, p)
    event(db, action, "decision", outcome, "approver", {"revision": revision})
    return get(db, action)
