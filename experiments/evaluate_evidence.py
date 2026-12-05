import json
import math
import statistics
import time

from backend.dataset import DATA_DIR, write_json
from backend.domain import SERVICES
from backend.retrieval import analyze, rank, sections
from backend.store import RUNTIME, digest


CASES = (
    ("checkout-pool", "checkout", "Final checkout confirmation stalls. HTTP 504.",
     "Pool wait is rising. Payment provider response times are normal.", ("KB-01", "HIST-01"),
     "checkout connection pool saturation"),
    ("checkout-routing", "checkout", "Cart submission stalls in a single region after rollout.",
     "HTTP 504. New checkout revision fails health checks; the prior revision responds normally.",
     ("KB-02", "HIST-02"), "checkout routing regression"),
    ("gateway-provider", "payments", "Card authorization hangs at the bank.",
     "Provider authorization latency rises while gateway pools remain healthy.",
     ("KB-03", "HIST-03"), "payment provider latency"),
    ("payments-callback", "payments", "Approvals arrive without order confirmation.",
     "PAYMENT_PENDING. Callback consumer queues show increasing age and retry counts.",
     ("KB-04", "HIST-04"), "payment callback backlog"),
    ("inventory-stale", "inventory", "The website offers products that fulfillment already sold out.",
     "Warehouse stock writes succeed while the inventory replica falls behind.",
     ("KB-05", "HIST-05"), "stale inventory replication"),
    ("inventory-alias", "inventory", "Stock lookup failure followed a database configuration change.",
     "ORA-12154. The new revision cannot resolve the configured inventory alias.",
     ("KB-06", "HIST-06"), "inventory database alias mismatch"),
    ("browse-cache", "storefront", "Catalog browsing is slow. Product detail pages still respond.",
     "Cache hit rate is lower and catalog origin traffic is up without increased user traffic.",
     ("KB-07", "HIST-07"), "storefront cache churn"),
    ("fulfillment-queue", "orders", "Paid purchases fail to reach the packing team.",
     "ORDER_DELAY. The order consumer queue age is rising while checkout continues accepting orders.",
     ("KB-08", "HIST-08"), "order fulfillment queue lag"),
    ("bare-504", "checkout", "HTTP 504", "", (), None),
    ("no-repro", "payments", "Unverified incident report", "No trace or scenario details are available.", (), None),
    ("wrong-context", "inventory", "Request to update the warehouse profile image", "", (), None),
    ("empty-signal", "orders", "Review requested", "", (), None),
)


def metrics(ranked, expected):
    flags = [int(item["document_id"] in expected) for item in ranked]
    scores = [match / math.log2(index + 2) for index, match in enumerate(flags)]
    ideal = sum(1 / math.log2(index + 2) for index in range(len(expected)))
    return {"precision_at_5": sum(flags) / 5, "recall_at_5": sum(flags) / len(expected),
            "mrr": next((1 / (index + 1) for index, match in enumerate(flags) if match), 0),
            "ndcg_at_5": sum(scores) / ideal}


def run_evaluation():
    with (DATA_DIR / "evidence.jsonl").open(encoding="utf-8") as stream:
        docs = [doc | {"digest": digest(doc["content"])} for doc in map(json.loads, stream)
                if doc["document_id"].startswith(("KB-", "HIST-"))]
    methods = {name: [] for name in ("lexical", "dense", "hybrid")}
    outcomes = []
    for key, service, query, logs, relevant, cause in CASES:
        case_docs = [doc for doc in docs if doc["service"] in (service, *SERVICES[service])]
        pages = sections(case_docs)
        if relevant:
            for method in methods:
                matches = rank(query + " " + logs, pages, method=method, top=5)
                methods[method].append(metrics(matches, relevant))
        start = time.monotonic()
        state, result = analyze({"summary": query, "description": "", "logs": logs}, case_docs)
        actual = [hypothesis["claim"] for hypothesis in result["hypotheses"]]
        sources = {item["id"]: item for item in result["sources"]}
        cited = [citation for hypothesis in result["hypotheses"] for citation in hypothesis["citations"]]
        outcomes.append({"case": key, "expected": cause, "state": state, "ranked_causes": actual,
                         "matches": (cause in actual if cause else state == "insufficient_evidence"),
                         "citations": len(cited), "valid_citations": sum(item in sources for item in cited),
                         "elapsed_ms": round((time.monotonic() - start) * 1000)})
    report = {
        "data_origin": "Handwritten scenarios against synthetic evidence, with lexical and semantic variations",
        "retrieval": {method: {key: statistics.mean(row[key] for row in rows) for key in rows[0]}
                      for method, rows in methods.items()},
        "cases": outcomes,
        "answerable_top_k_matches": sum(row["matches"] for row in outcomes if row["expected"]),
        "answerable_total": sum(bool(row["expected"]) for row in outcomes),
        "unanswerable_abstentions": sum(row["matches"] for row in outcomes if not row["expected"]),
        "unanswerable_total": sum(not row["expected"] for row in outcomes),
        "llm_ranked_cases": sum(row["state"] == "ready" for row in outcomes),
    }
    folder = RUNTIME / "artifacts"
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / "evidence-evaluation.json", report)
    return report


if __name__ == "__main__":
    print(json.dumps(run_evaluation(), indent=2))
