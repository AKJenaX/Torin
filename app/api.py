import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.templating import Jinja2Templates
from pydantic import AwareDatetime, BaseModel, Field, model_validator

import store
import investigations

token = Path("/run/secrets/webhook_token").read_text().strip()
templates = Jinja2Templates(directory="templates")


@asynccontextmanager
async def lifespan(app):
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
