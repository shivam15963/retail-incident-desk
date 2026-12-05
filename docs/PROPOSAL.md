# Project Proposal for Retail IT Incident Triage

## Problem and objective

Retail IT support teams need to decide which tickets warrant early escalation and where to start investigating. The relevant information often sits in separate records. A checkout timeout can involve payments, a dependency, a deployment, or load, even when the intake description looks similar.

Build a local application that combines ticket management, intake-time escalation prediction, and evidence-based root cause analysis (RCA). The system will estimate whether an L1 ticket will escalate to L2 or L3 within 24 hours, surface evidence that an analyst can inspect, and record what the analyst decides. The same project will produce the data and evaluation artifacts needed to reproduce those results.

## Users and workflow

- **L1 analyst.** Create and triage tickets, monitor SLA deadlines, inspect the risk score and its drivers, search evidence, and escalate a ticket when appropriate.
- **L2/L3 analyst.** Investigate tickets, evaluate ranked hypotheses, annotate evidence, and resolve or reopen tickets within the permitted workflow.
- **Local administrator.** Manage demo users and the service catalog, import approved evidence, inspect failed jobs, and initialize or reset an explicitly designated demo workspace.

A user creates a ticket, and the tracker immediately returns its key. The worker scores the immutable intake snapshot. An analyst requests RCA when needed, inspects the cited evidence, and records a review. Escalation and resolution are explicit ticket actions. The tracker records actor, time, and reason so the team's decisions can be audited.

## Proposed scope

| Workstream | Deliverable |
| --- | --- |
| Jira-like incident tracker | Local React app and a versioned FastAPI ticket API, with queue, ticket detail, service catalog, assignments, notes, lifecycle, SLA display, roles, and event history. A ticket-source adapter is the integration boundary. |
| Dataset and evidence | Seeded generator for five retail services, operational evidence corpus, labeled incident history, graded retrieval and RCA test cases, data dictionary, and split and license manifests. |
| Predictive escalation | Logistic Regression, Random Forest, and XGBoost benchmarks, simple baselines, probability calibration, alert threshold, and ticket-level SHAP explanations. |
| Evidence and RCA | BM25 plus dense retrieval, temporal and access filtering, source excerpts, generated hypotheses with verified citation anchors, abstention, and analyst review. |
| Local release | Repeatable initialization, training and indexing commands, pinned artifacts, automated workflow and failure tests, and an evaluation report. |

The release boundary is a single-machine installation with its own ticket and evidence store. Live Jira, production deployment, and autonomous remediation are outside this boundary. Ticket state changes originate from authenticated human accounts.

## Data strategy

Generate retail incident narratives, structured intake fields, lifecycle events, logs, changes, and resolutions together. Use five services covering storefront, checkout, payments, inventory, and orders. Sample operational conditions, symptoms, and support decisions with enough variation that tickets with similar intake signals can have different outcomes. Include unknown outcomes, service shifts, and cases with insufficient evidence.

Train and calibrate the core classifier on labeled synthetic retail data. Freeze incident-grouped chronological splits before fitting. Use separate development and test RCA cases with human-reviewed evidence judgments. The dataset should make it possible to trace each label and citation back to source events.

Use the public UCI ServiceNow event log for a secondary benchmark if the audit supports a reproducible reassignment target. It contains 141,712 events across 24,918 anonymized incidents and excludes free-text fields. Its documented fields lack an explicit L2/L3 escalation outcome. Attribute the source, audit its timing and event semantics, and report any usable proxy as reassignment. Retail performance claims require authorized retail validation data. [UCI Incident Management Process Enriched Event Log](https://archive.ics.uci.edu/dataset/498/incident%2Bmanagement%2Bprocess%2Benriched%2Bevent%2Blog)

## Success criteria

| Area | Acceptance evidence |
| --- | --- |
| Ticket workflow | A fresh ticket shows up in the queue, progresses through role-checked actions, and retains lifecycle and SLA history across refreshes and restarts. Retried writes leave a single effective action. |
| Escalation prediction | The build reproduces the three model benchmarks against simple baselines. The selected model is calibrated and produces a versioned intake score for eligible tickets. Development results determine the threshold and the locked test measures performance and review load. |
| Retrieval and RCA | The test compares lexical, dense, and hybrid search. Every displayed material hypothesis has a valid, authorized citation anchor. Reviewed test cases measure actual claim support and appropriate abstention. |
| Human decisions | Review, escalation, and resolution retain the human actor and reason. Stale approvals fail, and model or index outages leave manual triage usable. |
| Reproducibility | Another developer can initialize a clean local instance, load the published artifacts, replay the acceptance cases, and reproduce the benchmark from the recorded inputs and settings. |

Before final testing, record the acceptable review volume and missed-escalation tradeoff, the local hardware used for performance checks, the relevance and faithfulness rubric, and the promotion rule for selecting the model. Document the measured values and their limitations even when the results favor a simpler baseline.

## Delivery sequence

1. Freeze the domain contract and data definitions. Verify a small fixture with representative lifecycle and timing cases.
2. Build the tracker, evidence import path, and durable worker. Run one case through intake, processing, and human review.
3. Generate the full dataset, benchmark and calibrate the classifiers, and integrate scoring and SHAP.
4. Build and measure hybrid retrieval, grounded RCA, and the review workflow.
5. Run the locked evaluation and failure suite. Package the application, artifacts, and setup instructions.

## Main risks and responses

| Risk | Response |
| --- | --- |
| Synthetic shortcuts inflate performance | Separate templates and outage groups across partitions, replay features as of intake, hold out service and scenario variants, and report simulation limits. |
| Public data has ambiguous event history | Gate its use on a schema and chronology audit. Keep the end-to-end release independent of the public benchmark. |
| Generic errors yield convincing but weak hypotheses | Require case-specific evidence or abstain. Use hard negatives, conflicting sources, and analyst checks in evaluation. |
| Local generation is slow or unavailable | Benchmark the target machine early, preload pinned model assets, bound passage and token budgets, and keep retrieval and manual handling usable. |
| Duplicate jobs or stale decisions corrupt state | Use transactional enqueue, idempotency, job leases, version guards, and restart and race tests. |

The proposed defaults are a 24-hour prediction horizon, a single 24/7 first-resolution SLA clock per incident, and React, FastAPI, and SQLite on a local machine. Exact SLA allowances, model IDs, and measured performance budgets are set during implementation. [Project plan](PROJECT_PLAN.md) · [Technical design](DESIGN.md) · [Implementation tasks](TASKS.md)
