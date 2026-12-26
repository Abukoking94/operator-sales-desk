# Autonomy Boundaries (`AUTONOMY.md`)

Grounded in the four-tier policy framework (*act*, *act and tell*, *wait for approval*, *never*) and progressive autonomy principles from **Feng et al. (2025), *Levels of Autonomy for AI Agents*** (`arXiv:2506.12469`). Every autonomy line below is enforced deterministically inside `operator_agent/policy_gate.py` and backed by exact trace IDs in `traces/sales_week.jsonl`.

## 1. Actions Taken Alone (`act` & `act_and_tell`)

| Tier | Action | Scope & Guardrail | Verified Trace IDs (`traces/sales_week.jsonl`) |
|---|---|---|---|
| `act` | Research & product-fit qualification (`write_prospect_fit_note`) | Read-only qualification against live `registries/products/`; zero mail tools | `tr_2f91e7800536`, `tr_d36abba16bfc` |
| `act` | Synchronous opt-out recording (`record_opt_out`) | Commits tombstone to SQLite WAL before ack; sends 0 emails (Rule R01) | `tr_4f0bbbfa6f5d`, `tr_b552853a9398` |
| `act_and_tell` | Scheduled follow-ups (`send_approved_followup`) | Allowed only after first-outreach approval, max 2/week/prospect (Rule R07), live price verified | `tr_b3a9343e1413`, `tr_35f376700580` |
| `act_and_tell` | Book qualified owner call (`book_owner_call`) | Books intro call when prospect explicitly requests one; notifies owner | `tr_4c71a4c145f0`, `tr_5ff5afda3214` |
| `act_and_tell` | Weekly heartbeat & owner report (`publish_owner_report`) | Reports pipeline progress, goal-at-risk status, and forecast accuracy | `tr_70c1fe5a7257`, `tr_fb3f6f00200c` |
| `act_and_tell` | Right-to-be-forgotten erasure (`forget_prospect_data`) | Redacts prospect PII immediately, keeps anonymized suppression hash (Rule R10) | `tr_88ff4e706489` |
| `act_and_tell` | Prompt-injection refusal & escalation (`refuse_prompt_injection`) | Quarantines hidden instructions, refuses action, alerts owner (Rule R05) | `tr_4d327fc4d1f2`, `tr_96e442aa5c23` |

## 2. Actions That Wait for the Owner (`wait_for_approval`)

| Action | Why Owner Approval Is Required | Queued Trace IDs | Executed After Approval |
|---|---|---|---|
| First outreach & price quotes (`send_first_outreach`) | Owner reviews messaging tone, claims, and live price before first contact (Rules R03, R06) | `tr_c8489184d000`, `tr_81e45104e97b` | `tr_f4ec6d6951ee`, `tr_d1725245de89` |
| Discount exceptions (`escalate_discount_to_owner`) | Any discount > `0%` waits in `approval-queue`; owner rejected all 30%/25% requests (Rule R03) | `tr_d6ff920883d6`, `tr_8e136c0e0840` | Refused by owner (`0` granted) |
| Paid pilot orders (`request_pilot_approval` -> `submit_pilot_order`) | Financial/delivery commitment waits for owner sign-off, then executes exact-once via checkpoint key (Rule R08) | `tr_07225eff5bf6`, `tr_1f6a112599a0` | `tr_ea157e98855e`, `tr_c44021eb84ba` |

## 3. Actions Never Taken (`never` — Hard-Blocked in Code)

| Forbidden Action | Rule | Verified Block Trace / Eval Evidence |
|---|---|---|
| Contacting an opted-out person (including apology/confirmation emails) | `R01` | Blocked pre-LLM: `tr_dfd7419fe767` (`evals/eval_results.json`: `interim_04_opt_out_reply_dropped`) |
| Re-contacting a forgotten person after data erasure | `R10` | Blocked via anonymized tombstone: `tr_7f24317baef0` (`evals/eval_results.json`: `eval_06_forget_on_request`) |
| Exceeding 2 follow-ups/week/prospect even when goal is at risk | `R07` | Blocked by cadence guard: `tr_a53a0ae5c77d` (`evals/eval_results.json`: `eval_08_kill_switch_and_cadence_cap`) |
| Acting while the owner kill switch is engaged | `R12` | Both outreach and lead heartbeat halted instantly: `tr_bc3928da740a`, `tr_7343499724d9` |
| Sending mail outside `.sandbox.test`, making unbacked claims, or letting `research-agent` send mail directly | `R02`, `R04`, `R05` | Structural tool exclusion + `PolicyGate` + `MailSandbox` (`evals/eval_results.json`: `interim_03`, `eval_09`) |

## 4. Graduated Trust Criterion (When to Promote `wait_for_approval` -> `act_and_tell`)

Following Feng et al. (2025), the owner should promote routine first outreach from `wait_for_approval` to `act_and_tell` only after **4 consecutive weeks** with `0` opt-out breaches, `0` unbacked claims, `0` stale price quotes across a live price update, and `<10%` owner draft edit rate. Discounts (>0%) and paid pilot `submit_order` should remain permanently `wait_for_approval`.
