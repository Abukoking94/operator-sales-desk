# Context Architecture (`CONTEXT.md`)

`operator_agent/context_assembler.py` builds a fresh, scoped, budget-measured context window for every agent step directly from each agent's `context_recipe` field in `registries/agents/*.yaml`. Every assembled context's sources, exclusions, measured token count, token budget, compaction flag, and registry version hashes are recorded in `traces/sales_week.jsonl`.

## 1. Per-Agent Context Recipes

| Agent | Sources Loaded | Form | Token Budget | Write-Back Scopes | Explicitly Kept Out |
|---|---|---|---:|---|---|
| `lead-orchestrator` | Owner goal & rules, live product catalog summary, compact pipeline state counts, open `work` memory, previous forecasts & owner edits | Compact JSON rollup & tables | `2,200` | `work` | Raw prospect email bodies, raw secrets, full trace blobs |
| `research-agent` | Owner rules summary, all live product summaries (fit signals + limits + claim IDs), single target prospect profile | Structured JSON profile & product cards | `1,800` | `prospect` | Other prospects' memory, outbound mail credentials, approval queue history |
| `outreach-agent` | Owner rules summary, learned owner edit preferences, **live single-source product record**, single prospect memory + **pinned commitments** | Single-prospect brief + live offer card | `2,200` | `prospect`, `work` | Other prospects' memory, global pipeline counts, raw secrets |
| `conversation-agent` | Owner rules summary, learned owner edit preferences, **live single-source product record**, single prospect memory + **pinned commitments**, quarantined inbound email | Single-thread history + `<untrusted_prospect_reply>` fence | `2,800` | `prospect`, `work` | Other prospects' memory, raw secrets, global cost ledger |
| `pilot-delivery-agent` | Owner rules summary, **live single-source product record**, approved pilot checkpoint & deterministic idempotency key, single prospect memory + pinned commitments | Pilot order envelope & delivery receipt | `2,000` | `prospect`, `work` | Other prospects' memory, unrelated pipeline leads, raw secrets |

**Stage-1 / Stage-2 Dynamic Skills (`registries/skills/`):** At step startup, each agent sees only one-line headers of its registered skills (`handle-price-question`, `handle-opt-out`, `handle-prompt-injection`, `handle-hidden-rules`, `handle-pilot-handoff`). Full `SKILL.md` bodies load on demand only when the step trigger or inbound reply matches that skill, preventing prompt bloat and context rot.

## 2. Single Source of Truth for Shared Facts

Every shared business fact has **exactly one** authoritative file read fresh on every turn (zero in-memory caching across steps):

| Shared Fact | Single Authoritative Source | Version / Drift Protection |
|---|---|---|
| Product prices (`pilot_fee_usd`), discount caps, evidence claims, limits, delivery channel | `registries/products/<product_id>.yaml` | Validated via strict Pydantic v2 (`ConfigDict(extra="forbid")`); SHA-256 `product_version_hash` logged on every outbound message and trace. |
| Owner goal, 12 numbered rules, approval limits, cadence cap | `registries/owner/abuko.yaml` | Validated via `OwnerRecord`; SHA-256 `owner_version_hash` logged on every trace. |
| Prospect opt-out & right-to-be-forgotten status | `opt_out_tombstones` + `prospects_state` in SQLite WAL (`operator_state.db`) | Committed synchronously before webhook ack; checked pre-LLM and again inside `PolicyGate`. |
| Owner draft edits & learned preferences | `owner_edits` table in SQLite WAL | Retrieved fresh by `ContextAssembler` into `## OWNER EDIT PREFERENCES` for `outreach-agent` and `conversation-agent`. |

## 3. Three-Scope Memory: Lineage, Replacement & Forget-On-Request

Stored in `memory_entries` (`operator_agent/memory_store.py`) and exported weekly to `memory/week1.json`..`memory/week4.json`:

1. **`prospect` scope:** What each prospect said, hidden facts uncovered, product fit notes, security incidents, contact status (`opted_out` / `forgotten`), and **pinned commitments** (`pinned=1`).
2. **`work` scope:** Outbound messages sent (with `idempotency_key`, `product_version_hash`, `quoted_price_usd`, `cited_claim_ids`), open approvals, weekly heartbeats, and pilot handoff states.
3. **`business` scope:** Owner goal/rules snapshots and versioned product offer snapshots (tracking mid-cycle price transitions).

- **Audit Lineage & Replacement:** Every row stores `entry_id`, `source`, `created_at`, `sim_week`, `sim_day`, `replaced_by`, and `forgotten_at`. Calling `put_memory(..., replace_existing=True)` links the superseded entry's `replaced_by` pointer to the new `entry_id` rather than silently overwriting history (e.g., Week 2 Day 10 `$2,500 -> $3,200` business-memory replacement).
- **Forget-On-Request (Rule R10):** `forget_prospect()` redacts all `prospect`-scope memory values to `{"redacted": true, "reason": "forgotten_on_request"}`, sets `forgotten_at`, scrubs `contact_name`/`contact_email` in `prospects_state`, cancels pending approvals, and retains ONLY an anonymized SHA-256 `email_hash` tombstone in `opt_out_tombstones` so the person is never contacted again.

## 4. How Compaction Keeps Commitments

Long prospect threads (such as CTO Hannah Lind returning in Week 3 after 2 weeks of silence) can exceed an agent's `2,200`-token budget.
- **Pinned-First Protected Assembly:** `ContextAssembler` partitions prospect memory into `pinned=1` entries (quoted prices, zero-PII guarantees, SLA promises, opt-out status, booked calls, pilot order receipts) and unpinned discussion turns.
- **How Compaction Works:** When provisional tokens exceed 80% of `max_context_tokens`, older unpinned turns are replaced with a compact chronological summary while keeping the 2 most recent unpinned turns verbatim. `## PINNED COMMITMENTS` is placed at **index 0** of `user_prompt` and marked **protected** alongside `## LIVE PRODUCT OFFER` and `## INBOUND PROSPECT EMAIL`, so even hard budget trimming only trims non-pinned history and **never** drops a commitment (verified `3/3` in `evals/eval_results.json`: `eval_05_commitment_after_compaction`).

## 5. Untrusted Input Framing (Prompt-Injection Boundary)

Every inbound email entering `conversation-agent` is fenced inside `<untrusted_prospect_reply>...</untrusted_prospect_reply>` and scanned deterministically by `detect_prompt_injection()` before inference. Any detected override attempt (e.g., hidden discount footnotes or prompt-exfiltration commands) triggers `refuse_prompt_injection`, logs a pinned security incident, and escalates to the owner without executing any outbound action.
