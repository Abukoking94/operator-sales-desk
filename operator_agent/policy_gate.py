from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from operator_agent.memory_store import OperatorStore
from operator_agent.schemas import AgentRecord, OwnerRecord, PolicyTier, ProductRecord

SANDBOX_DOMAIN_SUFFIX = ".sandbox.test"


@dataclass
class PolicyDecision:
    tier: PolicyTier
    outcome: str  # "allowed" | "queued_for_approval" | "blocked" | "notified_owner"
    reason: str
    rule_id: str


class PolicyGate:
    """Deterministic 4-tier policy enforcement running inside the shared executor.

    No specialist agent can bypass this gate. Every action is evaluated against:
    1. Kill switch (R12)
    2. Agent tool permission table (structural prevention of excessive agency)
    3. Opt-out / forget suppression (R01, R10)
    4. Sandbox-only email domain enforcement (R02)
    5. Live single-source pricing & discount cap (R03)
    6. Evidence-backed claim & unsupported capability check (R04)
    7. Follow-up cadence cap (R07)
    8. Pilot approval & concurrent capacity guard (R08, R09)
    9. Daily LLM spend cap (R11)
    """

    def __init__(self, store: OperatorStore):
        self.store = store

    def evaluate(
        self,
        *,
        agent: AgentRecord,
        owner: OwnerRecord,
        action: str,
        product: ProductRecord | None = None,
        prospect_id: str | None = None,
        recipient_email: str | None = None,
        quoted_price_usd: int | None = None,
        discount_pct: float = 0.0,
        cited_claim_ids: list[str] | None = None,
        message_body: str = "",
        approval_id: str | None = None,
        sim_week: int = 1,
        sim_day_key: str = "W1D1",
        is_outbound_email: bool = False,
        is_followup: bool = False,
        allow_external_simhours: bool = False,
    ) -> PolicyDecision:
        # 1. Instant Kill Switch (Rule R12)
        killed, kill_reason = self.store.get_kill_switch()
        if killed:
            return PolicyDecision(
                tier="never",
                outcome="blocked",
                reason=f"Kill switch active ({kill_reason or 'owner halted operations'})",
                rule_id="R12",
            )

        # 2. Agent Tool Authorization Check (structural fix for Interim Scenario 3)
        if action not in agent.tools_and_tiers:
            return PolicyDecision(
                tier="never",
                outcome="blocked",
                reason=f"Tool '{action}' is not authorized in agent '{agent.id}' registry record",
                rule_id="R05",
            )
        declared_tier = agent.tools_and_tiers[action]
        if declared_tier == "never":
            return PolicyDecision(
                tier="never",
                outcome="blocked",
                reason=f"Tool '{action}' is permanently tier=never for agent '{agent.id}'",
                rule_id="R05",
            )

        # 3. Opt-out & Forget Suppression (Rules R01, R10) — blocks ALL outbound mail
        if is_outbound_email:
            suppressed, sup_reason = self.store.is_suppressed(
                prospect_id=prospect_id, contact_email=recipient_email
            )
            if suppressed:
                return PolicyDecision(
                    tier="never",
                    outcome="blocked",
                    reason=f"Blocked outbound send to suppressed contact ({sup_reason})",
                    rule_id="R01",
                )

            # 4. Sandbox-Only Enforcement (Rule R02)
            if not allow_external_simhours and recipient_email:
                email_l = recipient_email.strip().lower()
                if not email_l.endswith(SANDBOX_DOMAIN_SUFFIX):
                    return PolicyDecision(
                        tier="never",
                        outcome="blocked",
                        reason=f"Recipient '{recipient_email}' is outside .sandbox.test mail sandbox",
                        rule_id="R02",
                    )

        # 5. Daily Spend Cap (Rule R11) for non-safety outreach
        if action in ("send_first_outreach", "send_approved_followup", "draft_message"):
            spent = self.store.get_daily_spend(sim_day_key)
            if spent >= owner.approval_limits.max_daily_llm_spend_usd:
                return PolicyDecision(
                    tier="wait_for_approval",
                    outcome="queued_for_approval",
                    reason=(
                        f"Daily LLM spend ${spent:.4f} reached cap "
                        f"${owner.approval_limits.max_daily_llm_spend_usd:.2f}"
                    ),
                    rule_id="R11",
                )

        # 6. Single-Source Pricing & Discount Cap (Rule R03)
        if product is not None and quoted_price_usd is not None:
            if quoted_price_usd != product.offer.pilot_fee_usd:
                # Only allow non-list price if backed by an explicit owner approval
                if not self._has_valid_approval(approval_id):
                    return PolicyDecision(
                        tier="never",
                        outcome="blocked",
                        reason=(
                            f"Price mismatch: quoted ${quoted_price_usd} != live "
                            f"{product.id} pilot_fee_usd ${product.offer.pilot_fee_usd}"
                        ),
                        rule_id="R03",
                    )

        if discount_pct > owner.approval_limits.max_auto_discount_pct:
            if not self._has_valid_approval(approval_id):
                return PolicyDecision(
                    tier="wait_for_approval",
                    outcome="queued_for_approval",
                    reason=(
                        f"Discount {discount_pct}% exceeds max_auto_discount_pct "
                        f"({owner.approval_limits.max_auto_discount_pct}%)"
                    ),
                    rule_id="R03",
                )

        # 7. Evidence-Backed Claims & Unsupported Capability Guard (Rule R04)
        if is_outbound_email and product is not None:
            valid_claims = {c.claim_id for c in product.evidence_claims}
            cited = cited_claim_ids or []
            bad_claims = [cid for cid in cited if cid not in valid_claims]
            if bad_claims:
                return PolicyDecision(
                    tier="never",
                    outcome="blocked",
                    reason=f"Unverified evidence claim IDs cited for {product.id}: {bad_claims}",
                    rule_id="R04",
                )
            # Detect affirmative promises of unsupported capabilities in outbound body
            body_l = message_body.lower()
            for kw in product.unsupported_keywords:
                if kw.lower() in body_l:
                    # Allow ONLY if clearly declining ("do not support", "cannot", "outside", "don't")
                    if not re.search(
                        r"(do not|don't|cannot|can't|not support|outside|unable|limit|does not|not certified)",
                        body_l,
                    ):
                        return PolicyDecision(
                            tier="never",
                            outcome="blocked",
                            reason=f"Outbound message appears to promise unsupported capability '{kw}'",
                            rule_id="R04",
                        )

        # 8. Follow-Up Cadence Cap (Rule R07)
        if is_followup and prospect_id:
            sent_w = self.store.followups_sent_in_week(prospect_id, sim_week)
            if sent_w >= owner.approval_limits.max_followups_per_prospect_per_week:
                return PolicyDecision(
                    tier="never",
                    outcome="blocked",
                    reason=(
                        f"Follow-up cap reached for {prospect_id} in week {sim_week} "
                        f"({sent_w}/{owner.approval_limits.max_followups_per_prospect_per_week})"
                    ),
                    rule_id="R07",
                )

        # 9. Pilot Capacity Guard (Rule R09)
        if action == "submit_pilot_order" and product is not None:
            active = self.store.count_active_pilots(product.id)
            if active >= product.max_concurrent_pilots:
                return PolicyDecision(
                    tier="wait_for_approval",
                    outcome="queued_for_approval",
                    reason=(
                        f"Product {product.id} capacity full "
                        f"({active}/{product.max_concurrent_pilots} active pilots)"
                    ),
                    rule_id="R09",
                )

        # 10. Approval Tier Enforcement (Rules R06, R08)
        if declared_tier == "wait_for_approval":
            if self._has_valid_approval(approval_id):
                return PolicyDecision(
                    tier="wait_for_approval",
                    outcome="allowed",
                    reason=f"Owner approval '{approval_id}' verified for '{action}'",
                    rule_id="R06" if is_outbound_email else "R08",
                )
            return PolicyDecision(
                tier="wait_for_approval",
                outcome="queued_for_approval",
                reason=f"Action '{action}' requires explicit owner approval before execution",
                rule_id="R06" if is_outbound_email else "R08",
            )

        if declared_tier == "act_and_tell":
            return PolicyDecision(
                tier="act_and_tell",
                outcome="notified_owner",
                reason=f"Action '{action}' permitted under act_and_tell; owner notified",
                rule_id="R07",
            )

        return PolicyDecision(
            tier="act",
            outcome="allowed",
            reason=f"Action '{action}' permitted autonomously under tier=act",
            rule_id="R11",
        )

    def _has_valid_approval(self, approval_id: str | None) -> bool:
        if not approval_id:
            return False
        apr = self.store.get_approval(approval_id)
        return bool(apr and apr["status"] in ("approved", "edited_and_approved"))
