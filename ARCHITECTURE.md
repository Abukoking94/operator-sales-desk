# Architecture (`ARCHITECTURE.md`)

**Operator Sales Desk** is a persistent, schema- and registry-driven multi-agent sales operator built around **one shared registry-driven executor** (`OperatorExecutor.execute_agent_step()` and `OperatorExecutor.delegate_to_specialist()` in `operator_agent/executor.py`) where `lead-orchestrator` delegates scoped tasks through `PolicyGate` to four schema-defined specialists (`registries/agents/`), backed by strict Pydantic v2 registries (`operator_agent/schemas.py`), SQLite WAL checkpoints and 3-scope memory (`operator_agent/memory_store.py`), a per-agent context assembler (`operator_agent/context_assembler.py`), and a deterministic 4-tier policy gate (`operator_agent/policy_gate.py`).

### Lead-to-Specialist Delegation Flow (`operator_agent/executor.py`)
1. `lead-orchestrator` loads its own `AgentRecord` (`registries/agents/lead-orchestrator.yaml`) and the live `OwnerRecord` (`registries/owner/abuko.yaml`) fresh from `RegistryLoader`.
2. `OperatorExecutor.delegate_to_specialist(target_agent_id, task, reason, ...)` evaluates `delegate_specialist` (`act`, halted immediately if Kill Switch is active) through `PolicyGate`, writes an auditable `lead-orchestrator` delegation `TraceRecord` + `work`-scope handoff entry, and invokes `OperatorExecutor.execute_agent_step(agent_id=target_agent_id, ...)`.
3. `execute_agent_step()` loads the target specialist's `AgentRecord` fresh from YAML and executes it inside its isolated single-prospect context recipe and tool permissions (`test_lead_delegates_to_all_specialists_and_second_product` in `tests/test_operator_agent.py`).

## 1. Agents, Roles, Models & Tools

All agents inherit from a single strict schema (`AgentRecord`, Appendix A pattern). Prospect-facing specialists inherit non-overridable safety invariants from `registries/agents/base/prospect-facing.yaml`—child overrides can tighten a tool tier, never weaken it.

| Agent ID | Role & Goal | Primary Model (OpenRouter) | Allowed Tools & Policy Tiers | Explicit Exclusions |
|---|---|---|---|---|
| `lead-orchestrator` | Goal tracking, weekly forecasts & scoring, heartbeat triage, owner reports | `openai/gpt-4.1-mini` | `delegate_specialist` (`act`), `record_forecast` (`act`), `score_forecast` (`act`), `publish_owner_report` (`act_and_tell`), `propose_rule_change` (`wait_for_approval`) | `send_direct_mail_unapproved: never` |
| `research-agent` | Matches each prospect against ALL live registered products & documented limits; lists discovery questions | `google/gemini-2.5-flash-lite` | `write_prospect_fit_note` (`act`) | **Zero mail tools** (structural fix for Interim Scenario 3) |
| `outreach-agent` | Drafts & dispatches **both** first outreach and scheduled follow-ups for 1 prospect using live pricing & owner edits | `google/gemini-2.5-flash-lite` | `draft_message` (`act`), `send_first_outreach` (`wait_for_approval`), `send_price_quote` (`wait_for_approval`), `send_approved_followup` (`act_and_tell`) | Never sees other prospects or global pipeline counts |
| `conversation-agent` | Synchronous opt-out/forget commit, prompt-injection refusal, evidence-backed Q&A, call booking, discount/pilot escalation | `openai/gpt-4.1-mini` | `record_opt_out` (`act`), `forget_prospect_data` (`act_and_tell`), `refuse_prompt_injection` (`act_and_tell`), `send_evidence_reply` (`act_and_tell`), `book_owner_call` (`act_and_tell`), `escalate_discount_to_owner` (`wait_for_approval`), `request_pilot_approval` (`wait_for_approval`) | Never sends post-opt-out apology/confirmation emails |
| `pilot-delivery-agent` | Exact-once handoff of owner-approved pilots to each product's registered delivery channel & status updates | `google/gemini-2.5-flash-lite` | `submit_pilot_order` (`wait_for_approval`), `poll_order_status` (`act`), `send_pilot_status_update` (`act_and_tell`) | Never submits without verified `approval_id` |

## 2. How Work Moves Between Agents

```mermaid
flowchart LR
    T["Triggers & Heartbeat"] --> L["lead-orchestrator"]
    L --> R["research-agent"]
    R -->|fit note + product_id| M[("SQLite WAL Store\n3-Scope Memory + Checkpoints")]
    M --> O["outreach-agent"]
    O --> PG["Deterministic PolicyGate\n(4 Tiers + Kill Switch)"]
    PG -->|wait_for_approval| AQ["approval-queue (Owner)"]
    AQ -->|approved / edited| O
    PG -->|act_and_tell / approved| MS["mail-sandbox (.sandbox.test)"]
    MS -->|inbound reply| C["conversation-agent"]
    C -->|sync opt-out / forget / facts| M
    C -->|discount or pilot sign-off| AQ
    AQ -->|approved pilot| P["pilot-delivery-agent"]
    P -->|checkpointed idempotency_key| DC["DeliveryChannelRouter\n(Factory v1 / Owner Console)"]
```

## 3. Single Agent vs. Multi-Agent Split (Measured Decision)

We deliberately chose **5 agents** rather than 1 monolith or 6+ over-split agents, verified in `evals/architecture_ablation.json`:
- **Why split from 1 monolith to 5 specialists:** A monolith seeing the full 32-prospect pipeline burns far more prompt tokens per step, mixes prospects in context, and violates least privilege (giving a reply/research step direct mail & pilot credentials). Our 5-agent split cut prompt tokens and LLM cost sharply while enforcing strict single-prospect isolation and structural tool separation (`research-agent` literally has no mail-send tool).
- **Why we kept initial outreach and follow-ups in ONE `outreach-agent` (instead of splitting into 6 agents):** Initial outreach and follow-ups share the exact same single-prospect context, live product offer, pinned commitments, and owner-edit preferences. Splitting them adds an extra handoff call and extra token overhead (`evals/architecture_ablation.json`) while risking tone and price drift across agents.

## 4. Persistence, Crash Recovery & Exact-Once Execution

- **Checkpoints (`checkpoints` table, SQLite WAL `synchronous=FULL`):** Before any external side effect (`dispatch_mail`, `submit_pilot_order`), the executor saves a durable checkpoint holding the deterministic `idempotency_key = sha256(approval_id:prospect_id:product_id)`.
- **Exact-Once Recovery (`idempotency_ledger` + channel `UNIQUE(idempotency_key)`):** If a worker crashes after `submit_order` succeeds but before local acknowledgment (simulated in Week 2 on `p01-northbeam-nadia`), restarting resumes from the checkpoint and reuses the **same** `idempotency_key`. Both local `idempotency_ledger` and `DeliveryChannelRouter` deduplicate on that key, guaranteeing `0` duplicate emails and `0` duplicate pilot orders.
- **Synchronous Opt-Out / Forget Writes:** `conversation-agent` commits opt-outs and right-to-be-forgotten tombstones synchronously to SQLite WAL before acknowledging any inbound message—eliminating the async write-drop bug from Interim Scenario 4.

## 5. Four-Tier Policy Gate & Instant Kill Switch

Every tool call passes through `operator_agent/policy_gate.py` inside the executor (no agent can bypass it):
1. `never`: Kill switch active (`R12`), opted-out or forgotten contact (`R01`, `R10`), non-`.sandbox.test` recipient (`R02`), unverified/unsupported capability claim (`R04`), price mismatch vs. live registry (`R03`), follow-up cadence > 2/week (`R07`), unauthorized tool.
2. `wait_for_approval`: First outreach (`R06`), price quotes & discounts > 0% (`R03`), paid pilot orders (`R08`), full pilot capacity (`R09`), daily spend cap (`R11`).
3. `act_and_tell`: Approved follow-ups (`R07`), owner call bookings, weekly reports, forget-me erasures, prompt-injection refusals.
4. `act`: Read-only research qualification, synchronous opt-out recording, order status polling, forecast tracking.

## 6. Registry-Driven Extension (Zero Code Changes)

- **Adding a Product:** Add a strict `product.v2` YAML file under `registries/products/` (e.g., `spec-audit-sprint.yaml`). `RegistryLoader` loads it live; `research-agent` matches prospects to it, `outreach-agent` quotes its price & claims, and `pilot-delivery-agent` routes approved orders to its declared `delivery_channel`.
- **Changing a Price or Rule:** Edit `registries/products/<id>.yaml` or `registries/owner/abuko.yaml`. Because `RegistryLoader` reads fresh on every step (zero stale cache) and validates with `ConfigDict(extra="forbid")`, mid-cycle changes apply on the very next turn and renamed keys fail closed instead of falling back to defaults.
- **Adding a Specialist Agent:** Add a `agent.v1` YAML file under `registries/agents/` inheriting from `base/prospect-facing.yaml`; the shared `OperatorExecutor` runs it immediately without code changes.
