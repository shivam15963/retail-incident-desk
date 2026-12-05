# Technical Design for Retail IT Incident Triage

This design covers the local Jira-like tracker, its integration contract, the escalation pipeline, and evidence-based RCA. Defaults below are implementation choices for the first release. [Project plan](PROJECT_PLAN.md) · [Proposal](PROPOSAL.md) · [Implementation tasks](TASKS.md)

## 1. Runtime boundaries and repository layout

| Component | Responsibility |
| --- | --- |
| React web application | Calls the same-origin API. Renders ticket queue, ticket creation and detail, evidence search and viewer, RCA review, and job status. |
| FastAPI service | Authenticates the actor, authorizes access, validates input, executes ticket and review transactions, and exposes analysis results. |
| Ticket source adapter | Provides versioned intake, current ticket revision, and event history. The local implementation reads through the tracker repository. Use the same interface for replay fixtures. |
| Persistent Python worker | Claims SQLite jobs, reads minimal authorized inputs, loads pinned artifacts, and writes analysis results. Its repository interface has no ticket mutation operations. A supervised subprocess handles local language-model inference. |
| Offline data and training tools | Generate and validate data, materialize features and splits, train models, calibrate and evaluate, build indexes, and publish immutable artifact manifests. |
| SQLite and artifact directories | Store transactional state in SQLite and place immutable model, index, and dataset artifacts in separate local directories. |

Use `web/` for the UI, `backend/` for the service, worker, dataset generation, and model training, `experiments/` for offline validation and benchmarks, and `tests/` for integration and workflow tests. Keep generated assets under the ignored `runtime/` directory. The local installation serves the built UI and API on loopback by default. Database migrations and artifact validation run as explicit startup or setup steps. Use one worker initially to simplify local operations while preserving transactional correctness if processes overlap.

## 2. Domain and data model

| Record | Fields and invariants |
| --- | --- |
| `user`, `service`, `service_dependency` | User role and active status, canonical service slug and aliases, and directed dependencies scoped to an environment. Seed storefront, checkout, payments, inventory, and orders. |
| `ticket` | Internal ID, unique human-readable key, service/environment, summary, description, current impact/urgency/priority, current status/tier/assignee, creation time, first resolution time, SLA deadline, policy version, and integer revision. Assign a unique key inside the creation transaction. |
| `intake_snapshot` | One immutable record per ticket with capture time, initial fields and tier, sanitized intake text and logs, feature schema version, and catalog/policy versions used for the decision. |
| `ticket_event` | Ticket, sequence number, event type, actor, effective time, first availability time, prior and resulting values, and reason. Unique ticket and sequence pair. Events are append-only. |
| `evidence_document`, `evidence_version`, `passage` | Stable document ID, immutable revision, type, source reference, source incident/outage where applicable, restricted access scope, service/environment, original event and publication times where known, availability and retirement times, content hash, and exact sanitized passage text with offsets. |
| `risk_result` | Snapshot ID, feature schema and artifact IDs, probability and risk band where eligible, status, scored time, SHAP baseline, values and scale, and an optional explanation error. |
| `rca_run`, `rca_citation` | Requesting actor, ticket revision, evidence cutoff, pinned index and generator IDs, status, generated hypotheses, timestamps, and immutable citations containing passage ID, document revision, offsets, and excerpt hash. |
| `review_event` | RCA run, ticket revision, actor, decision, manual text and reason if supplied, and cited evidence versions. One final decision per run. A new investigation uses a new run. |
| `job`, `idempotency_record` | Stable job ID, logical key, generation, status, attempts, next eligible time, lease owner/token/expiry, and a safe error code. Idempotency records bind actor, operation, and key to the payload hash and original response. |

Store timestamps as UTC instants with consistent precision. Use server-assigned times for live actions and preserve original event timestamps in imported records. First availability is when the particular revision could first be read by the application. Missing or ambiguous availability in historical inputs prevents that revision from being used as point-in-time evidence. Sort lifecycle history by sequence for the UI. Use timestamps plus an explicit stable ordering key for analytical replay. Quarantine imports with ambiguous chronology that would change a label.

### Ticket state and SLA

Allow Open to In Progress, In Progress to Resolved, and Resolved to Closed. Reopen sends a Resolved or Closed ticket to In Progress and records a reason. Resolve requires a resolution note. Escalation changes the current tier only on an explicit upward move and records the destination and reason. Assignment to another user within the same tier leaves the escalation history intact. Status, assignment, tier, priority change, and SLA events are distinguishable in the event stream. Reject invalid or stale mutations without adding events.

Use a versioned impact/urgency-to-priority matrix and an explicit allowance for each priority. Evaluate the first-resolution SLA against `created_at + intake_priority_allowance`. The dashboard can show due, overdue, met, and breached. A first resolution exactly at the deadline is met. Reopening preserves the observed first-resolution outcome. Use a controlled clock in tests to exercise deadline behavior.

### Point-in-time label and features

For tickets initially at L1, the label is positive when a formal L1-to-L2/L3 event occurs in `(created_at, created_at + 24h]`. An event at the creation timestamp with no reliable ordering is ambiguous. Treat an eligible ticket with full observed follow-up and no escalation as negative. Unknown histories are excluded from supervised training and tracked in the dataset report. Source histories that end before the label can mature remain unknown even if the last visible status looks resolved. Initial L2/L3 routing is ineligible.

Use initial priority, urgency, impact, service, environment, arrival time, trailing service frequency, recent visible changes, and extracted intake signals. For recalled histories and change flags, apply both the event window and availability cutoff. Use an explicit unknown category for missing values and unseen services. Seal the intake data used by the score so an edited ticket or later worker execution cannot change it. Log a safe reason when there is insufficient valid input or an unsupported snapshot version.

## 3. API and interaction contract

Use JSON under `/api/v1`. Return stable error codes, a concise message, and a request ID. Apply size caps and schema checks to text, uploads, page sizes, and filters. Mutating actions derive the actor and effective permissions from the authenticated session. Use idempotency keys on ticket creation, review submission, and analysis requests. Return the original result for a repeated key and matching payload, and return `409` for conflicting payloads. Require a current ticket revision on other ticket writes and on review submissions. Use `404` for inaccessible scoped objects, `403` for a disallowed action within an accessible scope, and `409` for stale writes or invalid state transitions.

| Method and route | Contract |
| --- | --- |
| `POST /sessions`, `DELETE /sessions/current` | Start and end a local user session. |
| `GET /tickets`, `POST /tickets` | Filter and paginate the queue or create a ticket, intake snapshot, and scoring job atomically. Create returns `201` with the ticket key, revision, deadline, and initial analysis status. |
| `GET /tickets/{key}`, `PATCH /tickets/{key}` | Return ticket and permitted analysis summaries or update editable fields with a revision guard. |
| `GET /tickets/{key}/events`, `POST /tickets/{key}/events` | Page the event timeline or submit a typed comment, assignment, escalation, resolve, close, reopen, or start-work command. The server owns the resulting event type and transition. |
| `GET /tickets/{key}/risk` | Return status, scoring time, snapshot and artifact IDs, and available probability and explanation fields. Ineligibility is explicit. |
| `POST /tickets/{key}/rca-runs`, `GET /tickets/{key}/rca-runs/{runId}` | Queue an analysis for the selected revision and return `202`, or read the result and citation references. Starting a new analysis is explicit. |
| `POST /tickets/{key}/rca-runs/{runId}/reviews` | Submit accept, edit, reject, or request more evidence. Check current ticket revision, current RCA revision and evidence access in the review transaction. Accept and edit require a ready draft with accessible citations. An insufficient-evidence result can be rejected or marked for further investigation. Recheck citation validity on read. |
| `GET /evidence`, `GET /evidence/{documentId}/versions/{versionId}` | Browse or inspect an authorized immutable evidence version and its passages. |
| `POST /evidence/imports`, `GET /jobs/{jobId}`, `POST /jobs/{jobId}/retry` | Validate/import admin evidence, read a scoped job, or explicitly retry an eligible failed stage. Retries preserve the original inputs or require a new run when inputs are stale. |

Use queue pagination with a bounded page size, stable ordering, and a unique tie-breaker. Show pending results without blocking navigation. Poll queued or running work, stop polling at terminal states or when navigating away, and refresh the ticket on a revision conflict. Display the immutable intake score separately from RCA generated for the current revision. The analyst can inspect stale runs as history if authorized. Current actions require a current revision.

## 4. Asynchronous execution and failure semantics

1. Commit ticket, snapshot, creation event, and eligible score job in one short transaction. For an ineligible ticket, persist that status without queuing a prediction. Commit the RCA run and its job together when requested.
2. Claim eligible queued work or an expired lease atomically. Assign a new lease token each time. Perform inference and search outside the transaction. Renew leases during long work and bound retries with backoff and a terminal failure state.
3. Complete the job and commit its uniquely keyed result in one transaction conditioned on the active token. A worker that has lost the lease discards its write. External computation can repeat, while the stored result remains unique.
4. Store result inputs by revision and artifact version. A late RCA job writes only to its own run. The read API checks whether that run still matches the ticket, and the review API checks again atomically before accepting a decision.
5. Expose ticket risk as pending, ready, ineligible, or unavailable. Expose RCA as queued, running, ready, insufficient evidence, generation unavailable with evidence, or failed. A SHAP failure can leave a valid score available with explanation unavailable. A version or artifact error leaves the corresponding output unavailable.

Run SQLite with foreign keys, a tested busy timeout, and write transactions kept short. Index queue sort/filter columns, ticket event sequence, evidence timing/scope, and job scheduling fields. Use separate development and demo databases. Keep reset explicitly limited to the designated demo store.

## 5. Data, training, and evaluation pipeline

**Generation and ingestion.** Emit incident snapshots, lifecycle events, ground-truth outcomes, changes, logs, evidence passages, and split assignments as structured files. Keep generator-only latent causes and outcome fields out of the model feature schema. Validate file versions, hashes, foreign keys, missingness, timing, unique IDs, and duplicate groups before publication. Use deterministic, seed-derived IDs and time anchors. Hold out selected outage groups, scenario variants, and writing templates. Build high-quality evaluation cases independently from generator wording.

**Public data audit.** Attribute the UCI source and record archive and mapping hashes. Group snapshots by incident, establish reliable initial state and chronology, and quantify missing and ambiguous values. If assignment history supports a reproducible reassignment outcome, define its window and report it on its own split. Discard any public fields whose intake availability cannot be established. Keep this result independent of the retail escalation experiment. [UCI dataset and documentation](https://archive.ics.uci.edu/dataset/498/incident%2Bmanagement%2Bprocess%2Benriched%2Bevent%2Blog)

**Training and promotion.** Use chronological blocks with groups kept intact. Exclude or move groups spanning boundaries according to a documented rule and add a horizon gap so training labels are mature. Fit imputation, category encoding, vectorizers, and model only on training data. Compare simple baselines and the three proposed model families on common inputs, and test additional text/signal features through ablations. Tune on development data, calibrate on a distinct development portion, and choose the high-risk threshold on separate operating-point data or with an out-of-fold development protocol. Freeze the candidate plus settings before the final test.

**Risk artifact and SHAP.** Bundle model, feature pipeline, calibrator, operating thresholds, snapshot schema range, SHAP background reference and scale, dependency lock, and checksums. Load only trusted local bundles. Persist score and explanation with artifact identity. Show the strongest signed drivers and aggregate transformed columns back to interpretable inputs where valid. Verify additivity within numerical tolerance on the model output being explained. Treat SHAP values as associations with model output.

**Metrics.** Use average precision as the declared summary of precision-recall performance. Report ROC-AUC, threshold precision and recall, F1, Brier score, reliability plots, alert load, and lead time separately to formal escalation and SLA deadline. For SLA lead time, show actual scoring time and distinguish live observations from replay assumptions. Report group counts, edge slices, and instability when sample counts are low. Lock final cases and record the exact artifact tested.

## 6. Evidence retrieval and grounded RCA

1. Redact and normalize input before storage and indexing. Segment sources into stable passages with offsets into the sanitized revision. Preserve exact tokens for codes, endpoints, service IDs, and host aliases. An index build records its source manifest, passage hashes, encoder version, and build time. Validate a new index before switching the worker to it.
2. Establish the eligible evidence set using actor access, service or approved dependency, environment, source availability, and applicable version. An earlier revision is eligible during its valid interval in historical replay, subject to current access and revocation. Historical evaluations exclude the query incident and its outage duplicates. Where an index contains material from beyond the evaluation cutoff, compute lexical corpus statistics from the eligible time snapshot and ensure later material cannot alter ranking or candidate selection.
3. Rank eligible passages with BM25 and dense search. Start with reciprocal rank fusion and stable tie-breaking. Tune candidate depth and fusion settings on development cases. Measure results on exact identifiers, paraphrases, relevant cross-service records, and no-match cases. Start with a local exact vector search for the small corpus and measure size and latency before adding complexity.
4. Submit only bounded, authorized passages and sanitized revision context to the local generator. Treat retrieved content as data. Each structured hypothesis includes a rank, claim, material citations, supporting observations, counterevidence, and a diagnostic check or a description of missing evidence. The LLM has no network tools, ticket controls, or execution interface. Keep the model process warm between requests. Apply a wall-clock deadline from process startup through the response. Kill an expired process and use the evidence-only draft so the queue can advance.
5. Check structured output and reject citations outside the retrieved passage set, quote mismatches, invalid versions, and evidence that is no longer accessible. Apply development-tuned relevance and support rules. When current evidence is weak, display the source excerpts with an insufficient-evidence state. Recheck access before showing generated text that depends on revoked evidence. The analyst can reject a technically valid citation that does not support the claim.
6. Evaluate Precision@k, Recall@k, MRR, nDCG@k, top-k hypothesis accuracy, valid citation rate, supported-claim rate, and abstention by answerability. Score no-answer cases through abstention metrics. Compare an evidence-only baseline with generated RCA and record usefulness and edits in the analyst evaluation where feasible.

## 7. Privacy, operational checks, and release

- Use local accounts with hashed passwords, server-side sessions, HTTP-only cookies, CSRF protection for cookie-authenticated writes, and scoped authorization. Test analyst and administrator actions with active and revoked accounts. Enforce access in both the API and worker. Import sanitized metadata and avoid logging raw incident text, credentials, or model prompts.
- Use structured application logs with request, ticket, job, and run IDs plus stage, version, safe error code, and latency. Record queue delay, lease recovery, inference duration, search latency, generation failures, and abstention counts. Expose independent app and AI readiness so a missing artifact does not block ticketing.
- Test exact label and SLA boundaries, initial L2/L3 routing, incomplete history, late evidence, future-document leakage, retries, editing during RCA, competing reviews, expired leases, missing artifacts, citation revocation, and embedded instructions in evidence. Verify the complete workflow in a fresh database.
- Package setup commands, bootstrap fixtures, pinned dependencies and checksums, worker startup and restart steps, a local hardware profile, and reproducible benchmark commands. Initial implementation will set the exact SLA allowances, artifact IDs, and latency budgets after exercising representative local workloads.
