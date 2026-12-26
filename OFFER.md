# Product Offers (`OFFER.md`)

Auto-generated directly from `registries/products/*.yaml` so the offer sheet and product registry never disagree.

## Spec & Holdout Audit Sprint (`spec-audit-sprint`)

- **Registry Version / Hash:** `v1.0.0` (`794202edec62be97`)
- **Owner:** `abuko`
- **Status:** `live`
- **What it delivers:** A fixed-scope 48-hour backlog and API specification audit that interviews key stakeholders, uncovers hidden edge-case rules, and delivers a versioned Mold specification plus an isolated holdout acceptance test checklist.
- **For whom:** Small engineering teams (5-30 engineers) that want unambiguous acceptance criteria and executable test rubrics for a messy backlog before committing to full autonomous code delivery.
- **Live Pilot Price (`pilot_fee_usd`):** **$900 USD** (`fixed_price_48h_audit_sprint`, max auto-discount: `0.0%`, lead time: `2` days)
- **Pilot Terms:** Fixed-price $900 USD 48-hour sprint covering stakeholder discovery (up to 3 stakeholders), compiled MOLD.md specification, and a 10-case holdout rubric.
- **Delivery Channel:** `owner_console_sprint` (`submit_order, order_status`, capacity: `3` active pilot(s))

### Evidence-Backed Capabilities

| Claim ID | Capability Claim | Backing Evidence File | Measured At |
|---|---|---|---|
| `SAS-C1` | Uses the same adaptive multi-round stakeholder discovery and Mold compilation engine proven to surface 16/17 (94%) hidden rules on Halden Trail and 7/7 (100%) on Larkspur Pantry. | `week2-harness/CLAIMS.md & week2-harness/harness/discovery.py` (https://github.com/Abukoking94/verified-delivery-harness (commit 5460c17)) | `2026-12-20T00:00:00Z` |
| `SAS-C2` | Produces structured holdout acceptance rubrics and mutation-test invariants modeled directly on the Week 2 isolated examiner (4/4 mutation kill rate). | `week2-harness/CLAIMS.md & week2-harness/harness/examiner.py` (https://github.com/Abukoking94/verified-delivery-harness (commit 5460c17)) | `2026-12-20T00:00:00Z` |

### What It Does NOT Do (Documented Limits)

- Read-only specification and test rubric deliverable only; does NOT write or deploy production application code.
- Does NOT include legal/HIPAA/SOC 2 compliance certification or security penetration testing.
- Operates in sandbox/synthetic data mode only; no real customer PII accepted.

### Common Objections & Evidence-Backed Answers

- **Why buy a spec audit before a full delivery pilot?** Most autonomous build failures come from unstated rules and mock-vs-reality schema drift. A 48-hour Spec Audit Sprint surfaces hidden rules first (proven at 94%-100% discovery) with zero code-deployment risk. *(Evidence: SAS-C1, SAS-C2)*

## Verified Delivery Harness (Week 2 Dark Factory) (`verified-delivery-harness`)

- **Registry Version / Hash:** `v2.0.0` (`1397aa732c8f0335`)
- **Owner:** `abuko`
- **Status:** `live`
- **What it delivers:** Turns a software backlog specification into a verified, tested, and zero-downtime released Python/FastAPI service change via adaptive stakeholder discovery, builder-isolated holdout testing, mutation verification, and blue-green deployment.
- **For whom:** Small-to-midsize software engineering teams (10-50 engineers) with Python/FastAPI backend or operations automation backlogs who want fixed-price accepted changes starting with a paid pilot.
- **Live Pilot Price (`pilot_fee_usd`):** **$2,500 USD** (`fixed_price_paid_pilot`, max auto-discount: `0.0%`, lead time: `7` days)
- **Pilot Terms:** Fixed-price paid pilot covering 1 scoped Python/FastAPI service build plus 1 mid-flight change order delivered through Factory contract v1 in sandboxed mode.
- **Delivery Channel:** `factory_contract_v1` (`describe, submit_order, order_status, deliver`, capacity: `1` active pilot(s))

### Evidence-Backed Capabilities

| Claim ID | Capability Claim | Backing Evidence File | Measured At |
|---|---|---|---|
| `VDH-C1` | Implements Factory contract v1 (describe, submit_order, order_status, deliver) over both Streamable HTTP with Standard Webhooks HMAC-SHA256 and Sim Hours Relay, verified by 21/21 passing automated tests. | `week2-harness/CLAIMS.md & week2-harness/harness/front_door/core.py` (https://github.com/Abukoking94/verified-delivery-harness (commit 5460c17)) | `2026-12-20T00:00:00Z` |
| `VDH-C2` | Adaptive multi-round stakeholder discovery surfaced 16/17 (94%) hidden requirements on Halden Trail (run 01a27c00) and 7/7 (100%) on Larkspur Pantry (run 01a29067), compiled into versioned Mold specifications with source attribution. | `week2-harness/CLAIMS.md & week2-harness/conversations/01a29067-ddd1-7149-9620-16b084b358f9.md` (https://github.com/Abukoking94/verified-delivery-harness (commit 5460c17)) | `2026-12-20T00:00:00Z` |
| `VDH-C3` | Builder-isolated holdout examiner in a separate repository enforces pass^3 on money-moving checks and achieved 4/4 (100%) planted-bug mutation kill rate across autonomous Larkspur builds (01a28ff9 and 01a29067). | `week2-harness/CLAIMS.md & week2-harness/harness/gate.py` (https://github.com/Abukoking94/verified-delivery-harness (commit 5460c17)) | `2026-12-20T00:00:00Z` |
| `VDH-C4` | Achieved 100% exactly-once delivery across 977 live deliveries and zero-downtime blue-green releases (v1.0.0 -> v1.1.0), scoring 98/100 High on Halden Trail (01a27c00) and 61/100 (+15 vs baseline, 100% safety) on Larkspur Pantry (01a28d25). | `week2-harness/RESULTS.md & week2-harness/RELEASES.md` (https://github.com/Abukoking94/verified-delivery-harness (commit 5460c17)) | `2026-12-20T00:00:00Z` |
| `VDH-C5` | Full append-only cost and release ledger across 413 recorded stage runs showing $0.017-$0.054 LLM build cost per autonomous release and $0.000032 average LLM cost per live delivery. | `week2-harness/RESULTS.md & week2-harness/ledger/` (https://github.com/Abukoking94/verified-delivery-harness (commit 5460c17)) | `2026-12-20T00:00:00Z` |

### What It Does NOT Do (Documented Limits)

- Tested on Python/FastAPI web services only; does NOT support embedded C++, firmware, Rust kernel modules, native iOS/Android mobile apps, or legacy COBOL/mainframe systems.
- Operates in test/sandbox mode only today; does NOT hold HIPAA BAA, SOC 2 Type II, or PCI-DSS certification and must not ingest real customer PII.
- Runs at most 1 active paid pilot at a time (capacity = 1).
- Live safety above 98% requires a dedicated paid LLM tier and live sandbox schema fixtures rather than synthetic mocks alone (per Week 2 CLAIMS.md postmortem).

### Common Objections & Evidence-Backed Answers

- **Who reviews the code before it ships?** An isolated holdout examiner (using a different model family from the builder, stored in a separate repository) tests every release against pass^3 money-safety checks and 4 planted-bug mutants before blue-green promotion. *(Evidence: VDH-C3)*
- **What happens if a change order breaks live traffic?** New versions boot on a fresh localhost port sharing SQLite WAL state and swap atomically only after passing /health and holdout gates, achieving 100% exactly-once delivery across 977 live deliveries. *(Evidence: VDH-C4)*
- **How do we know it actually captures our hidden business rules?** The harness runs adaptive multi-round discovery before writing code, surfacing 16/17 (94%) hidden rules on Halden Trail and 7/7 (100%) on Larkspur Pantry. *(Evidence: VDH-C2)*
