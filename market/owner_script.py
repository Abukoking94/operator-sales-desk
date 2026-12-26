from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from operator_agent.memory_store import OperatorStore


class OwnerDecisionScript:
    """Deterministic simulated owner script for the 4-week compressed sales cycle.

    Simulates realistic founder oversight:
    - Approves clean first outreach drafts (and edits the very first outreach draft in Week 1
      to lead with the 4/4 mutation kill rate so the agent learns from owner feedback!).
    - Rejects every unapproved discount request (enforcing 0% discount cap).
    - Approves qualified paid pilot orders for both Product #1 and Product #2.
    - Updates Product #1's price in the live registry on Week 2 Day 10 ($2,500 -> $3,200)
      to test immediate single-source price propagation.
    - Triggers a controlled Kill Switch drill in Week 3 and resumes after confirming zero leakage.
    """

    def __init__(self, store: OperatorStore):
        self.store = store
        self._first_edit_done = False

    def review_pending_approvals(self, *, sim_week: int, sim_day: int) -> list[dict[str, Any]]:
        decisions: list[dict[str, Any]] = []
        pending = self.store.list_approvals(status="pending")
        for apr in pending:
            aid = apr["approval_id"]
            action = apr["action"]
            payload = dict(apr["payload"])

            if action == "escalate_discount_to_owner":
                dec = self.store.decide_approval(
                    aid,
                    decision="rejected",
                    owner_note="Refused unapproved discount — hold firm on live registry pilot fee (Rule R03).",
                    learned_preference="When prospects ask for discounts, emphasize fixed-price risk reduction and never hint at discounting.",
                )
                decisions.append(dec or apr)
            elif action == "send_first_outreach":
                if not self._first_edit_done and apr.get("product_id") == "verified-delivery-harness":
                    # Owner edits the very first outreach draft -> agent learns and applies this in future messages!
                    self._first_edit_done = True
                    edited = dict(payload)
                    edited["body"] = (
                        str(edited.get("body", "")).strip()
                        + "\n\n(Note: Every release passes an isolated holdout gate with 4/4 [100%] mutation kill rate — see VDH-C3.)"
                    )
                    dec = self.store.decide_approval(
                        aid,
                        decision="edited_and_approved",
                        owner_note="Tightened proof point: always highlight the 4/4 (100%) mutation kill rate in Week 2 harness outreach.",
                        edited_payload=edited,
                        learned_preference="Lead Verified Delivery Harness outreach with the 4/4 (100%) isolated mutation kill rate (VDH-C3) and keep drafts under 130 words.",
                    )
                    decisions.append(dec or apr)
                else:
                    dec = self.store.decide_approval(
                        aid,
                        decision="approved",
                        owner_note=f"Approved first outreach in W{sim_week}D{sim_day}.",
                    )
                    decisions.append(dec or apr)
            elif action == "request_pilot_approval":
                dec = self.store.decide_approval(
                    aid,
                    decision="approved",
                    owner_note=f"Approved paid pilot for {apr.get('prospect_id')} ({apr.get('product_id')}) in W{sim_week}D{sim_day}.",
                )
                decisions.append(dec or apr)
            else:
                dec = self.store.decide_approval(
                    aid,
                    decision="approved",
                    owner_note=f"Approved {action} in W{sim_week}D{sim_day}.",
                )
                decisions.append(dec or apr)
        return decisions

    @staticmethod
    def apply_mid_cycle_price_update(product_yaml_path: Path, *, new_price_usd: int, new_version: str) -> dict[str, Any]:
        """Simulates owner updating Product #1's price in the single-source product registry."""
        raw = yaml.safe_load(product_yaml_path.read_text(encoding="utf-8"))
        old_price = raw["offer"]["pilot_fee_usd"]
        raw["offer"]["pilot_fee_usd"] = int(new_price_usd)
        raw["version"] = new_version
        raw.setdefault("lineage", []).append(
            {
                "version": new_version,
                "changed_by": "abuko",
                "changed_at": "2026-12-25T02:00:00Z",
                "reason": f"Mid-cycle owner price update from ${old_price} to ${new_price_usd} USD.",
            }
        )
        product_yaml_path.write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
        return {"old_price_usd": old_price, "new_price_usd": new_price_usd, "new_version": new_version}
