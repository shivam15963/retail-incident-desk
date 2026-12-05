import hashlib
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SUPPORT_CONFIG = ROOT / "config" / "support.json"
RUNTIME = Path(os.environ.get("INCIDENT_RUNTIME", ROOT / "runtime"))
DATABASE = Path(os.environ.get("INCIDENT_DATABASE", RUNTIME / "incidents.sqlite3"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, role TEXT NOT NULL,
    tier INTEGER NOT NULL, password_hash TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
    csrf TEXT NOT NULL, expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT UNIQUE, version INTEGER NOT NULL DEFAULT 1,
    summary TEXT NOT NULL, description TEXT NOT NULL, logs TEXT NOT NULL,
    service TEXT NOT NULL, environment TEXT NOT NULL, impact INTEGER NOT NULL,
    urgency INTEGER NOT NULL, priority TEXT NOT NULL, tier INTEGER NOT NULL,
    assignee INTEGER REFERENCES users(id), status TEXT NOT NULL, created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL, deadline TEXT NOT NULL, first_resolved_at TEXT,
    policy_version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS tickets_created ON tickets(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS tickets_service_time ON tickets(service, environment, created_at);
CREATE TABLE IF NOT EXISTS snapshots (
    ticket_id INTEGER PRIMARY KEY REFERENCES tickets(id), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    actor INTEGER NOT NULL REFERENCES users(id), kind TEXT NOT NULL, occurred_at TEXT NOT NULL,
    available_at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_ticket ON events(ticket_id, id);
CREATE TABLE IF NOT EXISTS evidence (
    document_id TEXT NOT NULL, version INTEGER NOT NULL, title TEXT NOT NULL,
    kind TEXT NOT NULL, service TEXT NOT NULL, environment TEXT NOT NULL,
    occurred_at TEXT NOT NULL, available_at TEXT NOT NULL, retired_at TEXT,
    revoked INTEGER NOT NULL DEFAULT 0, min_tier INTEGER NOT NULL DEFAULT 1,
    source TEXT NOT NULL, outage TEXT, content TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(document_id, version)
);
CREATE INDEX IF NOT EXISTS evidence_scope ON evidence(environment, service, available_at);
CREATE TABLE IF NOT EXISTS risk (
    ticket_id INTEGER PRIMARY KEY REFERENCES tickets(id), state TEXT NOT NULL,
    probability REAL, band TEXT, payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rca_runs (
    id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    ticket_version INTEGER NOT NULL, actor INTEGER NOT NULL REFERENCES users(id),
    cutoff TEXT NOT NULL, result TEXT, state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS rca_ticket ON rca_runs(ticket_id, id DESC);
CREATE TABLE IF NOT EXISTS reviews (
    run_id INTEGER PRIMARY KEY REFERENCES rca_runs(id), actor INTEGER NOT NULL REFERENCES users(id),
    decision TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY, logical_key TEXT NOT NULL UNIQUE, kind TEXT NOT NULL,
    target INTEGER NOT NULL, ticket_id INTEGER NOT NULL REFERENCES tickets(id),
    state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_at TEXT NOT NULL,
    lease_token TEXT, lease_until TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS jobs_schedule ON jobs(state, next_at, id);
CREATE TABLE IF NOT EXISTS idempotency (
    actor INTEGER NOT NULL, operation TEXT NOT NULL, key TEXT NOT NULL,
    digest TEXT NOT NULL, response TEXT NOT NULL, PRIMARY KEY(actor, operation, key)
);
"""


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def connection(write=False):
    db = sqlite3.connect(DATABASE, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        if write:
            db.commit()
    except BaseException:
        if write:
            db.rollback()
        raise
    finally:
        db.close()


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    hashed = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1)
    return f"{salt}:{hashed.hex()}"


def demo_accounts():
    return json.loads(SUPPORT_CONFIG.read_text(encoding="utf-8"))["accounts"]


def initialize():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with connection() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)
        db.execute("PRAGMA user_version = 1")
        demo_password = os.environ.get("INCIDENT_DEMO_PASSWORD")
        if demo_password:
            for username, account in demo_accounts().items():
                db.execute(
                    "INSERT OR IGNORE INTO users(username, role, tier, password_hash) VALUES (?, ?, ?, ?)",
                    (username, account["role"], account["tier"], hash_password(demo_password)),
                )
