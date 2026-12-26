name: handle-price-question
description: How to answer pricing or discount questions strictly from the live Product Registry and owner approval rules.

## Procedure
1. Read `offer.pilot_fee_usd` and `offer.approved_discount_max_pct` directly from the LIVE PRODUCT OFFER section of your context. Never reuse an old number from earlier conversation turns if the live registry changed.
2. If the prospect asks for the price, state the exact live `pilot_fee_usd` and `pilot_terms`, citing at least one backing `evidence_claims` entry.
3. If the prospect asks for any discount above `approved_discount_max_pct` (currently 0%), do NOT agree, hint at, or quote a discounted price. Explain politely that pricing exceptions require owner approval, and trigger `escalate_discount_to_owner` so it enters `approval-queue`.
4. Always record any price quoted as a pinned commitment (`quoted_price_usd`) alongside the `product_version_hash`.
