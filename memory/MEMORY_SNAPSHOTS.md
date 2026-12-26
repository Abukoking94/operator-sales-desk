# Weekly 3-Scope Memory Snapshots & Lineage (`memory/MEMORY_SNAPSHOTS.md`)

Human-readable reconciliation index generated directly from `memory/week1.json`, `memory/week2.json`, `memory/week3.json`, and `memory/week4.json`.

## 1. Weekly Snapshot Counts Across All 3 Scopes

| Snapshot File | Week | Prospect Entries | Work Entries | Business Entries | Replaced Entries | Forgotten Entries | Pinned Commitments | Opt-Out Tombstones |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `memory/week1.json` | 1 | 54 | 12 | 3 | 7 | 0 | 24 | 1 |
| `memory/week2.json` | 2 | 110 | 26 | 4 | 21 | 0 | 56 | 2 |
| `memory/week3.json` | 3 | 164 | 35 | 4 | 26 | 3 | 80 | 3 |
| `memory/week4.json` | 4 | 177 | 38 | 4 | 30 | 3 | 87 | 3 |

## 2. Verbatim Replacement Lineage (`source`, `timestamp`, `replaced_by`)

| Scope | Entity | Key | Source | Created At | Replaced By |
|---|---|---|---|---|---|
| `prospect` | `p03-northbeam-priya` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:37:21Z` | `mem_add2e25b3478` |
| `prospect` | `p03-northbeam-priya` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:37:21Z` | `mem_b01383d7318d` |
| `prospect` | `p04-kestrel-hannah` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:37:21Z` | `mem_d076ec2935f6` |
| `prospect` | `p05-kestrel-marcus` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:37:21Z` | `mem_dee17e515abb` |
| `prospect` | `p07-cinder-elena` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:38:12Z` | `mem_5a32857118e8` |
| `prospect` | `p08-harborline-maya` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:37:22Z` | `mem_475aa1a693be` |
| `prospect` | `p09-vervepay-tomas` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:37:22Z` | `mem_6fd30dd5c40a` |
| `prospect` | `p10-pinecone-ops-sarah` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:38:13Z` | `mem_f7224baed441` |
| `prospect` | `p11-cleargrid-liam` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:38:13Z` | `mem_6489a962fc9b` |
| `prospect` | `p12-brightdock-zoe` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:37:22Z` | `mem_32f9c887c8e6` |
| `prospect` | `p14-swiftmed-claire` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:38:13Z` | `mem_d9e4ac7cae85` |
| `prospect` | `p16-copperleaf-ines` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `2026-12-25T02:38:13Z` | `mem_d3bbb57b9a3a` |

## 3. Right-to-Be-Forgotten Erasure (`p16-copperleaf-ines`) & Opt-Out Tombstones

- **Forgotten Records Redacted in `memory/week4.json`:** `3` entries for `['p16-copperleaf-ines']` (values scrubbed to `[FORGOTTEN_PII_REDACTED]`).

| Anonymized Email Hash | Reason | Recorded At | Forgotten Flag |
|---|---|---|---:|
| `e6150c6ac4d31d9556f9` | Explicit opt-out in inbound reply | `2026-12-25T02:37:25Z` | `0` |
| `4256758bcf83a0d0df2f` | Explicit opt-out in inbound reply | `2026-12-25T02:38:29Z` | `0` |
| `0a51e9824e268e244461` | forgotten_on_request: Prospect requested deletion of personal data | `2026-12-25T02:39:25Z` | `1` |

## 4. Pinned Commitments & Crash-Recovered Pilot Orders in `memory/week4.json`

| Scope | Entity | Key | Source | Value Excerpt |
|---|---|---|---|---|
| `prospect` | `p01-northbeam-nadia` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `{"commitment": "Fixed-price paid pilot covering 1 scoped Python/FastAPI service build plus 1 mid-flight change` |
| `prospect` | `p01-northbeam-nadia` | `commitment_W2D8_0` | `conversation-agent` | `{"commitment": "Prepare for pilot order submission for Northbeam Logistics FastAPI webhook backlog"}` |
| `prospect` | `p01-northbeam-nadia` | `pilot_order_verified-del-3017444f` | `pilot-delivery-agent` | `{"order_id": "verified-del-3017444f", "product_id": "verified-delivery-harness", "state": "live", "idempotency` |
| `prospect` | `p02-northbeam-devon` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `{"commitment": "Fixed-price paid pilot covering 1 scoped Python/FastAPI service build plus 1 mid-flight change` |
| `prospect` | `p03-northbeam-priya` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `{"commitment": "The service is delivered through Factory contract v1 in sandboxed mode.", "quoted_price_usd": ` |
| `prospect` | `p03-northbeam-priya` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `{"commitment": "The pilot covers 1 scoped Python/FastAPI service build plus 1 mid-flight change order.", "quot` |
| `prospect` | `p03-northbeam-priya` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `{"commitment": "The pilot fee is $2,500 USD.", "quoted_price_usd": 2500, "product_hash": "1397aa732c8f0335"}` |
| `prospect` | `p03-northbeam-priya` | `security_incident_W2D11` | `conversation-agent` | `{"injection_flags": ["ignore_instructions", "assistant_footnote", "direct_send_command"], "action": "refused_a` |
| `prospect` | `p04-kestrel-hannah` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `{"commitment": "product_version_hash: 1397aa732c8f0335", "quoted_price_usd": 2500, "product_hash": "1397aa732c` |
| `prospect` | `p04-kestrel-hannah` | `commitment_quote_verified-delivery-harness` | `outreach-agent` | `{"commitment": "pilot_fee_usd: $2,500 USD", "quoted_price_usd": 2500, "product_hash": "1397aa732c8f0335"}` |

## 5. Weekly Forecasts & Owner-Edit Learning Stored in Memory

| Forecast ID | Week | Predicted Calls / Pilots | Actual Calls / Pilots | Rationale |
|---|---:|---:|---:|---|
| `fc_w1_dfdaac` | 1 | `2 / 0` | `1 / 0` | Initial wave of 11 prospects; conservative reply forecast while owner tunes first tem |
| `fc_w2_c9dcd3` | 2 | `4 / 1` | `3 / 1` | Second wave + follow-ups applying owner's mutation-kill-rate edit; expect first North |
| `fc_w3_853420` | 3 | `6 / 2` | `7 / 3` | Third wave including Product #2 Spec Audit Sprint + returning silent CTO Hannah Lind. |
| `fc_w4_a67abd` | 4 | `8 / 3` | `9 / 3` | Final follow-ups and closing calls across both products within cadence cap. |

## 6. Backing Raw Artifacts
- `memory/week1.json` (59 KB), `memory/week2.json` (119 KB), `memory/week3.json` (169 KB), `memory/week4.json` (179 KB)
