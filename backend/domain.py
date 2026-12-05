import json
import os
import re
from datetime import datetime, timedelta, timezone


SERVICES = {
    "storefront": ("checkout", "inventory"),
    "checkout": ("payments", "orders"),
    "payments": (),
    "inventory": (),
    "orders": ("inventory",),
}
DEFAULT_SLA_MINUTES = {"P1": 60, "P2": 240, "P3": 480, "P4": 1440}
SLA_MINUTES = json.loads(os.environ["INCIDENT_SLA_MINUTES"]) if "INCIDENT_SLA_MINUTES" in os.environ else DEFAULT_SLA_MINUTES
SLA_VERSION = int(os.environ.get("INCIDENT_SLA_VERSION", "1"))
if (not isinstance(SLA_MINUTES, dict) or set(SLA_MINUTES) != set(DEFAULT_SLA_MINUTES)
        or any(type(value) is not int or not 0 < value <= 525600 for value in SLA_MINUTES.values())
        or SLA_VERSION < 1):
    raise ValueError("Configure positive minute allowances for exactly P1 through P4 and a positive SLA policy version")
ENVIRONMENTS = ("production", "staging")
HORIZON = timedelta(hours=24)
SCHEMA_VERSION = 1
TOKEN_PATTERN = re.compile(r"\b(?:HTTP[ -]?\d{3}|ORA-\d+|[A-Z]+_[A-Z_]+)\b|/[\w/.-]+")
SECRET_PATTERN = re.compile(
    r"(?i)\b(?:password|api[_-]?key|secret|token|authorization)\s*[:=]\s*"
    r"(?:bearer\s+)?[^\s,;]+|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}\b"
)


def utc_now():
    return datetime.now(timezone.utc)


def stamp(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def parse_time(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include its UTC offset")
    return parsed.astimezone(timezone.utc)


def sanitize(value):
    return SECRET_PATTERN.sub("[redacted]", value).strip()


def priority(impact, urgency):
    return f"P{min(4, impact + urgency - 1)}"


def intake_features(snapshot, include_signals=True):
    time = parse_time(snapshot["created_at"])
    features = {
        "service": snapshot["service"],
        "environment": snapshot["environment"],
        "priority": snapshot["priority"],
        "impact": snapshot["impact"],
        "urgency": snapshot["urgency"],
        "peak_hour_utc": int(9 <= time.hour <= 18),
        "weekend": int(time.weekday() >= 5),
        "recent_incidents": snapshot["recent_incidents"],
        "visible_changes": snapshot["visible_changes"],
    }
    if include_signals:
        content = " ".join(snapshot.get(field, "") for field in ("summary", "description", "logs"))
        features["technical_token_count"] = len(set(TOKEN_PATTERN.findall(content)))
        features["has_log_excerpt"] = int(bool(snapshot.get("logs")))
    return features


def label_incident(snapshot, events, observed_until):
    if snapshot["tier"] != 1:
        return None
    created = parse_time(snapshot["created_at"])
    cutoff = created + HORIZON
    observed = parse_time(observed_until)
    if observed < cutoff:
        return None
    escalation_times = [
        parse_time(event["occurred_at"]) for event in events
        if event["kind"] == "escalate"
        and event.get("from_tier") == 1
        and event.get("to_tier") in (2, 3)
        and parse_time(event.get("available_at", event["occurred_at"])) <= observed
    ]
    if any(created < when <= cutoff for when in escalation_times):
        return 1
    return None if created in escalation_times else 0
