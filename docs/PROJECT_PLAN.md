# Retail IT Incident Escalation and Root Cause Analysis Build Plan

Build a local application that helps retail IT analysts triage incidents. The Jira-like tracker owns tickets, assignment, SLA deadlines, and decisions. The AIOps service estimates escalation risk from the intake snapshot, searches operational evidence, and drafts ranked root-cause hypotheses with citations. An authorized analyst reviews the evidence and records the final decision.

The first release uses generated retail incident data, a local ticket API, and models and indexes prepared ahead of time. It runs without Jira credentials or access to live retail systems. The AI service has read access to tickets and evidence and can write analysis results. Ticket changes require an authorized human action.

## 1. Application and architecture

Use React for the web UI, FastAPI for the HTTP API and Python model integration, SQLite for the single-machine deployment, and a persistent background worker. Keep the ticket tracker and AIOps components behind a versioned ticket-source contract. The local adapter should supply the intake snapshot, current ticket, and event history so a future provider can be added without changing the model pipeline.

| Component | Build requirements |
| --- | --- |
| Incident queue | Search and filter by service, priority, state, assignee, risk band, and SLA state. Distinguish pending, unavailable, and low risk. |
| Ticket form and detail | Generate a stable key. Capture summary, description, service, impact, urgency, and optional log excerpts. Show assignment, notes, SLA countdown, status, and event history. Support Open → In Progress → Resolved → Closed, with reopening from Resolved or Closed. |
| Escalation and review | Record upward escalation as a timestamped event with actor, source tier, destination tier, and reason. Allow an authorized analyst to accept, edit, reject, or request more evidence on an RCA draft. Save the draft and the analyst's decision with its evidence versions. |
| AIOps panel | Show the risk probability and band, scoring time, model version, and SHAP contributions. Show ranked RCA hypotheses, clickable source passages, counterevidence, missing information, and proposed diagnostic checks. |
| Evidence library | Import and browse sanitized resolved incidents, runbooks, deployment and change records, and log excerpts. Track document version, service, environment, source, publication and availability timestamps, and access rules. |

Persist tickets, immutable intake snapshots, lifecycle events, evidence versions, analysis runs, review decisions, and jobs. Write the ticket, intake snapshot, and scoring job in one transaction. Use create idempotency keys, unique job keys, bounded retries, and recoverable worker leases. Require a ticket version for updates and the current RCA revision for approvals. Keep manual triage available during model or worker outages. Show job state and expose a retry for recoverable failures.

## 2. Prediction target and SLA

The initial model estimates the probability that a ticket created at L1 will have a formal escalation to L2 or L3 during the first 24 hours. Treat 24 hours as a proposed project default and freeze the definition before experiments.

- **Positive.** An upward escalation is recorded after creation and within 24 hours, including exactly at the cutoff. Initial routing to L2 or L3 makes the ticket ineligible for this model. Lateral transfers and priority changes are distinct events.
- **Negative.** An eligible incident has a reliable 24-hour history and no qualifying event. Incomplete follow-up, missing tier history, and ambiguous histories are unknown and excluded from supervised training. Use one label per eligible incident. A reopen within the window can lead to a qualifying escalation and preserves the original intake record.
- **SLA.** Use a configurable 24/7 resolution allowance by intake priority with no pauses in the first release. Persist the resulting deadline at creation. Resolution at the deadline is on time. Preserve the first-resolution result through reopening and record subsequent resolutions in the timeline. Measure elapsed time from the first risk flag to escalation and to the SLA deadline as separate quantities.
- **Feature cutoff.** Use only fields and evidence available when the intake snapshot was saved. Record both event time and first availability time. Later comments, updated priority, reassignment counts, resolution codes, final SLA status, and postmortems cannot enter the intake feature pipeline. Later RCA runs can use newly available evidence and carry their own timestamp.

## 3. Dataset acquisition and preparation

| Dataset | Build and use |
| --- | --- |
| Synthetic retail history | Write a versioned, seeded generator for storefront, checkout, payments, inventory, and order services. Generate initial ticket text and metadata, timestamped work and escalation events, related changes and logs, and outcomes. Start with a small sanity-check dataset, then expand based on positive counts and coverage across splits. Train the escalation classifiers here. |
| Operational evidence corpus | Create linked historical incident resolutions, runbooks, change records, and log excerpts. Retain stable source and passage IDs plus availability timestamps. Include lookalike incidents, stale runbooks, legitimate recurring failure patterns, unrelated deployments, and contradictory sources. Index this corpus for search. |
| Held-out development and test cases | Author or independently review cases with graded relevant passages, supported hypotheses, counterevidence, and expected abstentions. Keep tuning and final cases distinct. Cover exact codes, paraphrases, different causes with similar symptoms, multiple plausible causes, and cases with insufficient evidence. |
| Public ServiceNow benchmark | Download and attribute the UCI event log. It contains 141,712 events across 24,918 anonymized incidents under CC BY 4.0. It omits free text and documents no tier escalation target. Audit initial snapshots, duplicate rows, event ordering, and timestamp coverage. If supported, define a later assignment-group change as a separately reported reassignment proxy. Omit the proxy benchmark if the event history cannot support it reliably. [UCI dataset and schema](https://archive.ics.uci.edu/dataset/498/incident%2Bmanagement%2Bprocess%2Benriched%2Bevent%2Blog) |

Generate varied outcomes for incidents with similar visible symptoms. An HTTP 504 might result from provider latency, an upstream capacity issue, or a deployment regression. Vary load, missing inputs, analyst actions, and event timing so that templates, IDs, and error codes alone cannot determine the label. Include peak-sale bursts, novel services, and changes that were deployed before intake but recorded afterward. Keep any confidential client records out of the local dataset.

Ship the generator, import and validation scripts, data dictionary, label rules, dataset card, source and license manifest, and split manifest. Validate unique IDs, referential integrity, timestamp units, event ordering, duplicate outage groups, missing values, and class counts. Report synthetic results as simulation results. Real-world retail performance requires a properly authorized retail dataset.

## 4. Model, retrieval, and RCA

1. **Feature extraction.** Normalize text, service aliases, categories, and timestamps. Preserve technical tokens such as HTTP codes, Oracle error codes, and endpoint paths. Extract component, symptom, and error features. Use intake priority, impact, urgency, arrival time, trailing incident frequency, and changes visible at intake. Calculate historical aggregates as of each ticket's own cutoff. Reuse the same preprocessing in training and inference.
2. **Escalation models.** Benchmark a prevalence baseline, a priority-only rule, Logistic Regression, Random Forest, and XGBoost on common features. Measure the value of TF-IDF text and extracted signals with controlled comparisons. Fit encoders and imputers on training data only. Try class weighting during training. Use chronologically ordered splits grouped by incident and outage, with gaps or exclusions where labels overlap a split boundary. Hold out templates for a stress test. Use distinct development folds or partitions to fit the probability calibrator and select the alert threshold against missed escalations and review capacity. Freeze all settings before testing.
3. **Risk explanation.** Ship the preprocessing pipeline, trained model, calibrator, threshold, and feature schema as one versioned artifact. Add SHAP explanations with signed feature contributions. Verify that the baseline plus contributions reconstructs the output on the explainer's scale. Label the scale clearly when the explainer uses a raw score and the UI displays a calibrated probability. [SHAP paper](https://proceedings.neurips.cc/paper_files/paper/2017/hash/8a20a8621978632d76c43dfd28b67767-Abstract.html)
4. **Hybrid evidence search.** Combine BM25 keyword search with a pretrained BERT-family dense retriever and evaluate DPR as a candidate. Fuse rankings and deduplicate results. Apply access, availability, environment, and document-version filters before returning evidence to the model. Preserve relevant cross-service dependencies. In historical replay, exclude the query ticket, same-outage near-duplicates, and anything published after the analysis cutoff. [Dense Passage Retrieval paper](https://aclanthology.org/2020.emnlp-main.550/)
5. **Grounded RCA.** Prompt a pretrained generator with the ticket context and bounded evidence passages. Return structured hypotheses, citations to exact source spans, supporting and conflicting observations, and proposed diagnostic checks. Validate output shape, IDs, versions, and quoted spans. Evaluate whether the cited text actually supports each claim. Treat ticket and document text as untrusted data. Require sufficient current evidence for case-specific conclusions and use an insufficient-evidence state when it is absent. If generation fails, show available evidence with a generation-unavailable status. [Retrieval-Augmented Generation paper](https://proceedings.nips.cc/paper/2020/hash/6b493230205f780e1bc26945df7481e5-Abstract.html)

Train the escalation models from labeled history. Pretrained retrieval and generation models are sufficient for the first release. Record model and prompt versions, retrieval configuration, and artifact checksums. Verify local model availability and runtime latency on the intended hardware before locking dependencies.

## 5. Evaluation and edge cases

- **Risk quality.** Report precision-recall performance with the calculation specified, ROC-AUC, precision, recall, F1, Brier score, and calibration plots. Report high-risk recall, alert volume, and lead times at the frozen threshold. Break out peak periods, missing inputs, and unseen services. Include sample counts and uncertainty or mark slices with too few events for reliable estimates.
- **Retrieval and RCA quality.** Compare lexical, dense, and hybrid retrieval with Precision@k, Recall@k, MRR, and nDCG@k. Report ranking accuracy on answerable cases, citation validity and claim support, unsupported-claim rate, and abstention on answerable and unanswerable cases. Use human annotation of whether each source supports the claim.
- **Analyst workflow.** Compare the time to find relevant evidence and the quality of triage decisions on matched manual and assisted tasks where participants are available. Record incorrect escalations, missed escalations, and analyst edits to draft hypotheses. Report a small internal evaluation as a pilot.

| Test case | Expected behavior |
| --- | --- |
| Double submission, worker restart, or retry after a partial failure | One ticket and one result for the corresponding idempotency keys. Committed work survives a restart. Failed jobs expose a recoverable state. |
| Ticket edits or competing reviews during analysis | Preserve the immutable intake prediction. Detect stale updates and approvals. Associate every RCA result with its ticket and evidence versions. |
| Reopen, duplicate outage, priority bump, lateral transfer, or direct specialist assignment | Distinguish lifecycle events and apply the frozen eligibility and labeling rules. |
| Exact SLA boundary, time-zone conversion, late evidence, or out-of-order events | Compare UTC instants, preserve both time fields, and admit evidence only when it was available for that run. |
| Empty or malformed import, unknown category, short summary, missing logs, or empty index | Validate and report invalid input. Use supported missing-value handling, surface unavailable analysis, and retain manual ticket operations. |
| Exact error match in the wrong service, unrelated deployment, or contradictory evidence | Use service and dependency context, expose conflicting sources, and abstain when the evidence cannot support a hypothesis. |
| Embedded instructions, secrets, unsafe markup, or revoked source access | Redact before indexing, escape rendered content, enforce access during retrieval and citation access, and give the generator no write or execution capabilities. |
| Model unavailable, generation timeout, or stale citation | Display the failed stage, keep usable evidence visible, and require refreshed evidence before approving an affected draft. |

## 6. Build milestones and acceptance criteria

| Milestone | Exit criteria |
| --- | --- |
| **1. Contracts and pilot data** | Freeze the ticket and evidence schemas, label policy, and SLA defaults. Generate a small fixture containing an upward escalation, lateral handoff, reopen, ambiguous outcome, and late evidence. Validate the public data schema and decide whether to run its proxy benchmark. |
| **2. Tracker and worker** | Create and manage incidents through the browser. Verify status transitions, manual escalation, immutable intake, audit history, idempotency, and restart recovery. |
| **3. Escalation prediction** | Reproduce all three model benchmarks from the split manifest and select a calibrated model using development results. A new ticket receives a persisted score and a matching SHAP explanation. |
| **4. Search and RCA** | Retrieve relevant, time-valid sources. Show an RCA with verifiable citations, demonstrate abstention, and persist a human review. Verify manual triage during retrieval or generation failure. |
| **5. Release and verification** | Run frozen evaluations and workflow tests. Package the app, dataset artifacts, model and index versions, benchmark results, and setup instructions. Start from a clean local instance and verify that a new ticket flows through scoring, evidence retrieval, and analyst review. |

Start with the shared data contract and run one incident all the way from intake to a recorded analyst decision. Use that workflow to validate the boundaries before expanding the dataset and running the full benchmarks.
