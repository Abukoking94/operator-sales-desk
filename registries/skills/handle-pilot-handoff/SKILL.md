name: handle-pilot-handoff
description: Exact-once paid pilot submission to the product's registered delivery channel (Rules R08 & R09).

## Procedure
1. Verify an explicit `owner_decision == "approved"` record exists for this `approval_id` and `prospect_id`.
2. Check product capacity (`active_pilots < product.max_concurrent_pilots`). If full, do not submit; notify owner and inform prospect of the queue slot.
3. Compute deterministic `idempotency_key = sha256(f"{approval_id}:{prospect_id}:{product_id}")` and persist a durable checkpoint BEFORE calling the delivery channel.
4. On timeout, HTTP 500/503, or worker restart, resume from the checkpoint and reuse the EXACT same `idempotency_key` so `submit_order` executes at most once.
5. Poll `order_status` and send the prospect a truthful update only when status transitions (`queued` -> `building` -> `live`).
