import hashlib
import json
import os
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

import joblib
import numpy as np
from sklearn.calibration import calibration_curve
from sklearn.ensemble import RandomForestClassifier
from sklearn.feature_extraction import DictVectorizer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, f1_score, precision_score, recall_score, roc_auc_score
from scipy.sparse import hstack
from xgboost import XGBClassifier

from .dataset import DATA_DIR, PHASES, write_json
from .domain import SCHEMA_VERSION, SLA_MINUTES, intake_features, parse_time, stamp, utc_now
from .store import RUNTIME


BUNDLE = Path(os.environ.get("INCIDENT_RISK_ARTIFACT_DIR", RUNTIME / "artifacts")) / "risk.joblib"
MANIFEST = BUNDLE.with_suffix(".json")


def metric(y, p, threshold):
    flags = np.asarray(p) >= threshold
    return {
        "count": len(y), "positives": int(sum(y)), "average_precision": float(average_precision_score(y, p)),
        "roc_auc": float(roc_auc_score(y, p)), "brier": float(brier_score_loss(y, p)),
        "precision": float(precision_score(y, flags, zero_division=0)),
        "recall": float(recall_score(y, flags, zero_division=0)), "f1": float(f1_score(y, flags, zero_division=0)),
        "flag_rate": float(np.mean(flags)), "threshold": float(threshold),
    }


def models(ratio):
    return {
        "logistic_regression": LogisticRegression(class_weight="balanced", max_iter=400, random_state=630),
        "random_forest": RandomForestClassifier(n_estimators=100, min_samples_leaf=12,
                                                 class_weight="balanced", random_state=630, n_jobs=2),
        "xgboost": XGBClassifier(n_estimators=90, max_depth=3, min_child_weight=8, learning_rate=0.07,
                                 random_state=630, scale_pos_weight=ratio, n_jobs=2),
    }


def texts(rows):
    return [" ".join(row["snapshot"].get(key, "") for key in ("summary", "description", "logs")) for row in rows]


def fit_encoder(rows, mode):
    encoder = DictVectorizer(sparse=False)
    encoder.fit([intake_features(row["snapshot"], mode != "tabular") for row in rows])
    text_encoder = TfidfVectorizer(min_df=3, max_features=100).fit(texts(rows)) if mode == "text" else None
    return {"mode": mode, "encoder": encoder, "text_encoder": text_encoder}


def operating_point(bundle, split, budget):
    calibration = raw_probability(bundle, split["calibrate"]).reshape(-1, 1)
    bundle["calibrator"] = LogisticRegression().fit(calibration, [row["label"] for row in split["calibrate"]])
    development = calibrated_probability(bundle, split["threshold"])
    limit = int(len(development) * budget)
    return float(np.nextafter(sorted(development, reverse=True)[limit], np.inf))


def calibrated_probability(bundle, rows):
    return bundle["calibrator"].predict_proba(raw_probability(bundle, rows).reshape(-1, 1))[:, 1]


def sample_size_comparison(bundle, split, budget):
    train_rows = split["train"]
    groups = sorted({row["outage"] for row in train_rows}, key=lambda key: (hashlib.sha256(key.encode()).digest(), key))
    if len(groups) <= 660:
        return None
    smaller_groups = set(groups[:660])
    subset = [row for row in train_rows if row["outage"] in smaller_groups]
    y = np.asarray([row["label"] for row in subset])
    if len(set(y)) != 2:
        return None
    smaller = fit_encoder(subset, bundle["mode"])
    smaller["model"] = models(sum(y == 0) / sum(y == 1))[bundle["name"]]
    smaller["model"].fit(vector(smaller, subset), y)
    threshold = operating_point(smaller, split, budget)
    test_y = [row["label"] for row in split["test"]]
    return {"method": "Same model family, feature mode, development data and test cases. Smaller training set sampled by outage.",
            "subset_training_count": len(subset), "full_training_count": len(train_rows),
            "subset_test": metric(test_y, calibrated_probability(smaller, split["test"]), threshold)}


def train():
    with (DATA_DIR / "tickets.jsonl").open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream]
    split = {phase: [row for row in rows if row["split"] == phase and row["label"] is not None] for phase in PHASES}
    ys = {phase: np.asarray([row["label"] for row in group]) for phase, group in split.items()}
    if any(len(set(labels)) != 2 for labels in ys.values()):
        raise ValueError("Each split must contain both escalation outcomes")
    ratio = sum(ys["train"] == 0) / sum(ys["train"] == 1)
    validation = {}
    selected = (float("-inf"), None)
    for mode in ("tabular", "signals", "text"):
        attach_signals = mode != "tabular"
        names = ("train", "tune")
        features = {phase: [intake_features(row["snapshot"], attach_signals) for row in split[phase]] for phase in names}
        vectorizer = DictVectorizer(sparse=False)
        x = {"train": vectorizer.fit_transform(features["train"]), "tune": vectorizer.transform(features["tune"])}
        text_vectorizer = None
        if mode == "text":
            text_vectorizer = TfidfVectorizer(min_df=3, max_features=100)
            x["train"] = hstack((x["train"], text_vectorizer.fit_transform(texts(split["train"])))).toarray()
            x["tune"] = hstack((x["tune"], text_vectorizer.transform(texts(split["tune"])))).toarray()
        for name, model in models(ratio).items():
            model.fit(x["train"], ys["train"])
            probability = model.predict_proba(x["tune"])[:, 1]
            score = float(average_precision_score(ys["tune"], probability))
            validation[f"{name}/{mode}"] = score
            if score > selected[0]:
                selected = score, (name, mode, model, vectorizer, text_vectorizer, x["train"])
    name, mode, model, vectorizer, text_vectorizer, background = selected[1]
    bundle = {"name": name, "mode": mode, "model": model, "encoder": vectorizer,
              "text_encoder": text_vectorizer, "background": background[::max(1, len(background) // 80)][:80]}
    budget = 0.25
    threshold = operating_point(bundle, split, budget)
    bundle.update({"threshold": threshold, "schema_version": SCHEMA_VERSION})
    p = calibrated_probability(bundle, split["test"])
    base_p = np.repeat(np.mean(ys["train"]), len(p))
    priority_p = np.asarray([{"P1": 0.85, "P2": 0.62, "P3": 0.38, "P4": 0.15}[row["snapshot"]["priority"]]
                             for row in split["test"]])
    reliability = calibration_curve(ys["test"], p, n_bins=6, strategy="quantile")
    test_indices = {row["id"]: index for index, row in enumerate(split["test"])}
    escalated = {}
    with (DATA_DIR / "events.jsonl").open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event["kind"] == "escalate" and event["ticket_id"] in test_indices:
                escalated.setdefault(event["ticket_id"], parse_time(event["occurred_at"]))
    escalation_leads, sla_leads = [], []
    for score, case in zip(p, split["test"]):
        if score >= threshold:
            snapshot = case["snapshot"]
            if case["label"] and case["id"] in escalated:
                minutes = (escalated[case["id"]] - parse_time(snapshot["created_at"])).total_seconds() / 60
                escalation_leads.append(minutes)
            sla_leads.append(SLA_MINUTES[snapshot["priority"]])
    data_manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    report = {
        "dataset": {"generator": data_manifest["generator"], "count": data_manifest["count"],
                    "splits": data_manifest["splits"]},
        "validation_average_precision": validation,
        "selection": f"{name}/{mode}",
        "threshold_review_budget": budget,
        "test": metric(ys["test"], p, threshold),
        "baseline_prevalence": metric(ys["test"], base_p, 0.5),
        "baseline_priority": metric(ys["test"], priority_p, 0.5),
        "reliability": {"observed": reliability[0].tolist(), "predicted": reliability[1].tolist()},
        "lead_time": {"assumption": "Replay scores at intake with zero serving delay",
                      "median_minutes_to_escalation": float(np.median(escalation_leads)) if escalation_leads else None,
                      "median_minutes_to_sla": float(np.median(sla_leads)) if sla_leads else None},
    }
    masks = {
        "production": [row["snapshot"]["environment"] == "production" for row in split["test"]],
        "staging": [row["snapshot"]["environment"] == "staging" for row in split["test"]],
        "with_logs": [bool(row["snapshot"]["logs"]) for row in split["test"]],
        "without_logs": [not row["snapshot"]["logs"] for row in split["test"]],
        "peak_hours": [bool(intake_features(row["snapshot"])["peak_hour_utc"]) for row in split["test"]],
        "simulated_sale_period": [row.get("sale_period", False) for row in split["test"]],
        "held_out_failure_modes": [row.get("scenario") in data_manifest.get("held_out_causes", [])
                                   for row in split["test"]],
    }
    report["slices"] = {}
    for key, mask in masks.items():
        group = ys["test"][mask]
        report["slices"][key] = (metric(group, p[mask], threshold) if len(set(group)) == 2
                                 else {"count": len(group), "positives": int(sum(group)), "insufficient_classes": True})
    unknown_service = [row | {"snapshot": row["snapshot"] | {"service": "unseen-service"}}
                       for row in split["test"]]
    report["unknown_service_stress"] = {
        "assumption": "Mask service on held-out tickets to test cold-start encoding. Outcomes are preserved.",
        "test": metric(ys["test"], calibrated_probability(bundle, unknown_service), threshold),
    }
    report["training_size_comparison"] = sample_size_comparison(bundle, split, budget)
    BUNDLE.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, BUNDLE, compress=3)
    checksum = hashlib.sha256(BUNDLE.read_bytes()).hexdigest()
    write_json(MANIFEST, {"sha256": checksum, "selection": report["selection"], "schema_version": SCHEMA_VERSION,
                          "dataset": data_manifest})
    write_json(BUNDLE.parent / "risk-evaluation.json", report)
    return report


def vector(bundle, rows):
    x = bundle["encoder"].transform([
        intake_features(row["snapshot"], bundle["mode"] != "tabular") for row in rows
    ])
    if encoder := bundle["text_encoder"]:
        return hstack((x, encoder.transform(texts(rows)))).toarray()
    return x


def raw_probability(bundle, rows):
    return bundle["model"].predict_proba(vector(bundle, rows))[:, 1]


@lru_cache(maxsize=1)
def load_bundle(bundle_mtime, manifest_mtime):
    return read_bundle(BUNDLE)


def read_bundle(path):
    manifest = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["sha256"]:
        raise ValueError("Risk model checksum mismatch")
    return joblib.load(path), manifest


def explain(bundle, x):
    import shap

    model = bundle["model"]
    names = bundle["encoder"].get_feature_names_out().tolist()
    if encoder := bundle["text_encoder"]:
        names += [f"text: {item}" for item in encoder.get_feature_names_out()]
    if bundle["name"] == "logistic_regression":
        explainer = shap.LinearExplainer(model, bundle["background"])
        output = float(model.decision_function(x)[0])
        scale = "model log-odds"
    else:
        explainer = shap.TreeExplainer(model)
        output = (float(model.predict(x, output_margin=True)[0]) if bundle["name"] == "xgboost"
                  else float(model.predict_proba(x)[0, 1]))
        scale = "model log-odds" if bundle["name"] == "xgboost" else "uncalibrated model probability"
    attribution = explainer(x, check_additivity=False) if bundle["name"] != "logistic_regression" else explainer(x)
    values, base = attribution.values[0], attribution.base_values[0]
    if values.ndim == 2:
        values, base = values[:, 1], base[1]
    if not np.isclose(float(base + values.sum()), output, atol=0.0003):
        raise ValueError("SHAP additivity check failed")
    grouped = {}
    for name, value in zip(names, values):
        field = name.split("=", 1)[0] if not name.startswith("text: ") else name
        grouped[field] = grouped.get(field, 0.0) + value
    ranked = sorted(grouped.items(), key=lambda entry: abs(entry[1]), reverse=True)
    return {"baseline": float(base), "scale": scale,
            "drivers": [{"feature": field, "value": float(value)} for field, value in ranked[:8]]}


def score(snapshot):
    bundle, manifest = load_bundle(BUNDLE.stat().st_mtime_ns, MANIFEST.stat().st_mtime_ns)
    if bundle["schema_version"] != snapshot["schema_version"]:
        raise ValueError("Unsupported feature schema")
    x = vector(bundle, [{"snapshot": snapshot}])
    p = bundle["model"].predict_proba(x)[:, 1]
    calibrated = float(bundle["calibrator"].predict_proba(p.reshape(-1, 1))[0, 1])
    try:
        explanation = explain(bundle, x)
    except (RuntimeError, ValueError, ImportError, TypeError):
        explanation = None
    return {"probability": calibrated, "band": "high" if calibrated >= bundle["threshold"] else "low",
            "model": manifest["selection"], "artifact_sha256": manifest["sha256"], "scored_at": stamp(utc_now()),
            "threshold": bundle["threshold"], "explanation": explanation}


if __name__ == "__main__":
    print(json.dumps(train(), indent=2))
