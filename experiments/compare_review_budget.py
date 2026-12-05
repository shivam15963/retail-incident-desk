import argparse
import hashlib
import json
from pathlib import Path

from backend.dataset import write_json
from backend.learning import calibrated_probability, read_bundle
from backend.store import RUNTIME


BUDGETS = (0.10, 0.20, 0.25, 0.35)


def review_order(rows, scores):
    return sorted(range(len(rows)), key=lambda index: (-scores[index], rows[index]["id"]))


def review_metrics(rows, ranked, capacity, actual_positives):
    caught = sum(rows[index]["label"] for index in ranked[:capacity])
    return {"flags": capacity, "escalations_caught": caught, "escalations_missed": actual_positives - caught,
            "precision": caught / capacity, "recall": caught / actual_positives}


def compare(dataset, baseline, candidate):
    manifest = json.loads(dataset.with_name("manifest.json").read_text(encoding="utf-8"))
    data = dataset.read_bytes()
    checksum = hashlib.sha256(data).hexdigest()
    if manifest["sha256"][dataset.name] != checksum:
        raise ValueError("Evaluation dataset checksum mismatch")
    rows = [row for row in map(json.loads, data.splitlines()) if row["split"] == "test" and row["label"] is not None]
    actual_positives = sum(row["label"] for row in rows)
    if len(rows) < 10 or not 0 < actual_positives < len(rows):
        raise ValueError("The labeled test set is too small or missing an outcome class")
    models = {}
    rankings = {}
    for name, path in (("incumbent", baseline), ("candidate", candidate)):
        bundle, metadata = read_bundle(path)
        models[name] = {"name": metadata["selection"], "sha256": metadata["sha256"]}
        rankings[name] = review_order(rows, calibrated_probability(bundle, rows))
    points = {}
    for budget in BUDGETS:
        capacity = int(len(rows) * budget)
        points[str(budget)] = {key: review_metrics(rows, order, capacity, actual_positives)
                              for key, order in rankings.items()}
    return {"method": "Offline top-ranked review queue at fixed equal capacity. Score ties use ticket ID.",
            "dataset_sha256": checksum, "test_count": len(rows), "test_positives": actual_positives,
            "models": models, "review_budgets": points}


def main():
    expanded = RUNTIME / "expanded"
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=expanded / "dataset" / "tickets.jsonl")
    parser.add_argument("--incumbent", type=Path, default=RUNTIME / "artifacts" / "risk.joblib")
    parser.add_argument("--candidate", type=Path, default=expanded / "artifacts" / "risk.joblib")
    parser.add_argument("--output", type=Path, default=expanded / "artifacts" / "review-budget-comparison.json")
    args = parser.parse_args()
    result = compare(args.dataset, args.incumbent, args.candidate)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
