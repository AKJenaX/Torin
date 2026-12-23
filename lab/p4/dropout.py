"""Negative control in a disposable observer only. No API or worker instrumentation."""
import sys
from uuid import UUID

import httpx
import observer
from store import connect

session = UUID(sys.argv[1])
normal = observer.telemetry


def drop(request):
    raise httpx.ConnectError("P4 isolated metrics transport failure", request=request)


def telemetry(client, sample, end):
    with connect() as db:
        receipt = db.execute("""SELECT 1 FROM proposals p JOIN action_events e ON p.id=e.action_id
            WHERE p.session_id=%s AND e.stage='receipt'""", (session,)).fetchone()
    if receipt:
        # Exercise the real missing-data path while continuing gRPC and direct flag checks.
        with httpx.Client(transport=httpx.MockTransport(drop)) as offline:
            normal(offline, sample, end)
    else:
        normal(client, sample, end)


observer.telemetry = telemetry
observer.run(session, 16)
