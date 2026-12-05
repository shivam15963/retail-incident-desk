import json
import os
import secrets
from contextlib import asynccontextmanager
from datetime import timedelta

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles

from .contracts import Credentials, Document, Review, Revision, TicketAction, TicketEdit, TicketInput
from .domain import SLA_MINUTES, SLA_VERSION, parse_time, priority, sanitize, stamp, utc_now
from .store import ROOT, connection, digest, encode, hash_password, initialize


@asynccontextmanager
async def lifespan(app):
    initialize()
    yield


app = FastAPI(title="Retail Incident Desk", version="1.0", lifespan=lifespan)
AUTH_COOKIE = "incident_session"
TRANSITIONS = {
    "start": ({"Open"}, "In Progress"),
    "resolve": ({"In Progress"}, "Resolved"),
    "close": ({"Resolved"}, "Closed"),
    "reopen": ({"Resolved", "Closed"}, "In Progress"),
}


def error(code, message):
    raise HTTPException(code, message)


def auth(request: Request):
    token = request.cookies.get(AUTH_COOKIE, "")
    with connection() as db:
        actor = db.execute(
            """SELECT u.id, u.username, u.role, u.tier, s.csrf FROM sessions s
               JOIN users u ON s.user_id = u.id
               WHERE s.token = ? AND s.expires_at > ? AND u.active = 1""",
            (token, stamp(utc_now())),
        ).fetchone()
    if not actor:
        error(401, "Sign in to continue")
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if not secrets.compare_digest(actor["csrf"], request.headers.get("X-CSRF-Token", "")):
            error(403, "Invalid request token")
    return actor


def require_admin(actor):
    if actor["role"] != "admin":
        error(403, "Administrator access required")


def ticket_row(db, key):
    row = db.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
    if row is None:
        error(404, "Incident not found")
    return row


def check_version(ticket, version):
    if ticket["version"] != version:
        error(409, "The incident changed. Refresh and try again.")


def require_ticket_write(ticket, actor):
    if actor["tier"] < ticket["tier"]:
        error(403, "This action requires the current support tier")


def check_key(key):
    if not key or len(key) > 100:
        error(400, "Send a valid Idempotency-Key header")


def replay(db, actor, operation, key, payload):
    check_key(key)
    previous = db.execute(
        "SELECT digest, response FROM idempotency WHERE actor = ? AND operation = ? AND key = ?",
        (actor["id"], operation, key),
    ).fetchone()
    if previous is None:
        return None
    if previous["digest"] != digest(encode(payload)):
        error(409, "This request key belongs to a different payload")
    return json.loads(previous["response"])


def remember(db, actor, operation, key, payload, result):
    db.execute("INSERT INTO idempotency VALUES (?, ?, ?, ?, ?)", (
        actor["id"], operation, key, digest(encode(payload)), encode(result),
    ))


def add_event(db, ticket_id, actor, kind, now, payload):
    db.execute(
        "INSERT INTO events(ticket_id, actor, kind, occurred_at, available_at, payload) VALUES (?, ?, ?, ?, ?, ?)",
        (ticket_id, actor["id"], kind, now, now, encode(payload)),
    )


def enqueue(db, kind, target, ticket_id, now):
    db.execute(
        "INSERT INTO jobs(logical_key, kind, target, ticket_id, state, next_at) VALUES (?, ?, ?, ?, 'queued', ?)",
        (f"{kind}:{target}", kind, target, ticket_id, now),
    )


def ticket_view(row):
    data = dict(row)
    resolved = data.get("first_resolved_at")
    now = stamp(utc_now())
    if resolved:
        data["sla_state"] = "met" if resolved <= data["deadline"] else "breached"
    else:
        data["sla_state"] = "overdue" if now > data["deadline"] else "due"
    return data


def risk_view(row):
    return {**json.loads(row["payload"]), "state": row["state"], "probability": row["probability"], "band": row["band"]}


@app.get("/api/v1/health")
def health():
    with connection() as db:
        db.execute("SELECT 1").fetchone()
    return {"state": "ready"}


@app.post("/api/v1/sessions")
def sign_in(data: Credentials, response: Response):
    with connection(write=True) as db:
        user = db.execute("SELECT * FROM users WHERE username = ? AND active = 1", (data.username,)).fetchone()
        if user is None or not secrets.compare_digest(
            user["password_hash"], hash_password(data.password, user["password_hash"].split(":")[0])
        ):
            error(401, "Invalid username or password")
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (stamp(utc_now()),))
        db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", (
            token, user["id"], csrf, stamp(utc_now() + timedelta(hours=12)),
        ))
    response.set_cookie(AUTH_COOKIE, token, httponly=True, samesite="strict", max_age=43200,
                        secure=os.environ.get("INCIDENT_SECURE_COOKIE") == "1")
    return {key: user[key] for key in ("id", "username", "role", "tier")} | {"csrf": csrf}


@app.get("/api/v1/sessions/current")
def current_session(actor=Depends(auth)):
    return dict(actor)


@app.delete("/api/v1/sessions/current")
def sign_out(request: Request, response: Response, actor=Depends(auth)):
    with connection(write=True) as db:
        db.execute("DELETE FROM sessions WHERE token = ?", (request.cookies[AUTH_COOKIE],))
    response.delete_cookie(AUTH_COOKIE)
    return {"signed_out": True}


@app.get("/api/v1/users")
def users(actor=Depends(auth)):
    with connection() as db:
        return [dict(row) for row in db.execute(
            "SELECT id, username, tier, role FROM users WHERE active = 1 ORDER BY tier, username"
        )]


@app.get("/api/v1/tickets")
def list_tickets(
    q: str = Query("", max_length=180), service: str = Query("", max_length=32),
    status: str = Query("", max_length=32), band: str = Query("", max_length=32),
    priority_filter: str = Query("", alias="priority", max_length=3), assignee: int | None = None,
    sla: str = Query("", max_length=16), before: int | None = None,
    limit: int = Query(40, ge=1, le=100), actor=Depends(auth),
):
    predicates, params = [], []
    if q:
        predicates.append("(instr(lower(t.summary), lower(?)) > 0 OR instr(lower(t.key), lower(?)) > 0)")
        params += [q, q]
    for name, value in (("t.service", service), ("t.status", status), ("t.priority", priority_filter),
                        ("t.assignee", assignee), ("COALESCE(r.band, r.state)", band)):
        if value is not None and value != "":
            predicates.append(f"{name} = ?")
            params.append(value)
    if before:
        predicates.append("t.id < ?")
        params.append(before)
    if sla:
        predicates.append("""CASE WHEN first_resolved_at IS NOT NULL THEN
            CASE WHEN first_resolved_at <= deadline THEN 'met' ELSE 'breached' END
            WHEN deadline < ? THEN 'overdue' ELSE 'due' END = ?""")
        params += [stamp(utc_now()), sla]
    where = " AND ".join(predicates) or "1=1"
    with connection() as db:
        rows = db.execute(
            f"""SELECT t.*, r.state risk_state, r.band risk_band, r.probability, u.username assignee_name
                FROM tickets t JOIN risk r ON t.id = r.ticket_id
                LEFT JOIN users u ON u.id = t.assignee WHERE {where} ORDER BY t.id DESC LIMIT ?""",
            (*params, limit + 1),
        ).fetchall()
    return {"items": [ticket_view(row) for row in rows[:limit]],
            "next": rows[limit - 1]["id"] if len(rows) > limit else None}


@app.post("/api/v1/tickets", status_code=201)
def create_ticket(data: TicketInput, actor=Depends(auth), key: str = Header("", alias="Idempotency-Key")):
    payload = data.model_dump()
    p = priority(data.impact, data.urgency)
    summary, description, logs = (sanitize(payload[field]) for field in ("summary", "description", "logs"))
    if not summary:
        error(422, "A summary is required")
    with connection(write=True) as db:
        if previous := replay(db, actor, "create", key, payload):
            return previous
        now = utc_now()
        created = stamp(now)
        deadline = stamp(now + timedelta(minutes=SLA_MINUTES[p]))
        cursor = db.execute(
            """INSERT INTO tickets(summary, description, logs, service, environment, impact, urgency, priority,
               tier, status, created_at, updated_at, deadline, policy_version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open', ?, ?, ?, ?)""",
            (summary, description, logs, data.service, data.environment, data.impact, data.urgency, p,
             data.tier, created, created, deadline, SLA_VERSION),
        )
        ticket_id = cursor.lastrowid
        incident_key = f"RET-{ticket_id:04}"
        db.execute("UPDATE tickets SET key = ? WHERE id = ?", (incident_key, ticket_id))
        recent = stamp(now - timedelta(hours=24))
        recent_count = db.execute(
            "SELECT count(*) FROM tickets WHERE service = ? AND environment = ? AND created_at >= ? AND id < ?",
            (data.service, data.environment, recent, ticket_id),
        ).fetchone()[0]
        changes = db.execute(
            """SELECT count(*) FROM evidence WHERE kind = 'change' AND service = ? AND environment = ?
               AND occurred_at BETWEEN ? AND ? AND available_at <= ? AND revoked = 0
               AND (retired_at IS NULL OR retired_at > ?)""",
            (data.service, data.environment, recent, created, created, created),
        ).fetchone()[0]
        snapshot = payload | {"summary": summary, "description": description, "logs": logs, "priority": p,
                              "created_at": created, "recent_incidents": recent_count,
                              "visible_changes": changes, "sla_policy_version": SLA_VERSION, "schema_version": 1}
        db.execute("INSERT INTO snapshots VALUES (?, ?)", (ticket_id, encode(snapshot)))
        add_event(db, ticket_id, actor, "created", created, {"tier": data.tier, "priority": p})
        state = "pending" if data.tier == 1 else "ineligible"
        db.execute("INSERT INTO risk VALUES (?, ?, NULL, NULL, '{}')", (ticket_id, state))
        if data.tier == 1:
            enqueue(db, "risk", ticket_id, ticket_id, created)
        result = ticket_view(ticket_row(db, incident_key)) | {"risk_state": state}
        remember(db, actor, "create", key, payload, result)
        return result


@app.get("/api/v1/tickets/{incident_key}")
def get_ticket(incident_key: str, actor=Depends(auth)):
    with connection() as db:
        ticket = ticket_row(db, incident_key)
        latest = db.execute("SELECT id FROM rca_runs WHERE ticket_id = ? ORDER BY id DESC LIMIT 1", (ticket["id"],)).fetchone()
        risk = db.execute("SELECT * FROM risk WHERE ticket_id = ?", (ticket["id"],)).fetchone()
        return ticket_view(ticket) | {"risk": risk_view(risk), "latest_run_id": latest["id"] if latest else None}


@app.patch("/api/v1/tickets/{incident_key}")
def edit_ticket(incident_key: str, data: TicketEdit, actor=Depends(auth)):
    with connection(write=True) as db:
        ticket = ticket_row(db, incident_key)
        require_ticket_write(ticket, actor)
        check_version(ticket, data.version)
        if data.tier != ticket["tier"]:
            error(409, "Use the escalation action to change support tier")
        values = data.model_dump(exclude={"version", "tier"})
        for field in ("summary", "description", "logs"):
            values[field] = sanitize(values[field])
        if not values["summary"]:
            error(422, "A summary is required")
        values["priority"] = priority(data.impact, data.urgency)
        updates = {field: value for field, value in values.items() if ticket[field] != value}
        if not updates:
            return ticket_view(ticket)
        now = stamp(utc_now())
        assignments = ", ".join(f"{field} = ?" for field in updates)
        db.execute(f"UPDATE tickets SET {assignments}, version = version + 1, updated_at = ? WHERE id = ?",
                   (*updates.values(), now, ticket["id"]))
        add_event(db, ticket["id"], actor, "updated", now, {"fields": list(updates)})
        return ticket_view(ticket_row(db, incident_key))


@app.get("/api/v1/tickets/{incident_key}/events")
def events(incident_key: str, after: int = 0, limit: int = Query(100, ge=1, le=200), actor=Depends(auth)):
    with connection() as db:
        ticket = ticket_row(db, incident_key)
        rows = db.execute(
            """SELECT e.*, u.username FROM events e JOIN users u ON u.id = e.actor
               WHERE e.ticket_id = ? AND e.id > ? ORDER BY e.id LIMIT ?""",
            (ticket["id"], after, limit + 1),
        ).fetchall()
    return {"items": [dict(row) | {"payload": json.loads(row["payload"])} for row in rows[:limit]],
            "next": rows[limit - 1]["id"] if len(rows) > limit else None}


@app.post("/api/v1/tickets/{incident_key}/events")
def ticket_action(incident_key: str, data: TicketAction, actor=Depends(auth)):
    note = sanitize(data.note)
    if data.kind in {"resolve", "reopen", "comment", "escalate"} and not note:
        error(422, "A note is required for this action")
    with connection(write=True) as db:
        ticket = ticket_row(db, incident_key)
        check_version(ticket, data.version)
        if data.kind != "comment":
            require_ticket_write(ticket, actor)
        now = stamp(utc_now())
        fields = {}
        meta = {"note": note}
        if data.kind in TRANSITIONS:
            eligible, new_state = TRANSITIONS[data.kind]
            if ticket["status"] not in eligible:
                error(409, "Invalid status transition")
            fields["status"] = new_state
            meta |= {"from": ticket["status"], "to": new_state}
            if data.kind == "resolve" and ticket["first_resolved_at"] is None:
                fields["first_resolved_at"] = now
        elif data.kind == "escalate":
            if data.tier is None or data.tier <= ticket["tier"] or ticket["status"] in {"Resolved", "Closed"}:
                error(409, "Only active tickets can move to a higher tier")
            fields |= {"tier": data.tier, "assignee": None}
            meta |= {"from_tier": ticket["tier"], "to_tier": data.tier}
        elif data.kind == "assign":
            if data.assignee is not None and not db.execute(
                "SELECT id FROM users WHERE id = ? AND active = 1 AND tier = ?",
                (data.assignee, ticket["tier"]),
            ).fetchone():
                error(422, "Select an active user at the current support tier")
            fields["assignee"] = data.assignee
            meta |= {"from": ticket["assignee"], "to": data.assignee}
        fields["updated_at"] = now
        assignments = ", ".join(f"{field} = ?" for field in fields)
        db.execute(f"UPDATE tickets SET {assignments}, version = version + 1 WHERE id = ?",
                   (*fields.values(), ticket["id"]))
        add_event(db, ticket["id"], actor, data.kind, now, meta)
        return ticket_view(ticket_row(db, incident_key))


@app.get("/api/v1/tickets/{incident_key}/risk")
def get_risk(incident_key: str, actor=Depends(auth)):
    with connection() as db:
        ticket = ticket_row(db, incident_key)
        return risk_view(db.execute("SELECT * FROM risk WHERE ticket_id = ?", (ticket["id"],)).fetchone())


@app.post("/api/v1/tickets/{incident_key}/rca-runs", status_code=202)
def start_rca(incident_key: str, data: Revision, actor=Depends(auth), key: str = Header("", alias="Idempotency-Key")):
    with connection(write=True) as db:
        operation = f"rca:{incident_key}"
        if previous := replay(db, actor, operation, key, data.model_dump()):
            return previous
        ticket = ticket_row(db, incident_key)
        check_version(ticket, data.version)
        now = stamp(utc_now())
        cursor = db.execute(
            "INSERT INTO rca_runs(ticket_id, ticket_version, actor, cutoff, state) VALUES (?, ?, ?, ?, 'queued')",
            (ticket["id"], ticket["version"], actor["id"], now),
        )
        result = {"id": cursor.lastrowid, "state": "queued"}
        enqueue(db, "rca", result["id"], ticket["id"], now)
        remember(db, actor, operation, key, data.model_dump(), result)
        return result


def rca_row(db, ticket_id, run_id):
    row = db.execute("SELECT * FROM rca_runs WHERE id = ? AND ticket_id = ?", (run_id, ticket_id)).fetchone()
    if row is None:
        error(404, "Analysis not found")
    return row


def citation_visible(db, citation, actor):
    row = db.execute(
        "SELECT revoked, min_tier, digest FROM evidence WHERE document_id = ? AND version = ?",
        (citation["document_id"], citation["version"]),
    ).fetchone()
    return bool(row and not row["revoked"] and row["min_tier"] <= actor["tier"] and row["digest"] == citation["digest"])


@app.get("/api/v1/tickets/{incident_key}/rca-runs/{run_id}")
def get_rca(incident_key: str, run_id: int, actor=Depends(auth)):
    with connection() as db:
        ticket = ticket_row(db, incident_key)
        run = rca_row(db, ticket["id"], run_id)
        result = json.loads(run["result"]) if run["result"] else {}
        review = db.execute("SELECT * FROM reviews WHERE run_id = ?", (run_id,)).fetchone()
        latest_id = db.execute("SELECT max(id) FROM rca_runs WHERE ticket_id = ?", (ticket["id"],)).fetchone()[0]
        state = run["state"]
        if any(not citation_visible(db, item, actor) for item in result.get("sources", [])):
            result, state, review = {}, "evidence_unavailable", None
        job = db.execute("SELECT state FROM jobs WHERE logical_key = ?", (f"rca:{run_id}",)).fetchone()
        if state == "queued" and job and job["state"] == "running":
            state = "running"
        return {"id": run_id, "state": state, "cutoff": run["cutoff"], "ticket_version": run["ticket_version"],
                "stale": ticket["version"] != run["ticket_version"] or run_id != latest_id, "result": result,
                "review": dict(review) if review else None}


@app.post("/api/v1/tickets/{incident_key}/rca-runs/{run_id}/reviews")
def review_rca(incident_key: str, run_id: int, data: Review, actor=Depends(auth),
               key: str = Header("", alias="Idempotency-Key")):
    note = sanitize(data.note)
    if data.decision in {"edit", "reject", "more_evidence"} and not note:
        error(422, "Add a reason or an edited assessment")
    with connection(write=True) as db:
        operation = f"review:{incident_key}:{run_id}"
        if previous := replay(db, actor, operation, key, data.model_dump()):
            return previous
        ticket = ticket_row(db, incident_key)
        require_ticket_write(ticket, actor)
        check_version(ticket, data.version)
        run = rca_row(db, ticket["id"], run_id)
        latest_id = db.execute("SELECT max(id) FROM rca_runs WHERE ticket_id = ?", (ticket["id"],)).fetchone()[0]
        if run["ticket_version"] != ticket["version"] or run_id != latest_id:
            error(409, "This analysis is stale")
        result = json.loads(run["result"]) if run["result"] else {}
        if run["state"] not in {"ready", "insufficient_evidence", "generation_unavailable", "evidence_only"}:
            error(409, "The analysis is not ready for review")
        if data.decision in {"accept", "edit"} and run["state"] not in {"ready", "evidence_only"}:
            error(409, "A supported draft is required")
        if any(not citation_visible(db, item, actor) for item in result.get("sources", [])):
            error(409, "Evidence access has changed")
        if db.execute("SELECT 1 FROM reviews WHERE run_id = ?", (run_id,)).fetchone():
            error(409, "This analysis already has a final review")
        now = stamp(utc_now())
        db.execute("INSERT INTO reviews VALUES (?, ?, ?, ?, ?)", (run_id, actor["id"], data.decision, note, now))
        response = {"decision": data.decision, "note": note, "created_at": now}
        add_event(db, ticket["id"], actor, "review", now, {"run_id": run_id, "decision": data.decision})
        remember(db, actor, operation, key, data.model_dump(), response)
        return response


@app.get("/api/v1/evidence")
def get_evidence(q: str = Query("", max_length=180), kind: str = "", actor=Depends(auth)):
    with connection() as db:
        return [dict(row) for row in db.execute(
            """SELECT document_id, version, title, kind, service, environment, available_at, source FROM evidence
               WHERE revoked = 0 AND min_tier <= ? AND retired_at IS NULL
               AND (? = '' OR kind = ?) AND (instr(lower(title), lower(?)) > 0 OR ? = '')
               AND available_at <= ? ORDER BY available_at DESC, document_id LIMIT 100""",
            (actor["tier"], kind, kind, q, q, stamp(utc_now())),
        )]


@app.get("/api/v1/evidence/{document_id}/versions/{version}")
def evidence_version(document_id: str, version: int, actor=Depends(auth)):
    with connection() as db:
        row = db.execute(
            """SELECT * FROM evidence WHERE document_id = ? AND version = ?
               AND revoked = 0 AND min_tier <= ? AND available_at <= ?""",
            (document_id, version, actor["tier"], stamp(utc_now())),
        ).fetchone()
        if not row:
            error(404, "Evidence version not found")
        return dict(row)


@app.post("/api/v1/evidence/imports", status_code=201)
def import_evidence(data: Document, actor=Depends(auth)):
    require_admin(actor)
    content = sanitize(data.content)
    if not content:
        error(422, "Evidence content is empty")
    now = stamp(utc_now())
    try:
        occurred = stamp(parse_time(data.occurred_at))
    except ValueError:
        error(422, "Enter a valid timestamp with a UTC offset")
    if occurred > now:
        error(422, "Evidence event time must not be in the future")
    values = (sanitize(data.title), data.kind, data.service, data.environment, occurred, data.min_tier,
              sanitize(data.source), data.outage, content, digest(content))
    with connection(write=True) as db:
        old = db.execute(
            """SELECT title, kind, service, environment, occurred_at, min_tier, source, outage, content, digest
               FROM evidence WHERE document_id = ? AND version = ?""", (data.document_id, data.version)
        ).fetchone()
        if old:
            if tuple(old) != values:
                error(409, "This evidence version already exists with different content")
        else:
            latest = db.execute("SELECT max(version) FROM evidence WHERE document_id = ?", (data.document_id,)).fetchone()[0]
            if latest is not None and data.version <= latest:
                error(409, "Evidence versions must increase")
            db.execute("UPDATE evidence SET retired_at = ? WHERE document_id = ? AND retired_at IS NULL",
                       (now, data.document_id))
            db.execute(
                """INSERT INTO evidence(document_id, version, available_at, title, kind, service, environment,
                   occurred_at, min_tier, source, outage, content, digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (data.document_id, data.version, now, *values),
            )
    return {"document_id": data.document_id, "version": data.version}


@app.delete("/api/v1/evidence/{document_id}/versions/{version}")
def revoke_evidence(document_id: str, version: int, actor=Depends(auth)):
    require_admin(actor)
    with connection(write=True) as db:
        if not db.execute("UPDATE evidence SET revoked = 1 WHERE document_id = ? AND version = ?",
                          (document_id, version)).rowcount:
            error(404, "Evidence version not found")
    return {"revoked": True}


@app.get("/api/v1/jobs/{job_id}")
def get_job(job_id: int, actor=Depends(auth)):
    with connection() as db:
        job = db.execute("SELECT id, kind, state, attempts, error FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            error(404, "Job not found")
        return dict(job)


@app.post("/api/v1/jobs/{job_id}/retry")
def retry_job(job_id: int, actor=Depends(auth)):
    require_admin(actor)
    with connection(write=True) as db:
        job = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            error(404, "Job not found")
        if job["state"] != "failed":
            error(409, "Only failed jobs can be retried")
        if job["kind"] == "rca":
            run = rca_row(db, job["ticket_id"], job["target"])
            current = db.execute("SELECT version FROM tickets WHERE id = ?", (job["ticket_id"],)).fetchone()
            if run["ticket_version"] != current["version"]:
                error(409, "Start a fresh analysis for the current revision")
            db.execute("UPDATE rca_runs SET state = 'queued', result = NULL WHERE id = ?", (job["target"],))
        else:
            db.execute("UPDATE risk SET state = 'pending' WHERE ticket_id = ?", (job["ticket_id"],))
        db.execute("UPDATE jobs SET state = 'queued', attempts = 0, next_at = ?, error = NULL WHERE id = ?",
                   (stamp(utc_now()), job_id))
    return {"state": "queued"}


WEB_DIST = ROOT / "web" / "dist"
if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=WEB_DIST, html=True), name="web")
