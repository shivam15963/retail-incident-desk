from dataclasses import dataclass


@dataclass(frozen=True)
class Scenario:
    service: str
    cause: str
    code: str
    symptom: str
    paraphrase: str
    signal: str
    check: str
    contradiction: str = ""


SCENARIOS = (
    Scenario("checkout", "checkout connection pool saturation", "HTTP 504",
             "Checkout times out after the customer submits the cart",
             "Buyers wait at the final step and never see confirmation",
             "Checkout pool wait rises while payment provider response times remain normal",
             "Compare checkout pool wait and connection utilization with provider latency"),
    Scenario("checkout", "checkout routing regression", "HTTP 504",
             "The checkout route stops responding after a release",
             "Cart submission stalls in one region since the rollout",
             "The new checkout revision fails health checks while the prior revision responds normally",
             "Compare the release revision, route health, and affected region"),
    Scenario("payments", "payment provider latency", "HTTP 504",
             "Payments time out on the authorization endpoint",
             "Card confirmation hangs and the bank does not respond in time",
             "Provider authorization latency rises while internal connection pools remain healthy",
             "Compare provider response timing with internal gateway metrics",
             "payment provider response times remain normal"),
    Scenario("payments", "payment callback backlog", "PAYMENT_PENDING",
             "Successful payments remain pending in the order screen",
             "Card approvals arrive, but order confirmation does not follow",
             "Callback deliveries succeed while the consumer queue age and retry counts grow",
             "Check callback consumer lag, retry counts, and a sample transaction timeline"),
    Scenario("inventory", "stale inventory replication", "STOCK_STALE",
             "The storefront shows stock that the warehouse no longer has",
             "Customers can buy items already sold out at fulfillment",
             "Inventory replica lag rises while warehouse stock writes succeed",
             "Compare authoritative stock updates with replica age and read timestamps"),
    Scenario("inventory", "inventory database alias mismatch", "ORA-12154",
             "Inventory lookups fail after a connection configuration change",
             "The warehouse connector cannot find the inventory database name",
             "The new client revision cannot resolve the configured inventory database alias",
             "Inspect the deployed alias and compare it with the canonical inventory endpoint"),
    Scenario("storefront", "storefront cache churn", "CACHE_MISS",
             "Product listing pages became slow after cache expiry",
             "Browsing the catalog is sluggish while product details still load",
             "Cache hit rate falls as catalog origin traffic rises without increased user traffic",
             "Check cache hit rate, eviction rate, and catalog origin demand"),
    Scenario("orders", "order fulfillment queue lag", "ORDER_DELAY",
             "Orders are placed but fulfillment remains delayed",
             "Completed purchases do not reach the packing queue",
             "The order consumer queue age rises while checkout continues to accept orders",
             "Compare order consumer lag, processing throughput, and fulfillment timestamps"),
    Scenario("storefront", "catalog index refresh failure", "SEARCH_STALE",
             "New catalog items are missing from search results",
             "Recently added products appear on direct pages but cannot be found by search",
             "Index refresh checkpoints stop advancing while publishing succeeds",
             "Compare the latest successful index refresh with the catalog publishing timeline"),
    Scenario("storefront", "promotion rules mismatch", "PROMO_INVALID",
             "A scheduled promotion is missing from a category page",
             "Shoppers see the regular price during an advertised offer",
             "The active campaign differs from the rules loaded in the storefront",
             "Compare promotion rule versions and campaign start times"),
    Scenario("checkout", "shipping quote timeout", "HTTP 504",
             "Checkout freezes when fetching delivery methods",
             "Customers can add items but the shipping options never appear",
             "Shipping quote latency increases while card authorization remains healthy",
             "Compare shipping provider latency with other checkout dependency timings"),
    Scenario("payments", "duplicate authorization guard", "HTTP 409",
             "A retried payment returns a conflict after the original authorization",
             "A second payment attempt is declined as a duplicate",
             "The first authorization succeeded and later retries reused its request identifier",
             "Compare the first authorization status with the retry timeline"),
    Scenario("inventory", "warehouse feed interruption", "STOCK_STALE",
             "One warehouse stopped sending stock adjustments",
             "Store availability slowly diverges from a fulfillment site's stock counts",
             "The warehouse feed watermark is idle while other feeds continue",
             "Compare feed watermarks and last successful source deliveries"),
    Scenario("orders", "order address validation mismatch", "ADDRESS_INVALID",
             "Order fulfillment rejects previously accepted delivery addresses",
             "Paid orders get stuck when a fulfillment region validates their destinations",
             "Rejected addresses share a postal format accepted by the intake service",
             "Compare the postal validation rules used by order intake and fulfillment"),
    Scenario("checkout", "session renewal loop", "SESSION_EXPIRED",
             "Cart checkout repeatedly asks customers to sign in",
             "Returning shoppers are redirected to login after selecting a delivery method",
             "Session renewal attempts repeat after valid cookies are issued",
             "Check session renewal timing and compare the login and checkout session IDs"),
    Scenario("orders", "carrier status mapping mismatch", "ORDER_STATUS_UNKNOWN",
             "Delivered parcels remain marked as dispatched",
             "Carrier updates are visible externally but order tracking does not advance",
             "A newly introduced carrier status is accepted by ingestion but has no mapping",
             "Compare carrier event values with the current tracking status mappings"),
)

HELD_OUT_CAUSES = frozenset(("session renewal loop", "carrier status mapping mismatch"))


def evidence_records(occurred_at, available_at):
    records = []
    for index, item in enumerate(SCENARIOS, 1):
        common = {"version": 1, "service": item.service, "environment": "production",
                  "occurred_at": occurred_at, "available_at": available_at, "min_tier": 1}
        observations = f"{item.symptom}. {item.code}. {item.signal}."
        contradiction = f" Counterevidence: {item.contradiction}." if item.contradiction else ""
        records.extend((
            common | {"document_id": f"KB-{index:02}", "kind": "runbook", "source": "Retail demo knowledge base",
                      "title": f"Investigate {item.cause}",
                      "content": f"Symptoms: {observations}\nPossible cause: {item.cause}.\n"
                                 f"Diagnostic check: {item.check}.{contradiction}"},
            common | {"document_id": f"HIST-{index:02}", "kind": "incident", "source": "Synthetic resolution archive",
                      "title": f"Resolved {item.service} incident {index:02}",
                      "content": f"Observed: {observations}\nConfirmed cause in this historical incident: {item.cause}. "
                                 f"The support team used this diagnostic check: {item.check}."},
        ))
    return records
