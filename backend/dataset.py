import argparse
import hashlib
import math
import random
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from .domain import label_incident, priority, stamp
from .scenarios import HELD_OUT_CAUSES, SCENARIOS, evidence_records
from .store import RUNTIME, encode


DATA_DIR = RUNTIME / "dataset"
ANCHOR = datetime(2025, 1, 1, tzinfo=timezone.utc)
PHASES = ("train", "tune", "calibrate", "threshold", "test")
CALIBRATION_LAYOUT = (0.55, 0.12, 0.10, 0.08, 0.15)
DEFAULT_COUNT = 12000
TRAIN_SCENARIOS = tuple(case for case in SCENARIOS if case.cause not in HELD_OUT_CAUSES)
TEST_ONLY_SCENARIOS = tuple(case for case in SCENARIOS if case.cause in HELD_OUT_CAUSES)


def write_json(path, payload):
    path.write_text(encode(payload) + "\n", encoding="utf-8")


def write_jsonl(path, rows):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(encode(row) + "\n")


def generate(count=DEFAULT_COUNT, seed=630):
    rng = random.Random(seed)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tickets, events, changes, documents = [], [], [], []
    history = defaultdict(deque)
    change_history = defaultdict(deque)
    groups = math.ceil(count / 3)
    phase_limits = [round(groups * sum(CALIBRATION_LAYOUT[:i])) for i in range(1, 6)]
    now = ANCHOR
    for group_idx in range(groups):
        phase = PHASES[next(index for index, limit in enumerate(phase_limits) if group_idx < limit)]
        phase_start = group_idx in phase_limits[:-1]
        sale_period = group_idx % 96 < 16
        gap = rng.uniform(0.02, 0.28) if sale_period else rng.uniform(0.15, 3)
        now += timedelta(hours=30 if phase_start else gap)
        choices = SCENARIOS if phase == "test" else TRAIN_SCENARIOS
        test_position = group_idx - phase_limits[-2]
        scenario = (TEST_ONLY_SCENARIOS[test_position]
                    if phase == "test" and test_position < len(TEST_ONLY_SCENARIOS) else rng.choice(choices))
        outage = f"OUT-{group_idx:05}"
        load = rng.uniform(0.65, 1) if sale_period else rng.random()
        degraded = rng.random() < load * 0.38
        environment = "production" if rng.random() < 0.90 else "staging"
        key = (scenario.service, environment)
        if rng.random() < (0.48 if degraded else 0.12):
            occurred = now - timedelta(minutes=rng.uniform(5, 70))
            available = now + timedelta(minutes=25) if rng.random() < 0.18 else now - timedelta(minutes=1)
            change_history[key].append((occurred, available))
            changes.append({"id": f"CHG-{group_idx}", "outage": outage, "service": scenario.service,
                            "environment": environment, "occurred_at": stamp(occurred),
                            "available_at": stamp(available), "description": "Service configuration rollout"})
        for position in range(min(3, count - len(tickets))):
            created = now + timedelta(seconds=position)
            cutoff = created - timedelta(hours=24)
            while history[key] and history[key][0] < cutoff:
                history[key].popleft()
            change_history[key] = deque(pair for pair in change_history[key] if pair[0] >= cutoff)
            visible = sum(occurred <= created and available <= created for occurred, available in change_history[key])
            impact = rng.choices((1, 2, 3), (0.22 + 0.21 * load, 0.29, 0.49 - 0.21 * load))[0]
            urgency = rng.choices((1, 2, 3), (0.20 + 0.22 * load, 0.35, 0.45 - 0.22 * load))[0]
            logs = rng.choice((f"{scenario.code}. {scenario.signal}.", scenario.code, scenario.signal))
            if rng.random() >= (0.70 if degraded else 0.36):
                logs = ""
            summary = scenario.paraphrase if phase == "test" else scenario.symptom
            descriptions = ("First-line support flagged this.", "A report came in through the service desk.",
                            "An operator noticed it during routine checks.") if phase == "test" else (
                "Reported by support.", "Observed on the customer journey.",
                "Monitoring opened this ticket.", "The operator requests an initial review.")
            description = rng.choice(descriptions)
            ticket_id = f"SYN-{len(tickets) + 1:05}"
            start_tier = 2 if rng.random() < 0.04 else 1
            snapshot = {"summary": summary, "description": description, "logs": logs, "service": key[0],
                        "environment": key[1], "created_at": stamp(created), "tier": start_tier,
                        "impact": impact, "urgency": urgency, "priority": priority(impact, urgency),
                        "recent_incidents": len(history[key]), "visible_changes": visible, "schema_version": 1}
            history[key].append(created)
            odds = -3.65 + 0.79 * (3 - impact) + 0.65 * (3 - urgency)
            odds += 0.56 * bool(visible) + 0.31 * bool(logs) + 0.42 * degraded + 0.45 * load
            odds += 0.27 * (sale_period and impact <= 2)
            odds += 0.21 * (scenario.service in ("checkout", "payments")) - 0.50 * (environment == "staging")
            p = 1 / (1 + math.exp(-odds))
            this_events = []
            if rng.random() < 0.15:
                this_events.append({"kind": "assign", "occurred_at": stamp(created + timedelta(minutes=3))})
            if start_tier == 1 and rng.random() < p:
                this_events.append({"kind": "escalate", "from_tier": 1, "to_tier": rng.choice((2, 2, 3)),
                                    "occurred_at": stamp(created + timedelta(minutes=rng.uniform(10, 1480)))})
            resolve_time = created + timedelta(minutes=rng.uniform(25, 800))
            if this_events:
                resolve_time = max(resolve_time, max(
                    datetime.fromisoformat(event["occurred_at"]) for event in this_events
                ) + timedelta(minutes=5))
            this_events.append({"kind": "resolve", "occurred_at": stamp(resolve_time)})
            this_events.sort(key=lambda event: event["occurred_at"])
            observed_until = stamp(created + timedelta(hours=12 if rng.random() < 0.025 else 40))
            this_events = [event | {"ticket_id": ticket_id, "available_at": event["occurred_at"]}
                           for event in this_events if event["occurred_at"] <= observed_until]
            events.extend(this_events)
            tickets.append({"id": ticket_id, "outage": outage, "split": phase, "snapshot": snapshot,
                            "scenario": scenario.cause, "sale_period": sale_period,
                            "observed_until": observed_until,
                            "label": label_incident(snapshot, this_events, observed_until)})
            if phase != "test" and position == 0 and group_idx % 9 == 0:
                documents.append({"document_id": f"CASE-{ticket_id}", "version": 1, "kind": "incident",
                                  "title": f"Resolved {scenario.service} incident", "outage": outage,
                                  "service": key[0], "environment": key[1], "occurred_at": stamp(resolve_time),
                                  "available_at": stamp(resolve_time + timedelta(minutes=10)), "min_tier": 1,
                                  "source": "Synthetic retail history", "content": (
                                      f"{summary}. {scenario.code}. {scenario.signal}. Confirmed cause in this "
                                      f"historical incident: {scenario.cause}. Diagnostic check: {scenario.check}.")})
        now += timedelta(seconds=3)
    documents += evidence_records(stamp(ANCHOR - timedelta(days=10)), stamp(ANCHOR - timedelta(days=5)))
    outputs = {"tickets.jsonl": tickets, "events.jsonl": events, "changes.jsonl": changes,
               "evidence.jsonl": documents}
    for name, entries in outputs.items():
        write_jsonl(DATA_DIR / name, entries)
    write_json(DATA_DIR / "manifest.json", {
        "generator": 2, "seed": seed, "count": count, "anchor": stamp(ANCHOR),
        "target": "L1 to L2/L3 in (created_at, created_at + 24h]",
        "data_origin": "synthetic",
        "held_out_causes": sorted(HELD_OUT_CAUSES),
        "scenario_count": len(SCENARIOS),
        "splits": {phase: {str(label): sum(row["split"] == phase and row["label"] == label for row in tickets)
                           for label in (0, 1, None)} for phase in PHASES},
        "sha256": {name: hashlib.sha256((DATA_DIR / name).read_bytes()).hexdigest() for name in outputs},
    })
    return DATA_DIR


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=DEFAULT_COUNT)
    parser.add_argument("--seed", type=int, default=630)
    args = parser.parse_args()
    if args.count < 150:
        parser.error("--count must be at least 150")
    print(generate(args.count, args.seed))
