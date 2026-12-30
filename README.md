# ProcureAI: Procurement Contract-Compliance Agent

The data is synthetic and the stakeholders are simulated.

**Product docs:** [Business requirements](docs/business_requirements_and_feasibility.md) · [UAT plan and results](docs/uat_plan_and_developer_results.md) · [Adoption and pilot plan](docs/user_enablement_and_adoption.md) · [Live demo](https://procureai-compliance-demo.streamlit.app/)

**[Open the live demo](https://procureai-compliance-demo.streamlit.app/)**

[https://procureai-compliance-demo.streamlit.app/](https://procureai-compliance-demo.streamlit.app/)

[![Live ProcureAI demo: executive overview with verified exposure and policy charts, then Data Ingestion, the compliance audit workbench and saved brief, and the human review queue.](docs/demo/procureai-demo.gif)](https://procureai-compliance-demo.streamlit.app/)

[![CI](https://github.com/FrannyBrave/procure.ai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/FrannyBrave/procure.ai/actions/workflows/ci.yml)
[![Tests](https://img.shields.io/badge/tests-124%20passing-2ea44f)](tests/)
[![License: view-only, all rights reserved](https://img.shields.io/badge/license-view--only%20%C2%B7%20all%20rights%20reserved-lightgrey)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](.github/workflows/ci.yml)
[![Streamlit](https://img.shields.io/badge/Streamlit-app-FF4B4B?logo=streamlit&logoColor=white)](app.py)
[![Claude API](https://img.shields.io/badge/Claude_API-Anthropic-d97757)](requirements.txt)
[![MCP](https://img.shields.io/badge/MCP-stdio%20server-111111)](mcp_server.py)
[![SQLite](https://img.shields.io/badge/SQLite-read--only-003B57?logo=sqlite&logoColor=white)](agent/db.py)

**The problem**

Purchase orders and invoices drift from contract terms, and manual checks are slow and rare.

**Who it's for**

Procurement and accounts payable compliance teams who need to catch contract drift on invoices and POs without reviewing every record by hand.

**What I built**

An AI agent investigates purchase orders, invoices, and contracts through read-only tools. The same read-only tools are exposed via an MCP server. This is release v0.9.0, with the live demo above and [handover docs](docs/operational_handover.md).

**Key decisions**

Python re-verifies every finding against source records and recalculates the dollar amount. Unverified findings or findings below 0.80 confidence go to a human review queue, and the original finding is never overwritten. The agent cannot access the answer key. I chose to slow the agent down with verification and human review because a missed or false dollar finding costs more trust than speed saves.

**Proof it works**

Three saved baseline audits found all 26 planted issues with no false positives, and a fresh benchmark found 10/10. There are 124 offline tests plus an eval gate in CI. Developer UAT passed 17/17, and owner UAT passed 7/7.

## Screens

![Overview dashboard on the synthetic procurement baseline.](docs/screenshots/01_overview_dashboard.png)

| Ingestion | Compliance audit | Human review |
| --- | --- | --- |
| ![CSV ingestion and validation.](docs/screenshots/02_data_ingestion.png) | ![Compliance audit results.](docs/screenshots/03_compliance_audit.png) | ![Human review queue with the original finding preserved.](docs/screenshots/04_human_review_queue.png) |

| Operational monitoring | Evaluations |
| --- | --- |
| ![Operational monitoring by execution mode.](docs/screenshots/05_operational_monitoring.png) | ![Labeled evaluation results.](docs/screenshots/06_evaluations.png) |

Walkthrough for a hiring-manager demo: [docs/demo_script.md](docs/demo_script.md).

## What it checks

| Issue | What fails |
| --- | --- |
| `price_above_contract` | A PO unit price sits above the contracted rate with no signed amendment. |
| `off_contract` | Spend goes to a non-contracted supplier in a category an active agreement already covers. |
| `expired_contract` | A PO is issued against an expired contract that does not auto-renew. |
| `invoice_po_mismatch` | An invoice exceeds the PO quantity or unit price. |
| `duplicate_invoice` | More than one invoice is submitted for the same PO, supplier, and amount. |
| `missed_rebate` | Quarterly spend clears a contractual threshold and the credit is past due. |

## How an audit runs

```mermaid
flowchart LR
    U["Buyer or analyst"] --> UI["Streamlit app"]
    UI --> D["Validated CSVs and read-only SQLite"]
    UI --> A["Claude agent or offline checks"]
    D --> A
    A --> V["Deterministic verification"]
    V --> R["Human review and reports"]
    R --> O["Session-isolated operational records"]
```

The model proposes. Code checks the money.

1. **Investigate.** [`agent/loop.py`](agent/loop.py) is a hand-written tool loop (no orchestration framework). The default model is `claude-opus-5-5` at effort `medium`. Budgets live only in [`agent/config.py`](agent/config.py): 60 tool calls, $3.00, and 2 retries on transient `429` / `5xx` / timeout / network errors. The SDK's own retries stay off so those retries do not multiply.
2. **Seven strict tools** in [`agent/tools.py`](agent/tools.py): `describe_schema`, `run_sql`, `list_contracts`, `get_contract`, `get_contract_terms`, `record_finding`, `draft_supplier_email`. Supplier email is a draft saved for a buyer. Nothing is sent.
3. **Re-check every finding** in [`agent/verify.py`](agent/verify.py) against SQLite and [`data/contracts/terms.json`](data/contracts/terms.json): the records exist, the policy conditions hold, and the dollar amount matches. `amount_mismatch` and `not_supported` go back to the agent. A verified finding under 0.80 confidence still goes to the review queue.
4. **Keep the original.** Findings are written once. Reviewers append `approved`, `rejected`, or `pending` with a self-declared id, a UTC timestamp, and a note. Reports export Markdown and formula-safe CSV.

Contracts are markdown (`data/contracts/C01.md`–`C10.md`), mixing tables and prose. [`agent/extract_terms.py`](agent/extract_terms.py) turns them into structured terms. On the committed extraction eval that pass checked 108 fields with no errors ([`results/extraction_eval.json`](results/extraction_eval.json)).

### Read-only database boundary

[`agent/db.py`](agent/db.py) keeps the agent off writable state and off the answer key:

1. Path checks refuse symlinks, `procureai_ops.db` / `ops.db`, `data/answers/`, any file that is not `procurement.db`, and snapshots outside the authorized directory.
2. The connection opens with SQLite URI `mode=ro` and `PRAGMA query_only`.
3. `guard_sql()` allows one `SELECT` or `WITH ... SELECT` and rejects write and admin keywords.
4. Queries time out at 5 seconds and return at most 200 rows.

Public demo mode is fail-safe. `PROCUREAI_PUBLIC_DEMO` and `AGENT_DISABLE_LIVE` are read from the environment and from Streamlit secrets. `1` / `true` / `yes` / `on` enable a flag. An unrecognized value is treated as enabled. A restrictive value in either source stays restrictive. [`agent/loop.py`](agent/loop.py) raises `PermissionError` before it builds a client when live execution is off or the API key is missing.

Uploaded batches are validated in [`services/ingestion.py`](services/ingestion.py) (UTF-8, 5 MB, 10,000 rows, required columns, ISO dates, `amount ≈ qty × unit_price`, primary keys, and foreign keys to baseline suppliers `S01`–`S15` and contracts `C01`–`C10`), then compiled into a read-only snapshot. Operational state sits in a separate SQLite file: `state/procureai_ops.db` locally, or a per-session temp database when `PROCUREAI_PUBLIC_DEMO=1`.

Monitoring in [`services/metrics.py`](services/metrics.py) keeps `live`, `deterministic_precheck`, and `historical_demo` separate, so replay cost stays out of paid API cost. Gross verified exposure is the sum of verified findings. The overlap-adjusted figure groups findings that share a PO, parent `po_id`, or rebate key and counts each group at its largest finding. That figure is a conservative estimate.

## Application

[`app.py`](app.py) is eight workflows:

| Workflow | What a user does |
| --- | --- |
| Overview Dashboard | Exposure, findings, review backlog, and which execution mode produced them. |
| Data Ingestion | Templates, the synthetic sample, validation, and a read-only snapshot. |
| Compliance Audit | Offline deterministic pre-check, historical AI replay, or a live Claude audit when a private key is configured. |
| Ask (Spend Q&A) | A question answered from SQL, with the tool trace. |
| Human Review Queue | Approve, reject, or leave pending. The original finding stays as recorded. |
| Audit History | Filter runs by execution mode and export again. |
| Operational Monitoring | Duration, tokens, tool calls, errors, review backlog, and cost by mode. |
| Evaluations | Labeled precision, recall, Q&A, and extraction results, kept off the live metrics. |

## Evaluations

Scores below are on synthetic data. They are the regression baseline for this dataset. Answer keys are committed under `data/answers/` for scoring and tests. Agent tools refuse that directory.

| Run | Result | Where |
| --- | --- | --- |
| Historical audit, 3 saved runs, `claude-opus-5-5`, effort `medium` | 26/26 planted issues, precision 1.00, recall 1.00, F1 1.00, $74,037.25, 0 false positives. Mean cost $0.44 ($0.42–$0.47), mean duration 117.3s (114.1–119.0s). | [`results/eval_20261121_120857.json`](results/eval_20261121_120857.json) (score summaries; raw findings from these three runs are not in the file) |
| Q&A on the same baseline | 10/10 | same file |
| Contract extraction | 108/108 fields, accuracy 1.00 | [`results/extraction_eval.json`](results/extraction_eval.json) |
| Fresh 63-record batch, one saved live audit `audit-20261128-174748-c75f` | 10/10 across all six policies, precision 1.00, recall 1.00, F1 1.00, $23,936.00, 64.0s, $0.2384, 22 tool calls | [`results/fresh_benchmark_eval_20261128.json`](results/fresh_benchmark_eval_20261128.json) |
| Same session, constrained ask `ask-20261128-174852-e24e` | Named Brightway Facility Services at $11,900 and stopped at `budget_exhausted` ($0.2188) | same file |

Offline, with no API calls, re-verify the committed artifacts and fail the process if verified precision or recall drops below 1.0 or the dollar totals move:

```bash
python evals/run_eval.py --reproduce --check-gates
```

That command re-checks [`results/demo_audit.json`](results/demo_audit.json) against `data/procurement.db` and the fresh-benchmark findings against a snapshot rebuilt from [`benchmarks/manual_review/`](benchmarks/manual_review/). On the current tree both gates pass: historical demo 26/26 verified at $74,037.25, fresh benchmark 10/10 verified at $23,936.00.

Live evals (`--audit-runs`, `--qa`) call the API and spend money. The commands above do not.

Automated checks, all offline:

- **124 tests** passed under `pytest -q` on Python 3.12 with `PROCUREAI_PUBLIC_DEMO=1` and `AGENT_DISABLE_LIVE=1` (2.78s, no API calls). CI runs the same suite.
- **17/17** developer UAT scenarios in [docs/uat_plan_and_developer_results.md](docs/uat_plan_and_developer_results.md).
- **7/7** portfolio-owner workflows in [docs/owner_uat_walkthrough.md](docs/owner_uat_walkthrough.md).
- Hosted checks for the public demo are recorded in [docs/deployment.md](docs/deployment.md).
- CI also runs Ruff and `pip-audit --strict --ignore-vuln CVE-2026-137940` (unpatched upstream Pillow `ImageMath`/TIFF advisory unused here). A dated dependency scan (2026-11-28, 78 packages, 0 known CVEs in that environment) is in [docs/dependency_security_assessment.md](docs/dependency_security_assessment.md).

The ROI write-up pairs those measured scores with an explicitly hypothetical manual-review scenario. Measured labor savings and recovered cash are outside what that document claims. See [docs/benchmark_methodology_and_roi_framework.md](docs/benchmark_methodology_and_roi_framework.md).

## Delivery documents

| Document | Use |
| --- | --- |
| [Business requirements and feasibility](docs/business_requirements_and_feasibility.md) | Personas, as-is / to-be, requirements, risks. Simulated stakeholders. |
| [Technical implementation plan](docs/technical_implementation_plan.md) | Architecture and build notes. |
| [Monitoring, reliability, and security](docs/monitoring_reliability_and_security.md) | Telemetry, retries, and the security controls. |
| [User enablement and adoption](docs/user_enablement_and_adoption.md) | Workflow guide and a proposed 30-day pilot. |
| [Operational handover](docs/operational_handover.md) | Ownership, config, health checks, incidents. |
| [Deployment](docs/deployment.md) | Streamlit Community Cloud settings for the public demo. |
| [UAT plan and developer results](docs/uat_plan_and_developer_results.md) | 17 developer scenarios. |
| [Owner UAT walkthrough](docs/owner_uat_walkthrough.md) | 7 owner workflows. |
| [Demo script](docs/demo_script.md) | 3–5 minute walkthrough. |

## Setup

Requires Python 3.12 (the version in CI and the Docker image). The baseline database, contracts, and `terms.json` are already in the tree.

```bash
git clone https://github.com/FrannyBrave/procure.ai.git
cd procure.ai
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Public demo, no API key. Session storage is temporary:

```bash
PROCUREAI_PUBLIC_DEMO=1 .venv/bin/streamlit run app.py
```

Private mode. Live Claude runs when `ANTHROPIC_API_KEY` is set to a real key and both safety flags are off or unset. Copy the example and keep the file private:

```bash
cp .env.example .env
chmod 600 .env
# set ANTHROPIC_API_KEY in .env
.venv/bin/streamlit run app.py
```

Optional regeneration. `data/generate.py` rebuilds the synthetic baseline, including the answer key. `python -m agent.extract_terms` re-extracts terms and calls the API.

```bash
.venv/bin/pytest -q
.venv/bin/python evals/run_eval.py --reproduce --check-gates
.venv/bin/python -m agent.loop ask "Which supplier overcharged us the most?"
.venv/bin/python -m agent.loop audit
```

`ask` and `audit` call the API. Defaults are in [`agent/config.py`](agent/config.py) (`--model`, `--effort`).

CI on push to `main` or `feat/*`, and on pull requests to `main`, runs Ruff, pytest, the offline eval gate, and `pip-audit --strict --ignore-vuln CVE-2026-137940`. See [`.github/workflows/ci.yml`](.github/workflows/ci.yml).

Docker image: Python 3.12, non-root user, `PROCUREAI_PUBLIC_DEMO=1`, `AGENT_DISABLE_LIVE=1`, port 8501.

```bash
docker build -t procureai .
docker run -p 8501:8501 procureai
```

### MCP server

[`mcp_server.py`](mcp_server.py) exposes six read-only tools over stdio for any MCP client (Claude Desktop, Claude Code, or another agent host): `describe_schema`, `run_sql`, `list_contracts`, `get_contract`, `get_contract_terms`, `check_finding`. `check_finding` calls the same verifier as the agent. Transport is local stdio. The hosted Streamlit app is the web UI only.

```json
{
  "mcpServers": {
    "procurement-compliance": {
      "command": "/path/to/procure.ai/.venv/bin/python",
      "args": ["/path/to/procure.ai/mcp_server.py"]
    }
  }
}
```

```bash
.venv/bin/python mcp_server.py
```

## Limitations

- Evaluation data is clean and synthetic: 457 transactional rows on the baseline (235 purchase orders, 220 invoices, 2 credits) and a 63-row fresh batch (30 purchase orders, 31 invoices, 2 credits). Fuzzy vendor names, partial deliveries, credit memos, and price-escalation clauses are outside that set.
- CSV upload must reference baseline suppliers `S01`–`S15` and contracts `C01`–`C10`. The UI does not ingest new contract PDFs.
- Reviewer ids are self-declared strings. There is no SSO or role-based access control.
- Streamlit Community Cloud disk is ephemeral. Session SQLite lasts for the life of the container. The demo re-seeds historical runs from `results/demo_*.json` after a restart.
- `max_cost_usd` is checked after a turn and before the next tool call, so an in-flight streaming turn plus the wrap-up turn can land slightly over the cap.
- Finding scope (policy, supplier, date) and dollar amounts are enforced in code. Read-only `SELECT`s are not filtered to the selected scope. Adversarial text can still affect narrative prose.
- The overlap-adjusted exposure counts each overlapping group at its largest finding. It can sit below the sum of independent impacts inside that group.
- The duplicate-invoice rule flags two or more invoices with the same PO, supplier, and amount. A legitimate split shipment of the same value lands in the same queue for a person to clear.
- Findings are immutable because no code path updates them. The database has no trigger enforcing that.
- The fresh live number is one saved run. The three historical audit numbers survive as score summaries.
- Upload limits are 5 MB per file and 10,000 rows.

## License

ProcureAI is public for viewing and evaluation as a portfolio project. Copyright (c) 2026 Francesca Djoufack (GitHub: [FrannyBrave](https://github.com/FrannyBrave)). All rights reserved.

No permission is granted to copy, modify, distribute, sublicense, or use it commercially without written permission from the author. See [LICENSE](LICENSE).
