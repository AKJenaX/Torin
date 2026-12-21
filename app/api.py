import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import AwareDatetime, BaseModel, Field, model_validator

import store
import investigations
import recovery

token = Path("/run/secrets/webhook_token").read_text().strip()
templates = Jinja2Templates(directory="templates")


@asynccontextmanager
async def lifespan(app):
    with store.connect() as db:
        schema = db.execute("SELECT current_schema() AS name").fetchone()["name"]
    if schema.startswith("test_"):
        store.migrate()
    yield


app = FastAPI(title="TORIN incidents", lifespan=lifespan)


class Labels(BaseModel):
    environment: str = Field(min_length=1, max_length=80)
    service: str = Field(min_length=1, max_length=100)
    alertname: str = Field(min_length=1, max_length=150)
    severity: str = Field(default="unknown", max_length=50)


class Alert(BaseModel):
    status: Literal["firing", "resolved"]
    labels: Labels
    fingerprint: str = Field(min_length=1, max_length=128)
    startsAt: AwareDatetime
    endsAt: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_end(self):
        if self.status == "resolved" and (not self.endsAt or self.endsAt < self.startsAt):
            raise ValueError("Resolution requires endsAt at or after startsAt")
        if self.status == "firing":
            self.endsAt = None
        return self


class Batch(BaseModel):
    alerts: list[Alert] = Field(min_length=1, max_length=500)


def authenticate(authorization):
    if not token or not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Invalid webhook credentials")


@app.post("/v1/alerts/alertmanager", status_code=202)
def webhook(batch: Batch, authorization: str = Header(default="")):
    authenticate(authorization)
    with store.connect() as db:
        accepted = store.ingest(db, batch.alerts)
    return {"accepted": accepted, "duplicates": len(batch.alerts) - accepted}


@app.get("/health")
def health():
    with store.connect() as db:
        db.execute("SELECT 1 FROM incidents LIMIT 1")
    return {"status": "ok"}


@app.get("/v1/incidents")
def incidents():
    with store.connect() as db:
        return store.incident_list(db)


@app.get("/v1/incidents/{incident_id}")
def incident(incident_id: int):
    with store.connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        result = store.detail(db, incident_id)
        if result:
            result["investigations"] = investigations.history(db, incident_id)
            result["actions"] = [recovery.get(db, r["id"]) for r in db.execute(
                "SELECT id FROM proposals WHERE incident_id=%s ORDER BY id DESC LIMIT 20", (incident_id,))]
    if result is None:
        raise HTTPException(404, "Unknown incident")
    return result


@app.post("/v1/incidents/{incident_id}/investigations", status_code=201)
def investigate(incident_id: int, event_id: int, authorization: str = Header(default="")):
    authenticate(authorization)
    with store.connect() as db:
        result = investigations.run(db, incident_id, event_id)
    if not result:
        raise HTTPException(404, "No completed firing event for this incident")
    return result


@app.get("/v1/incidents/{incident_id}/investigations/{run_id}")
def investigation(incident_id: int, run_id: int):
    with store.connect() as db:
        result = db.execute("""
            SELECT r.* FROM investigations r JOIN events e ON e.id=r.event_id
            JOIN cycles c ON c.id=e.cycle_id WHERE c.incident_id=%s AND r.id=%s
        """, (incident_id, run_id)).fetchone()
    if not result:
        raise HTTPException(404, "Unknown investigation")
    return result


@app.get("/")
def index(request: Request):
    return templates.TemplateResponse(request, "viewer.html", {"items": incidents()})


@app.get("/incidents/{incident_id}")
def viewer(request: Request, incident_id: int):
    return templates.TemplateResponse(request, "viewer.html", {"item": incident(incident_id)})


class Proposal(BaseModel, extra="forbid"):
    request_id: UUID
    investigation_id: int = Field(gt=0, strict=True)
    session_id: UUID
    before: str = Field(pattern="^[0-9a-f]{64}$")


class Decision(BaseModel, extra="forbid"):
    revision: str = Field(pattern="^[0-9a-f]{64}$")


def check_role(role, authorization):
    credential = Path(f"/run/secrets/{role}_token").read_text().strip()
    if not credential or not secrets.compare_digest(authorization.encode(), f"Bearer {credential}".encode()):
        raise HTTPException(403, "Wrong recovery role")


@app.exception_handler(recovery.Conflict)
async def conflict(request, exc):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.post("/v1/incidents/{incident_id}/actions", status_code=201)
def propose(incident_id: int, body: Proposal, authorization: str = Header(default="")):
    check_role("proposer", authorization)
    with store.connect() as db:
        return recovery.propose(db, incident_id, body)


@app.get("/v1/actions/{action_id}")
def action(action_id: int):
    with store.connect() as db:
        item = recovery.get(db, action_id)
    if not item:
        raise HTTPException(404, "Unknown action")
    return item


@app.get("/v1/observations/{session_id}")
def observations(session_id: UUID):
    with store.connect() as db:
        return recovery.windows(db, session_id)


@app.post("/v1/actions/{action_id}/{decision}")
def decide(action_id: int, decision: Literal["approvals", "rejections"], body: Decision,
           authorization: str = Header(default="")):
    check_role("approver", authorization)
    with store.connect() as db:
        return recovery.decide(db, action_id, body.revision,
                               "approved" if decision == "approvals" else "rejected")
