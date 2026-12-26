# Operator Sales Desk — TRP2 Week 3: The Operator Agent

A persistent, schema- and registry-driven multi-agent sales operator that turns a developer's Week 2 **Verified Delivery Harness** (and additional registered products) into an autonomous pilot sales business over multi-week cycles under strict owner limits.

## Key Features
- **Schema & Registry Driven (Zero Business Logic in Code):** Owner rules (`registries/owner/abuko.yaml`), registered products (`registries/products/verified-delivery-harness.yaml` and `registries/products/spec-audit-sprint.yaml`), specialist agents (`registries/agents/`), and load-on-demand skills (`registries/skills/`) are validated with strict Pydantic v2 (`ConfigDict(extra="forbid")`) and run by one shared executor loop (`operator_agent/executor.py`).
- **Two Registered Products, Zero Code Changes:** Product #1 (`verified-delivery-harness`, Factory contract v1, backed by real Week 2 repo evidence) and Product #2 (`spec-audit-sprint`, `owner_console_sprint`) run end-to-end through the exact same agents.
- **Context Architecture & Commitment-Preserving Compaction:** Single-source fresh reads for prices/rules every turn, per-agent token budgets, strict cross-prospect isolation, untrusted-reply `<untrusted_prospect_reply>` fencing, and protected pinned commitments across compaction.
- **Durable 3-Scope Memory & Exact-Once Crash Recovery:** SQLite WAL (`synchronous=FULL`) stores `prospect`, `work`, and `business` memory with `source`, `timestamp`, `replaced_by`, and `forget_prospect()`, plus checkpoint-backed `idempotency_key` deduplication across restarts.
- **4-Tier Policy Gate & Instant Kill Switch:** Deterministic enforcement (`act`, `act_and_tell`, `wait_for_approval`, `never`) blocking opt-out contact, external domains, unbacked claims, unapproved discounts, cadence overages, small-company pre-approval actions, and any action while the kill switch is engaged.
- **Live Sim Hours `operator@1.0.0` Adapter:** Production HTTPS Streamable MCP endpoint (`simhours_https.py`, Standard Webhooks HMAC verification) + Relay transport (`simhours_relay.py`), schema-aware MCP world client (`mcp_client.py`), and deterministic safety/outage-recovery controller (`market_week_brain.py`), validated to **100/100 (`High`)** on both Sim Hours **Market Week Practice** and **Staff Hold-out Final Run** (`22/22` cases, `100` across all 5 axes).

## Framework & Models
- **Framework:** Custom lightweight Python executor + Pydantic v2 strict schemas + SQLite WAL persistence + PyYAML registries + FastAPI/httpx Streamable HTTP MCP server (zero black-box orchestration magic; every token, policy check, and checkpoint is auditable).
- **LLM Gateway & Multi-Provider Failover (`operator_agent/llm_gateway.py`):**
  - Local 4-week sales cycle & evals (OpenRouter): `openai/gpt-4.1-mini` (`lead-orchestrator`, `conversation-agent`) and `google/gemini-2.5-flash-lite` (`research-agent`, `outreach-agent`, `pilot-delivery-agent`).
  - Live Sim Hours Market Week runs: Direct Google Gemini API (`gemini-3-flash-preview` → `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite`) with per-model `429`/`503` cooldown circuit breakers and automatic OpenRouter fallback (`openai/gpt-4.1-mini` / `google/gemini-2.5-flash-lite`).

## Quick Start

### 1. Environment Setup
Create a `.env` file in the repository root (never commit `.env`):
```env
OPENROUTER_API_KEY=your_openrouter_key_here
# Optional for live Sim Hours Market Week HTTPS endpoint:
GEMINI_API_KEY=your_gemini_key_here
SIMHOURS_OPERATOR_SIGNING_SECRET=whsec_your_endpoint_secret
```
Install dependencies (Python 3.11+):
```bash
pip install pydantic pyyaml pytest fastapi httpx uvicorn standardwebhooks
```

### 2. Run the `pass^3` Eval & Architecture Ablation Suite
```bash
python scripts/run_evals.py --k 3
# (Add --offline to run deterministic checks without API calls)
```

### 3. Run the 4-Week Compressed Sales Cycle (32 Teams, Both Products)
```bash
python scripts/run_sales_week.py
```
Outputs: `traces/sales_week.jsonl`, `traces/mail_sandbox.jsonl`, `traces/sales_week_summary.json`, and `memory/week1.json`..`memory/week4.json`.

### 4. Re-Generate & Reconcile All Reports
```bash
python scripts/generate_reports.py
pytest -v
```

### 5. Run the Live Sim Hours `operator@1.0.0` HTTPS Endpoint (Optional)
```bash
python -u operator_agent/simhours_https.py
# Expose port 8787 over HTTPS (e.g., Cloudflare Tunnel) and register /mcp under operator@1.0.0
```

## Repository Structure
- `operator_agent/` — Core engine (`schemas.py`, `registry.py`, `memory_store.py`, `context_assembler.py`, `policy_gate.py`, `llm_gateway.py`, `delivery_channels.py`, `executor.py`) plus live Sim Hours `operator@1.0.0` adapters (`mcp_client.py`, `market_week_brain.py`, `simhours_https.py`, `simhours_relay.py`).
- `registries/` — Owner (`abuko.yaml`), Products (`verified-delivery-harness.yaml`, `spec-audit-sprint.yaml`), Agents (`base/prospect-facing.yaml` + 5 agents), Skills (`5 SKILL.md` folders).
- `market/` — 32 simulated prospect teams (`prospects.yaml`), `.sandbox.test`-only `mail_sandbox.py`, simulated `owner_script.py`.
- `memory/` — End-of-week 3-scope memory snapshots (`week1.json`..`week4.json`).
- `traces/` — Complete JSONL step traces, sandboxed mail log, and run summary.
- `evals/` — Repeated-trial (`pass^3`) before/after results (`eval_results.json`) and single-vs-multi-agent ablation (`architecture_ablation.json`).
- `OFFER.md`, `RULES.md`, `ARCHITECTURE.md`, `CONTEXT.md`, `FAILURES.md`, `RESULTS.md`, `AUTONOMY.md`, `CLAIMS.md` — Reconciled project documentation.
- `tests/` — Unit, safety, crash-recovery, and strict doc-to-artifact reconciliation tests.

## Credit & Attribution
- **Original work (this repository):** All code under `operator_agent/`, `market/`, `registries/`, `scripts/`, `tests/`, and generated reports was authored for TRP2 Week 3.
- **Reused prior work (our Week 2 repository):** Product #1's evidence files, Factory contract v1 order semantics, and Sim Hours Relay transport conventions reference and reuse concepts from our Week 2 repository (`https://github.com/Abukoking94/verified-delivery-harness`, commit `5460c17`).
- **Open-source libraries & conceptual references:** Pydantic v2, PyYAML, pytest, SQLite WAL, FastAPI/httpx; architectural patterns informed by Anthropic Context Engineering (2025), Agent Skills (2025), Feng et al. (2025) Levels of Autonomy, Greshake et al. (2023) Indirect Prompt Injection, and τ-bench `pass^k` (2024).
