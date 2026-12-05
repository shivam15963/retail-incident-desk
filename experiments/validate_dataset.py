import hashlib
import json
from collections import Counter, defaultdict

from backend.dataset import DATA_DIR, PHASES
from backend.domain import HORIZON, label_incident, parse_time


def read_rows(name):
    with (DATA_DIR / name).open(encoding="utf-8") as stream:
        return list(map(json.loads, stream))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate():
    manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    for name, expected in manifest["sha256"].items():
        actual = hashlib.sha256((DATA_DIR / name).read_bytes()).hexdigest()
        require(actual == expected, f"Checksum mismatch for {name}")
    cases = read_rows("tickets.jsonl")
    ids = {case["id"] for case in cases}
    require(len(ids) == len(cases) == manifest["count"], "Missing or duplicate tickets")
    histories = defaultdict(list)
    for event in read_rows("events.jsonl"):
        require(event["ticket_id"] in ids, "Unlinked event")
        require(parse_time(event["occurred_at"]) <= parse_time(event["available_at"]), "Event visible before occurrence")
        histories[event["ticket_id"]].append(event)
    outages, split_times, split_counts = defaultdict(set), defaultdict(list), defaultdict(Counter)
    training_summaries, test_summaries, test_causes = set(), set(), set()
    for case in cases:
        case_events = histories[case["id"]]
        start = parse_time(case["snapshot"]["created_at"])
        observed = parse_time(case["observed_until"])
        require(all(start <= parse_time(event["occurred_at"]) <= observed for event in case_events),
                "Event outside observed history")
        require(case_events == sorted(case_events, key=lambda event: event["occurred_at"]), "Unsorted history")
        require(case["label"] == label_incident(case["snapshot"], case_events, case["observed_until"]),
                f"Label mismatch for {case['id']}")
        split_times[case["split"]].append(start)
        split_counts[case["split"]][str(case["label"])] += 1
        outages[case["outage"]].add(case["split"])
        if case["split"] == "test":
            test_summaries.add(case["snapshot"]["summary"])
            test_causes.add(case.get("scenario"))
        else:
            training_summaries.add(case["snapshot"]["summary"])
            require(case.get("scenario") not in manifest.get("held_out_causes", []), "Holdout cause leaked")
    if manifest["generator"] >= 2:
        require(not training_summaries & test_summaries, "An intake summary template spans test and development")
        require(set(manifest["held_out_causes"]) <= test_causes, "Missing expected holdout causes")
    require(all(len(splits) == 1 for splits in outages.values()), "An outage spans multiple splits")
    for first, second in zip(PHASES, PHASES[1:]):
        require(max(split_times[first]) + HORIZON < min(split_times[second]),
                f"Label windows overlap {first} and {second}")
    normalized_counts = {phase: {label: split_counts[phase][label] for label in ("0", "1", "None")}
                         for phase in PHASES}
    require(normalized_counts == manifest["splits"], "Split counts differ from manifest")
    for name in ("changes.jsonl", "evidence.jsonl"):
        for item in read_rows(name):
            require(parse_time(item["occurred_at"]) <= parse_time(item["available_at"]),
                    f"Future availability leak in {name}")
            if outage := item.get("outage"):
                require(outage in outages, f"Unlinked outage in {name}")
    return {"tickets": len(cases), "outages": len(outages), "splits": manifest["splits"]}


if __name__ == "__main__":
    print(json.dumps(validate(), indent=2))
