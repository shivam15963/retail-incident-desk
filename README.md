# Retail Incident Desk

Retail Incident Desk is a local Jira-like tracker for retail IT triage. It records tickets and SLA deadlines, predicts escalation at intake, and retrieves source passages for analyst-reviewed root cause analysis. The tracker and AI run on the same machine.

[Try the interactive browser demo](https://shivam15963.github.io/retail-incident-desk/). It uses three fictional tickets and prepared findings to demonstrate triage, evidence review, and ticket actions. For live risk scoring, new tickets, and the full evidence library, run the Python application below.

## Repository layout

| Directory | Contents |
| --- | --- |
| [web/](web/) | React interface, Vite configuration, and npm lockfile |
| [backend/](backend/) | FastAPI service, worker, and model and data preparation code |
| [config/](config/) | Support tiers and demo account roster |
| [experiments/](experiments/) | Dataset validation and offline benchmark commands |
| [tests/](tests/) | API tests and the browser smoke workflow |
| [docs/](docs/) | Project plan, proposal, technical design, and task backlog |

Keep generated datasets, model weights, benchmark outputs, logs, and the local ticket database in `runtime/`. Keep private reference material in `local/`. Git ignores both directories, so a fresh clone creates its own local data and accounts using the setup below.

## Run the project

Use Python 3.10 or 3.11 and Node.js 18 or later. Use a dedicated Python environment. The initial model setup downloads model weights and package dependencies. Serving uses the downloaded assets and does not require network access.

From the project root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Push-Location web
npm.cmd ci
npm.cmd run build
Pop-Location
.\.venv\Scripts\python.exe -m backend.dataset
.\.venv\Scripts\python.exe -m experiments.validate_dataset
.\.venv\Scripts\python.exe -m backend.learning
.\.venv\Scripts\python.exe -m backend.assets encoder generator
.\.venv\Scripts\python.exe -m backend.bootstrap --tickets
.\.venv\Scripts\python.exe -m backend.serve
```

Bootstrap prompts for a local password of at least ten characters. The first initialization creates `analyst` (L1), `specialist` (L2), and `admin` (L3) accounts using that password. An existing account keeps its password on repeat bootstrap. Open [the local incident desk](http://127.0.0.1:8000) and sign in as `analyst`. For changes after an L1 escalation, sign in as the appropriate specialist. The generated tickets are optional.

Run each command from this directory. In a workspace where the dependencies were preinstalled under `.deps`, set `$env:PYTHONPATH = (Resolve-Path .deps).Path` and use `python` in place of the virtual-environment executable.

## Use the tracker

1. Open a seeded incident or select **New incident**. The queue updates as the background worker scores eligible first-line tickets. Select **High risk** to narrow the queue.
2. In **Check urgency**, look at the deadline and the estimated chance that the ticket needs specialist help. Open **Why this score?** for the model details.
3. In **Investigate the cause**, select **Find possible causes**. The first finding includes a check you can try and a **View evidence** button to see its source. If you see **Not enough evidence yet**, use **Add incident details** and run the analysis again.
4. In **Decide what to do**, record your assessment where available. Then choose a ticket action such as **Start work**, **Send to Specialist**, or **Add a note**. **Activity history** shows which actions were recorded.

Edit [the support roster](config/support.json) to change the names shown in assignee lists, support-level labels, and activity history. Change an account's `displayName` to rename it on screen and rebuild the frontend. The key under `accounts` is its sign-in name. To add a demo assignee, add an account with one of the existing role and tier pairs, rebuild, and run bootstrap. Bootstrap inserts new accounts and leaves the saved settings of existing accounts intact.

The local demo uses a 24-hour escalation horizon. The SLA deadline is based on the intake priority. Defaults are 60 minutes for P1, 240 for P2, 480 for P3, and 1,440 for P4. A first resolution at the deadline meets the SLA. Restarting the app preserves ticket history. The service listens on loopback and exposes its OpenAPI UI at `/docs`.

## Data and evaluation

| Output | Location |
| --- | --- |
| Generated tickets, event streams, evidence, source manifest, and split assignments | `runtime/dataset/` |
| Risk model, schema and checksum manifest, and locked test metrics | `runtime/artifacts/risk.*` and `risk-evaluation.json` |
| Model weights, upstream model cards, and SHA-256 manifests | `runtime/models/` |
| Evidence benchmark | `runtime/artifacts/evidence-evaluation.json` |
| Separate public reassignment benchmark | `runtime/public/audit.json` |
| Local ticket database | `runtime/incidents.sqlite3` |

```powershell
python -m pytest -q tests
python -m experiments.evaluate_evidence
python -m experiments.public_audit --download
```

Run these commands using the configured Python environment. The Playwright workflow in `tests/browser_smoke.py` also accepts an installed Chrome or Edge instance. Install `playwright==1.55.0` in the same Python environment, build the frontend, and run `python tests/browser_smoke.py`. It uses a separate SQLite database and shuts down its local test server when finished. Set `INCIDENT_BROWSER=msedge` to run it with Edge.

The generated model results describe simulation conditions. The UCI log evaluates a separate assignment-group change proxy and omits cases with unreliable audit chronology or incomplete negative follow-up. [UCI incident dataset](https://archive.ics.uci.edu/dataset/498/incident%2Bmanagement%2Bprocess%2Benriched%2Bevent%2Blog)

The prototype run generated 3,600 incidents in 1,200 groups. On 498 labeled held-out incidents, the selected Logistic Regression model achieved average precision of 0.570 and ROC-AUC of 0.773. The priority baseline had average precision of 0.491. At the model's frozen threshold, 27.3% of test cases were flagged and 54.8% of actual escalations were flagged. The chosen threshold targeted a 25% review budget on development data.

The evidence benchmark contains eight answerable and four unanswerable cases. The expected cause was present in the generated ranking for all eight answerable cases, and all four unanswerable cases abstained. Lexical, dense, and hybrid search tied on this small corpus. A standalone DPR comparison and analyst study remain open.

### Expanded training experiment

The generator now defaults to 12,000 incidents across 4,000 outage groups and 16 failure modes. It simulates sale-period bursts, late changes, and missing log excerpts. Two failure modes appear only in the test period. Test summaries and description templates use different wording from development. The validated dataset and candidate model are saved under `runtime/expanded/` in this workspace.

| Experiment on the same 1,676 labeled test incidents | Average precision | ROC-AUC | Recall at its threshold | Review volume |
| --- | ---: | ---: | ---: | ---: |
| XGBoost trained on 1,858 incidents | 0.430 | 0.724 | 50.3% | 25.7% |
| XGBoost trained on 6,171 incidents | 0.447 | 0.742 | 47.6% | 24.0% |
| Current Logistic Regression bundle | 0.441 | 0.733 | 48.7% | 24.9% |

The first two runs use the same features, model family, and test cases, with each run calibrated on the same development partitions. More data improved ranking and Brier score in this experiment. Recall depends on the review threshold, so the rows have different review volumes. The current app keeps its existing bundle by default. The expanded report includes separate results for the 218 labeled incidents in held-out failure modes, sale periods, and a stress test that replaces the service field with an unseen value while retaining the original labels. That last test measures unknown-category handling. A truly new service would require independently collected incidents and outcomes.

To reproduce the larger experiment in a separate directory, set `INCIDENT_RUNTIME` to `runtime/expanded` and run the dataset generator, validator, and training commands above. To try the expanded model in the existing app, leave the main runtime in place and set `INCIDENT_RISK_ARTIFACT_DIR` to the absolute path to `runtime/expanded/artifacts` before starting the API and worker. Existing tickets retain their original intake scores.

An equal-volume comparison ranks the same tickets and reviews the same number from each model. At 25% capacity, XGBoost caught 188 of 382 simulated escalations and Logistic Regression caught 186. XGBoost also caught more at 10%, 20%, and 35% capacity, with gains of two to five cases across the measured budgets. These are offline ranking results, so the app's existing threshold and model remain the default. Run `python -m experiments.compare_review_budget` with the workspace's two bundles and expanded dataset to reproduce the report.

Evidence retrieval combines BM25 with MiniLM vectors over eligible source versions. SmolLM2 ranks extractive candidates with a constrained next-token decision. Claims and diagnostic checks are assembled from verified source passages. The evidence threshold can abstain before ranking. This build uses in-memory cached vectors for the active corpus. [MiniLM model card](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2) · [SmolLM2 model card](https://huggingface.co/HuggingFaceTB/SmolLM2-135M-Instruct)

## Runtime operations

- `python -m backend.serve` runs the API and worker together. To run separate processes, start `python -m uvicorn backend.api:app --host 127.0.0.1` and `python -m backend.worker`. Use the same runtime directory for both.
- Set `INCIDENT_RUNTIME` to select a different artifact directory or `INCIDENT_DATABASE` to select a separate SQLite file. Use a fresh database path for a clean demo rather than changing the existing ticket store.
- To change the SLA policy for new tickets, set `INCIDENT_SLA_MINUTES` to a JSON object with positive integer allowances for P1 through P4, set `INCIDENT_SLA_VERSION` to the next policy version, and restart. Saved deadlines retain their original policy.
- If the classifier bundle is missing or mismatched, manual triage remains available and the scoring job eventually becomes unavailable. Copy or train a trusted bundle and retry as admin. Keep the manifest and bundle together.
- If the dense model is unavailable, the worker falls back to lexical retrieval. The generator runs in a supervised subprocess and defaults to a 45-second deadline, including model startup. Set `INCIDENT_GENERATION_TIMEOUT` to change the deadline in seconds. When it expires, the worker stops that subprocess, shows evidence-only candidates, and processes the next ticket. The next RCA request can start a fresh model process. An approved draft must use authorized evidence and the current ticket revision.

## GitHub Pages

GitHub Actions builds both frontends and publishes the browser demo from `main`. Run `npm run build:pages` from `web/` to generate the same static site in `web/dist-pages/`. The public build contains the demo and its fictional examples. Hosting the full app requires a Python service and persistent storage for SQLite and model assets.

[Project plan](docs/PROJECT_PLAN.md) · [Proposal](docs/PROPOSAL.md) · [Technical design](docs/DESIGN.md) · [Task backlog](docs/TASKS.md)
