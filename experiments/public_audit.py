import argparse
import csv
import hashlib
import io
from collections import defaultdict
from datetime import datetime, timedelta
from urllib.request import urlretrieve
from zipfile import ZipFile

from backend.dataset import write_json
from backend.store import RUNTIME


URL = "https://archive.ics.uci.edu/static/public/498/incident+management+process+enriched+event+log.zip"
DOI = "10.24432/C57S4H"


def timestamp(value):
    return datetime.strptime(value, "%d/%m/%Y %H:%M") if value and value != "?" else None


def audit(archive_path):
    grouped = defaultdict(list)
    with ZipFile(archive_path) as archive:
        table = next(name for name in archive.namelist() if name.lower().endswith(".csv"))
        with archive.open(table) as binary:
            for row in csv.DictReader(io.TextIOWrapper(binary, encoding="utf-8-sig")):
                grouped[row["number"]].append(row)
    report = {"citation": "Amaral, Fantinato, and Peres (2018), UCI Machine Learning Repository",
              "doi": DOI, "license": "CC BY 4.0",
              "sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
              "incidents": len(grouped), "events": sum(map(len, grouped.values())),
              "target": "Observed assignment-group change after audit creation and within 24 hours",
              "retail_escalation_target": False}
    parsed = []
    for rows in grouped.values():
        initial = [row for row in rows if row["sys_mod_count"] == "0"]
        if len(initial) != 1:
            continue
        first = initial[0]
        created = timestamp(first["sys_created_at"])
        first_seen = timestamp(first["sys_updated_at"])
        if created is None or first_seen != created or first["assignment_group"] in ("", "?"):
            continue
        observed = [(timestamp(row["sys_updated_at"]), row["assignment_group"]) for row in rows]
        if any(event is None for event, _ in observed):
            continue
        cutoff = created + timedelta(hours=24)
        later = [(event, group) for event, group in observed if created < event <= cutoff]
        if any(event == created and group != first["assignment_group"] for event, group in observed):
            continue
        known_change = any(group not in ("", "?", first["assignment_group"]) for _, group in later)
        if not known_change and (max(event for event, _ in observed) < cutoff or any(
            group in ("", "?") for _, group in later
        )):
            continue
        features = {key: first[key] for key in ("contact_type", "category", "subcategory", "impact", "urgency", "priority")}
        features["hour"] = created.hour
        parsed.append((created, features, int(known_change)))
    report["eligible"] = len(parsed)
    report["positive"] = sum(row[2] for row in parsed)
    parsed.sort(key=lambda row: row[0])
    if len(parsed) < 100 or len({row[2] for row in parsed}) < 2:
        return report | {"status": "omitted", "reason": "Too few eligible examples after chronology audit"}
    boundary = parsed[int(len(parsed) * 0.8)][0]
    train = [row for row in parsed if row[0] + timedelta(hours=24) < boundary]
    test = [row for row in parsed if row[0] >= boundary]
    if len({row[2] for row in train}) < 2 or len({row[2] for row in test}) < 2:
        return report | {"status": "omitted", "reason": "Both temporal splits require both outcomes"}

    from sklearn.feature_extraction import DictVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, roc_auc_score

    vectorizer = DictVectorizer()
    x_train = vectorizer.fit_transform([row[1] for row in train])
    model = LogisticRegression(max_iter=300).fit(x_train, [row[2] for row in train])
    test_y = [row[2] for row in test]
    test_p = model.predict_proba(vectorizer.transform([row[1] for row in test]))[:, 1]
    return report | {"status": "evaluated", "train_count": len(train), "test_count": len(test),
                     "test_prevalence": sum(test_y) / len(test_y),
                     "test_average_precision": float(average_precision_score(test_y, test_p)),
                     "test_roc_auc": float(roc_auc_score(test_y, test_p)),
                     "limitation": "Filtered audit histories and reassignment proxy. Tier assignment is unavailable."}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    output = RUNTIME / "public"
    output.mkdir(parents=True, exist_ok=True)
    archive = output / "uci-498.zip"
    if args.download:
        urlretrieve(URL, archive)
    report = audit(archive)
    write_json(output / "audit.json", report)
    print(report)
