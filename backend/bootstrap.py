import argparse
import getpass
import json
import os
from datetime import timedelta

from .dataset import DATA_DIR
from .domain import stamp, utc_now
from .scenarios import SCENARIOS, evidence_records
from .store import connection, demo_accounts, digest, initialize


def seed_evidence():
    now = utc_now()
    rows = evidence_records(stamp(now - timedelta(days=14)), stamp(now - timedelta(days=7)))
    history_file = DATA_DIR / "evidence.jsonl"
    if history_file.is_file():
        with history_file.open(encoding="utf-8") as stream:
            rows.extend(row for row in map(json.loads, stream) if row["document_id"].startswith("CASE-"))
    first = SCENARIOS[0]
    rows += [
        {"document_id": "CHG-LIVE-01", "version": 1, "kind": "change", "title": "Checkout traffic ramp",
         "service": "checkout", "environment": "production", "min_tier": 1, "source": "Synthetic deployment journal",
         "occurred_at": stamp(now - timedelta(hours=2)), "available_at": stamp(now - timedelta(hours=2)),
         "content": "Checkout was ramped to higher traffic. Provider integration was unchanged."},
        {"document_id": "LOG-LIVE-01", "version": 1, "kind": "log", "title": "Checkout pool metrics",
         "service": "checkout", "environment": "production", "min_tier": 1, "source": "Synthetic service telemetry",
         "occurred_at": stamp(now - timedelta(hours=1)), "available_at": stamp(now - timedelta(hours=1)),
         "content": first.signal + "."},
    ]
    with connection(write=True) as db:
        for row in rows:
            db.execute(
                """INSERT OR IGNORE INTO evidence(document_id, version, title, kind, service, environment, occurred_at,
                   available_at, min_tier, source, outage, content, digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (row["document_id"], row["version"], row["title"], row["kind"], row["service"], row["environment"],
                 row["occurred_at"], row["available_at"], row["min_tier"], row["source"], row.get("outage"),
                 row["content"], digest(row["content"])),
            )


def seed_tickets(password):
    from fastapi.testclient import TestClient

    from .api import app

    cases = [
        {"summary": SCENARIOS[0].symptom, "description": "Customers cannot submit carts during a retail traffic ramp.",
         "logs": f"{SCENARIOS[0].code}. {SCENARIOS[0].signal}.", "service": "checkout", "impact": 1, "urgency": 1},
        {"summary": "Inventory stock check for one SKU", "description": "The operator asks for a stock reconciliation.",
         "service": "inventory", "impact": 3, "urgency": 3},
        {"summary": "Unconfirmed payment issue", "description": "No endpoint, error code, or timing information was reported.",
         "service": "payments", "impact": 2, "urgency": 2},
        {"summary": "One product photo is missing",
         "description": "The product page opens normally, but the photo for one blue backpack is blank.",
         "service": "storefront", "impact": 3, "urgency": 3},
        {"summary": "Checkout gets stuck after clicking Pay",
         "description": "Customers submit their cart, but checkout times out. The payment provider response times remain "
                        "normal while checkout waits for a connection.",
         "service": "checkout", "impact": 1, "urgency": 1},
        {"summary": "A customer says their order is late",
         "description": "One customer called about a late delivery. We have no tracking details yet.",
         "service": "orders", "impact": 3, "urgency": 3},
    ]
    analyst = next(username for username, account in demo_accounts().items() if account["role"] == "analyst")
    with TestClient(app) as client:
        session = client.post("/api/v1/sessions", json={"username": analyst, "password": password})
        session.raise_for_status()
        for index, case in enumerate(cases, 1):
            response = client.post("/api/v1/tickets", json=case, headers={
                "X-CSRF-Token": session.json()["csrf"], "Idempotency-Key": f"seed-prototype-v1-{index}",
            })
            response.raise_for_status()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tickets", action="store_true", help="Seed editable example tickets")
    args = parser.parse_args()
    password = os.environ.get("INCIDENT_DEMO_PASSWORD") or getpass.getpass("Password for local demo users: ")
    if len(password) < 10:
        parser.error("Use a password of at least 10 characters")
    os.environ["INCIDENT_DEMO_PASSWORD"] = password
    initialize()
    seed_evidence()
    if args.tickets:
        seed_tickets(password)
    print("Local users and synthetic evidence are ready.")


if __name__ == "__main__":
    main()
