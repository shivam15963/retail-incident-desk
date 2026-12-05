import argparse
import logging
import secrets
import threading
import time
from datetime import timedelta

from .domain import stamp, utc_now
from .store import connection, encode, initialize
from .ticket_source import LocalTicketSource


LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 45
MAX_ATTEMPTS = 3


def claim():
    token = secrets.token_hex(24)
    now = utc_now()
    with connection(write=True) as db:
        while True:
            row = db.execute(
                """SELECT * FROM jobs WHERE (state = 'queued' AND next_at <= ?) OR
                   (state = 'running' AND lease_until <= ?) ORDER BY id LIMIT 1""",
                (stamp(now), stamp(now)),
            ).fetchone()
            if row is None:
                return None
            if row["attempts"] >= MAX_ATTEMPTS:
                fail(db, row, "lease_attempts_exhausted", terminal=True)
                continue
            db.execute(
                """UPDATE jobs SET state = 'running', attempts = attempts + 1, lease_token = ?,
                   lease_until = ?, error = NULL WHERE id = ?""",
                (token, stamp(now + timedelta(seconds=LEASE_SECONDS)), row["id"]),
            )
            return dict(row) | {"lease_token": token, "attempts": row["attempts"] + 1}


def renew(job, stop):
    while not stop.wait(LEASE_SECONDS / 3):
        now = utc_now()
        with connection(write=True) as db:
            updated = db.execute(
                """UPDATE jobs SET lease_until = ? WHERE id = ? AND lease_token = ?
                   AND state = 'running' AND lease_until > ?""",
                (stamp(now + timedelta(seconds=LEASE_SECONDS)), job["id"], job["lease_token"], stamp(now)),
            ).rowcount
        if not updated:
            return


def fail(db, job, code, terminal=False):
    state = "failed" if terminal else "queued"
    db.execute(
        "UPDATE jobs SET state = ?, next_at = ?, lease_until = NULL, lease_token = NULL, error = ? WHERE id = ?",
        (state, stamp(utc_now() + timedelta(seconds=2 ** job["attempts"])), code, job["id"]),
    )
    if terminal and job["kind"] == "risk":
        db.execute("UPDATE risk SET state = 'unavailable', payload = ? WHERE ticket_id = ?",
                   (encode({"error": code, "job_id": job["id"]}), job["ticket_id"]))
    if terminal and job["kind"] == "rca":
        db.execute("UPDATE rca_runs SET state = 'failed', result = ? WHERE id = ?",
                   (encode({"error": code, "job_id": job["id"]}), job["target"]))


def process(job):
    if job["kind"] == "risk":
        from .learning import score

        with connection() as db:
            snapshot = LocalTicketSource(db).intake(job["ticket_id"])
        return "ready", score(snapshot)

    from .retrieval import analyze, eligible_documents

    with connection() as db:
        run = db.execute("SELECT * FROM rca_runs WHERE id = ?", (job["target"],)).fetchone()
        ticket = LocalTicketSource(db).current(job["ticket_id"])
        actor = db.execute("SELECT * FROM users WHERE id = ? AND active = 1", (run["actor"],)).fetchone()
        if not actor:
            return "failed", {"error": "requesting_actor_inactive"}
        if ticket["version"] != run["ticket_version"]:
            return "failed", {"error": "ticket_revision_changed"}
        documents = eligible_documents(db, ticket, actor, run["cutoff"])
    return analyze(ticket, documents)


def settle(job, state, result, failure):
    with connection(write=True) as db:
        if not db.execute(
            "SELECT 1 FROM jobs WHERE id = ? AND lease_token = ? AND state = 'running' AND lease_until > ?",
            (job["id"], job["lease_token"], stamp(utc_now())),
        ).fetchone():
            return
        if failure:
            fail(db, job, type(failure).__name__, terminal=job["attempts"] >= MAX_ATTEMPTS)
            return
        if job["kind"] == "risk":
            db.execute("UPDATE risk SET state = ?, probability = ?, band = ?, payload = ? WHERE ticket_id = ?",
                       (state, result["probability"], result["band"], encode(result), job["ticket_id"]))
        else:
            db.execute("UPDATE rca_runs SET state = ?, result = ? WHERE id = ?", (state, encode(result), job["target"]))
        db.execute("UPDATE jobs SET state = ?, lease_until = NULL, lease_token = NULL, error = ? WHERE id = ?",
                   ("failed" if state == "failed" else "done", result.get("error"), job["id"]))


def run_one():
    job = claim()
    if not job:
        return False
    stop = threading.Event()
    heartbeat = threading.Thread(target=renew, args=(job, stop), daemon=True)
    heartbeat.start()
    start = time.monotonic()
    try:
        state, result = process(job)
    except Exception as failure:
        LOGGER.error("job_failed id=%s stage=%s type=%s", job["id"], job["kind"], type(failure).__name__)
        settle(job, None, None, failure)
    else:
        settle(job, state, result, None)
        LOGGER.info("job_processed id=%s stage=%s state=%s elapsed_ms=%s", job["id"], job["kind"], state,
                    round((time.monotonic() - start) * 1000))
    finally:
        stop.set()
        heartbeat.join()
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    initialize()
    if args.once:
        while run_one():
            pass
        return
    while True:
        if not run_one():
            time.sleep(0.8)


if __name__ == "__main__":
    main()
