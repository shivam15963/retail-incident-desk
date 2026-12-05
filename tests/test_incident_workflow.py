from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from backend import store, worker
from backend.api import app
from backend.bootstrap import seed_evidence
from backend.domain import label_incident, stamp


BASE = "/api/v1"
PASSWORD = "integration-test-only"
CASE = {"summary": "Checkout times out after the customer submits the cart", "service": "checkout",
        "logs": "HTTP 504. Checkout pool wait rises while payment provider response times remain normal.",
        "impact": 1, "urgency": 1}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "RUNTIME", tmp_path)
    monkeypatch.setattr(store, "DATABASE", tmp_path / "desk.sqlite3")
    monkeypatch.setenv("INCIDENT_DEMO_PASSWORD", PASSWORD)
    with TestClient(app) as client:
        yield client


def sign_in(client, username="analyst"):
    response = client.post(BASE + "/sessions", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200
    return {"X-CSRF-Token": response.json()["csrf"]}


def create(client, form=None, key="test-create"):
    headers = sign_in(client)
    response = client.post(BASE + "/tickets", json=form or CASE, headers=headers | {"Idempotency-Key": key})
    assert response.status_code == 201, response.text
    return response.json(), headers


def test_ticket_idempotency_revision_and_sla(desk):
    assert desk.get(BASE + "/tickets").status_code == 401
    ticket, headers = create(desk)
    twice = desk.post(BASE + "/tickets", json=CASE, headers=headers | {"Idempotency-Key": "test-create"})
    assert twice.json() == ticket
    assert desk.post(BASE + "/tickets", json=CASE | {"summary": "Another"},
                     headers=headers | {"Idempotency-Key": "test-create"}).status_code == 409
    assert desk.post(BASE + "/tickets", json=CASE, headers={"Idempotency-Key": "blocked"}).status_code == 403
    path = f'{BASE}/tickets/{ticket["key"]}/events'
    for version, kind, options in [(1, "start", {}), (2, "escalate", {"tier": 2, "note": "Needs specialist"}),
                                   (3, "resolve", {"note": "Capacity recovered"}), (4, "close", {}),
                                   (5, "reopen", {"note": "New reports"})]:
        if version == 3:
            assert desk.post(path, json={"version": 3, "kind": kind} | options, headers=headers).status_code == 403
            headers = sign_in(desk, "specialist")
        updated = desk.post(path, json={"version": version, "kind": kind} | options, headers=headers)
        assert updated.status_code == 200, updated.text
    current = updated.json()
    assert current["sla_state"] == "met" and current["deadline"] == ticket["deadline"]
    assert current["first_resolved_at"] is not None
    assert desk.post(path, json={"version": 3, "kind": "comment", "note": "stale"}, headers=headers).status_code == 409
    entries = desk.get(path).json()["items"]
    assert [entry["kind"] for entry in entries] == ["created", "start", "escalate", "resolve", "close", "reopen"]


def test_lease_fencing(desk):
    ticket, _ = create(desk)
    original = worker.claim()
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET lease_until = '2000-01-01' WHERE id = ?", (original["id"],))
    successor = worker.claim()
    assert successor["lease_token"] != original["lease_token"]
    worker.settle(original, "ready", {"probability": 0.99, "band": "high"}, None)
    worker.settle(successor, "ready", {"probability": 0.21, "band": "low"}, None)
    assert desk.get(f'{BASE}/tickets/{ticket["key"]}/risk').json()["probability"] == 0.21


def test_rca_review_and_revocation(desk, monkeypatch):
    from backend import learning, retrieval

    monkeypatch.setattr(learning, "score", lambda snapshot: {"probability": 0.56, "band": "high"})
    monkeypatch.setattr(retrieval, "embedding", lambda text: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(retrieval, "synthesize", lambda query, candidates, sources: candidates)
    seed_evidence()
    ticket, headers = create(desk)
    assert worker.run_one()
    prefix = f'{BASE}/tickets/{ticket["key"]}'
    assert desk.get(prefix + "/risk").json()["state"] == "ready"
    request = desk.post(prefix + "/rca-runs", json={"version": 1}, headers=headers | {"Idempotency-Key": "run"})
    assert request.status_code == 202
    assert worker.run_one()
    run_path = prefix + "/rca-runs/" + str(request.json()["id"])
    run = desk.get(run_path).json()
    assert run["state"] == "ready", run
    citation = run["result"]["sources"][0]
    source = f'{BASE}/evidence/{citation["document_id"]}/versions/{citation["version"]}'
    content = desk.get(source).json()["content"]
    assert content[citation["start"]:citation["end"]] == citation["excerpt"]
    path = run_path + "/reviews"
    review = desk.post(path, json={"version": 1, "decision": "accept"},
                       headers=headers | {"Idempotency-Key": "review"})
    assert review.status_code == 200
    assert desk.get(prefix).json()["status"] == "Open"
    assert desk.post(path, json={"version": 1, "decision": "accept"},
                     headers=headers | {"Idempotency-Key": "duplicate"}).status_code == 409
    admin = sign_in(desk, "admin")
    assert desk.delete(source, headers=admin).status_code == 200
    assert desk.get(source).status_code == 404
    assert desk.get(run_path).json()["state"] == "evidence_unavailable"


def test_label_boundaries():
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    row = {"tier": 1, "created_at": stamp(start)}
    cutoff = stamp(start + timedelta(hours=24))
    at_cutoff = {"kind": "escalate", "from_tier": 1, "to_tier": 3, "occurred_at": cutoff}
    assert label_incident(row, [at_cutoff], cutoff) == 1
    assert label_incident(row, [at_cutoff | {"kind": "assign"}], cutoff) == 0
    assert label_incident(row, [at_cutoff | {"occurred_at": stamp(start)}], cutoff) is None
    assert label_incident(row, [], stamp(start + timedelta(hours=23))) is None
    assert label_incident(row | {"tier": 2}, [at_cutoff], cutoff) is None


def test_timed_out_rca_preserves_sources_and_releases_queue(desk, monkeypatch):
    from backend import learning, retrieval

    def timed_out(*args):
        raise TimeoutError("fixture")

    monkeypatch.setattr(learning, "score", lambda snapshot: {"probability": 0.56, "band": "high"})
    monkeypatch.setattr(retrieval, "embedding", lambda text: (_ for _ in ()).throw(FileNotFoundError()))
    monkeypatch.setattr(retrieval, "synthesize", timed_out)
    seed_evidence()
    ticket, headers = create(desk)
    assert worker.run_one()
    prefix = f'{BASE}/tickets/{ticket["key"]}'
    response = desk.post(prefix + "/rca-runs", json={"version": 1}, headers=headers | {"Idempotency-Key": "timeout"})
    assert response.status_code == 202
    second, _ = create(desk, key="after-timeout")
    assert worker.run_one()
    run = desk.get(prefix + "/rca-runs/" + str(response.json()["id"])).json()
    assert run["state"] == "evidence_only"
    assert run["result"]["generation_status"] == "timeout"
    assert run["result"]["sources"] and run["result"]["hypotheses"]
    assert worker.run_one()
    assert desk.get(f'{BASE}/tickets/{second["key"]}/risk').json()["state"] == "ready"
