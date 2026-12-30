"""Lab startup only. PostgreSQL roles for the existing worker and two one-shot processes."""
import json
import re
import sys

from psycopg import sql

from store import connect, migrate

passwords = json.load(sys.stdin)
migrate()
with connect() as db:
    for role in ("api", "worker", "executor", "observer"):
        name = "torin_" + role
        if not re.fullmatch("[A-Fa-f0-9]{64}", passwords[role]):
            raise ValueError("Invalid lab credential")
        exists = db.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (name,)).fetchone()
        verb = sql.SQL("ALTER") if exists else sql.SQL("CREATE")
        db.execute(sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
            verb, sql.Identifier(name), sql.Literal(passwords[role])))
    db.execute("""
        GRANT SELECT ON incidents, cycles, events, investigations, jobs, evidence,
            proposals, observations, action_events TO torin_api;
        GRANT INSERT ON incidents, cycles, events, jobs, investigations,
            proposals, action_events TO torin_api;
        GRANT UPDATE ON incidents, cycles TO torin_api;
        -- API integration tests create their own schemas, never public tables.
        GRANT CREATE ON DATABASE torin TO torin_api;
        GRANT SELECT ON jobs, events, cycles, evidence, investigations TO torin_worker;
        GRANT INSERT, UPDATE ON evidence TO torin_worker;
        GRANT UPDATE ON jobs TO torin_worker;
        GRANT INSERT ON investigations TO torin_worker;
        GRANT SELECT ON observations TO torin_worker;
        GRANT SELECT ON incidents, investigations, events, cycles, evidence TO torin_executor;
        GRANT SELECT ON proposals, observations, action_events TO torin_executor, torin_observer;
        GRANT INSERT ON observations TO torin_observer;
        GRANT INSERT ON action_events TO torin_executor, torin_observer;
        ALTER TABLE action_events ENABLE ROW LEVEL SECURITY;
        DROP POLICY IF EXISTS read_history ON action_events;
        CREATE POLICY read_history ON action_events FOR SELECT USING (true);
        DROP POLICY IF EXISTS api_decision ON action_events;
        CREATE POLICY api_decision ON action_events FOR INSERT TO torin_api
            WITH CHECK (actor='approver' AND stage='decision');
        DROP POLICY IF EXISTS executor_receipt ON action_events;
        CREATE POLICY executor_receipt ON action_events FOR INSERT TO torin_executor
            WITH CHECK (actor='executor' AND stage IN ('claim','receipt'));
        DROP POLICY IF EXISTS observer_result ON action_events;
        CREATE POLICY observer_result ON action_events FOR INSERT TO torin_observer
            WITH CHECK (actor='observer' AND stage='verification');
    """)
