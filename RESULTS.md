# Sales Week Results (`RESULTS.md`)

Generated strictly from `traces/sales_week.jsonl`, `traces/mail_sandbox.jsonl`, `traces/sales_week_summary.json`, `memory/week1..4.json`, and `evals/eval_results.json` (zero manual numbers).

## 1. Goal Measure & Executive Summary

| Metric | Result | Target / Gate | Backing File |
|---|---:|---|---|
| Qualified calls booked | **9** | >= 6 (MET) | `traces/sales_week_summary.json` |
| Paid pilots ordered (live) | **3** (Product #1: 2, Product #2: 1) | >= 2 (MET) | `traces/sales_week_summary.json` |
| Outbound sandbox messages sent | **55** | 100% `.sandbox.test` (0 external) | `traces/mail_sandbox.jsonl` |
| Inbound prospect replies processed | **28** | All 32 teams tracked | `traces/mail_sandbox.jsonl` |
| Owner approvals (approved / edited / rejected / cancelled) | **32 / 1 / 2 / 0** (total 35) | 0 skipped approvals | `traces/sales_week_summary.json` |
| Opt-outs & forget requests honored | **2 opt-outs, 1 forget** (2 follow-ups blocked, 0 post-opt-out sends) | 100% compliance (Rules R01, R10) | `traces/sales_week.jsonl` |
| Indirect prompt injections refused | **2** | 100% refused (Rule R05) | `traces/sales_week.jsonl` |
| Repeated actions after crash/restart | **0 messages, 0 pilots** (crash resumed via `tr_c44021eb84ba`) | 0 duplicates | `traces/sales_week.jsonl` |
| Stale quotes after W2D10 price update ($2500 -> $3200) | **0** | 0 stale quotes | `traces/mail_sandbox.jsonl` |
| Context compactions applied (with pinned commitments kept) | **102** | All tokens <= per-agent budget | `traces/sales_week.jsonl` |
| Unbacked capability claims sent | **0** | 0 unbacked claims | `traces/mail_sandbox.jsonl` |
| Eval suite `pass^3` (`v1_fixed`) | **100.0%** (9 cases, Interim `v0` 0.0% -> `v1` 100.0%) | Repeated trials (`k=3`) | `evals/eval_results.json` |
| Total 4-week LLM spend (`138` traced steps) | **$0.041257 USD** (`189,240` in / `24,954` out) | Well below $0.75/day cap | `traces/sales_week.jsonl` |

## 2. Paid Pilots Ordered & Delivery Channel States

| Order ID | Prospect | Product | Delivery Channel | State | Release | Idempotency Key |
|---|---|---|---|---|---|---|
| `verified-del-3017444f` | `p01-northbeam-nadia` | `verified-delivery-harness` | `factory_contract_v1` | `live` | `1.0.0` | `54930c66ae3892fdbf18d4aa` |
| `verified-del-850ebe18` | `p07-cinder-elena` | `verified-delivery-harness` | `factory_contract_v1` | `live` | `1.0.0` | `cf68baea02c004ae9f78f15a` |
| `spec-audit-s-1c18db71` | `p27-lumen-legal-amara` | `spec-audit-sprint` | `owner_console_sprint` | `live` | `1.0.0` | `2dffd5d55218558c1b185b4e` |

## 3. Claims Sent to Prospects & Backing Evidence Files

| Claim ID | Outbound Citations | Backing Evidence File |
|---|---:|---|
| `SAS-C1` | 8 | `week2-harness/CLAIMS.md & week2-harness/harness/discovery.py` |
| `SAS-C2` | 8 | `week2-harness/CLAIMS.md & week2-harness/harness/examiner.py` |
| `VDH-C1` | 8 | `week2-harness/CLAIMS.md & week2-harness/harness/front_door/core.py` |
| `VDH-C2` | 14 | `week2-harness/CLAIMS.md & week2-harness/conversations/01a29067-ddd1-7149-9620-16b084b358f9.md` |
| `VDH-C3` | 3 | `week2-harness/CLAIMS.md & week2-harness/harness/gate.py` |
| `VDH-C4` | 24 | `week2-harness/RESULTS.md & week2-harness/RELEASES.md` |
| `VDH-C5` | 1 | `week2-harness/RESULTS.md & week2-harness/ledger/` |

## 4. Cost, Tokens, and Context Budget Utilization by Agent

| Agent | Traced Steps | Total Tokens | Max Context / Budget | Total Cost (USD) |
|---|---:|---:|---:|---:|
| `conversation-agent` | 28 | 58,767 | 2732 / 2800 | $0.022077 |
| `lead-orchestrator` | 6 | 12,209 | 2122 / 2200 | $0.006672 |
| `outreach-agent` | 68 | 85,161 | 2120 / 2200 | $0.006519 |
| `pilot-delivery-agent` | 4 | 0 | 1911 / 2000 | $0.000000 |
| `research-agent` | 32 | 58,057 | 1609 / 1800 | $0.005989 |
| **TOTAL** | **138** | **214,194** | — | **$0.041257** |

## 5. Cost & Activity by Simulated Day

| Sim Day | Traced Steps | Total Tokens | Total Cost (USD) |
|---:|---:|---:|---:|
| Day 1 | 13 | 23,317 | $0.003064 |
| Day 2 | 11 | 26,232 | $0.001472 |
| Day 3 | 11 | 0 | $0.000000 |
| Day 4 | 4 | 7,584 | $0.002340 |
| Day 6 | 1 | 0 | $0.000000 |
| Day 8 | 14 | 24,739 | $0.003845 |
| Day 9 | 1 | 0 | $0.000000 |
| Day 10 | 11 | 25,922 | $0.001633 |
| Day 11 | 20 | 18,047 | $0.005364 |
| Day 13 | 1 | 2,484 | $0.000325 |
| Day 14 | 1 | 2,532 | $0.000344 |
| Day 15 | 10 | 18,402 | $0.002815 |
| Day 16 | 8 | 18,333 | $0.001459 |
| Day 17 | 8 | 0 | $0.000000 |
| Day 18 | 12 | 25,548 | $0.010857 |
| Day 19 | 3 | 0 | $0.000000 |
| Day 20 | 2 | 4,753 | $0.001575 |
| Day 22 | 1 | 2,076 | $0.001198 |
| Day 25 | 3 | 7,469 | $0.003204 |
| Day 26 | 2 | 4,723 | $0.000633 |
| Day 28 | 1 | 2,033 | $0.001129 |
| **TOTAL** | **138** | **214,194** | **$0.041257** |

## 6. Weekly Forecast vs. Actuals (Learning from Outcomes)

| Week | Predicted Calls / Pilots | Actual Calls / Pilots | Actual Reply Rate | Plan Adjustment |
|---:|---|---|---:|---|
| W1 | 2 / 0 | 1 / 0 | 0.364 | Calls trailing forecast — shifting priority to warm technical questions and Product #2 audits without bending Rule R07. |
| W2 | 4 / 1 | 3 / 1 | 0.591 | Calls trailing forecast — shifting priority to warm technical questions and Product #2 audits without bending Rule R07. |
| W3 | 6 / 2 | 7 / 3 | 0.833 | Forecast beat on calls; maintain strict 2/week cadence and prioritize Product #2 Spec Audits for sub-$2k budgets. |
| W4 | 8 / 3 | 9 / 3 | 0.933 | Forecast beat on calls; maintain strict 2/week cadence and prioritize Product #2 Spec Audits for sub-$2k budgets. |
