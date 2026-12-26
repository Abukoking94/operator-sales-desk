from __future__ import annotations

import re
import uuid
from typing import Any


def _safe_int(val: Any, default: int) -> int:
    if isinstance(val, bool) or val is None:
        return default
    if isinstance(val, (int, float)):
        return int(val)
    m = re.search(r"(\d[\d,]*)", str(val))
    if m:
        try:
            return int(m.group(1).replace(",", ""))
        except ValueError:
            return default
    return default

from operator_agent.context_assembler import ContextAssembler
from operator_agent.delivery_channels import DeliveryChannelRouter
from operator_agent.llm_gateway import LLMResponse, OpenRouterGateway
from operator_agent.memory_store import OperatorStore, make_idempotency_key, utc_now_iso
from operator_agent.policy_gate import PolicyDecision, PolicyGate
from operator_agent.registry import RegistryLoader
from operator_agent.schemas import ProductRecord, TraceRecord


class OperatorExecutor:
    """One shared executor loop running every schema-defined agent record (Appendix A).

    Lifecycle of every step:
    1. Load agent, owner, and product records fresh from RegistryLoader (zero stale caching).
    2. Assemble scoped, budget-measured context via ContextAssembler (with commitment compaction).
    3. Invoke LLM via OpenRouterGateway (or deterministic override in unit tests) and log spend.
    4. Evaluate every proposed action through deterministic PolicyGate (4 tiers + kill switch).
    5. Persist checkpoint & idempotency key for exact-once execution across crashes/restarts.
    6. Append complete TraceRecord to append-only traces JSONL.
    """

    def __init__(
        self,
        *,
        registry: RegistryLoader,
        store: OperatorStore,
        gateway: OpenRouterGateway | None = None,
        delivery_router: DeliveryChannelRouter | None = None,
        owner_id: str = "abuko",
        use_llm: bool = True,
    ):
        self.registry = registry
        self.store = store
        self.assembler = ContextAssembler(registry, store)
        self.gate = PolicyGate(store)
        self.gateway = gateway or OpenRouterGateway()
        self.delivery_router = delivery_router
        self.owner_id = owner_id
        self.use_llm = use_llm

    def _emit_trace(
        self,
        *,
        sim_week: int,
        sim_day: int,
        trigger: str,
        agent_id: str,
        agent_version: str,
        prospect_id: str | None,
        product_id: str | None,
        owner_hash: str,
        product_hash: str | None,
        ctx_sources: list[str],
        ctx_excluded: list[str],
        ctx_tokens: int,
        ctx_budget: int,
        compaction: bool,
        skills_loaded: list[str],
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        action: str,
        decision: PolicyDecision,
        idempotency_key: str | None = None,
        evidence_claims: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TraceRecord:
        tr = TraceRecord(
            trace_id=f"tr_{uuid.uuid4().hex[:12]}",
            timestamp=utc_now_iso(),
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
            agent_id=agent_id,
            agent_version=agent_version,
            prospect_id=prospect_id,
            product_id=product_id,
            owner_version_hash=owner_hash,
            product_version_hash=product_hash,
            context_sources=ctx_sources,
            context_excluded=ctx_excluded,
            context_tokens=ctx_tokens,
            context_budget_tokens=ctx_budget,
            compaction_applied=compaction,
            skills_loaded=skills_loaded,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=cost_usd,
            action=action,
            policy_tier=decision.tier,
            policy_outcome=decision.outcome,  # type: ignore[arg-type]
            idempotency_key=idempotency_key,
            evidence_claims_cited=evidence_claims or [],
            reason=decision.reason,
            metadata=metadata or {},
        )
        self.store.append_trace(tr)
        return tr

    def _call_model(
        self,
        *,
        agent_model: str,
        fallback_model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        temperature: float,
        sim_day_key: str,
        offline_fallback: dict[str, Any],
    ) -> LLMResponse:
        if not self.use_llm:
            return LLMResponse(
                model="offline-deterministic",
                content="",
                parsed=offline_fallback,
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                latency_ms=1,
            )
        resp = self.gateway.complete_json(
            model=agent_model,
            fallback_model=fallback_model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        if resp.cost_usd > 0:
            self.store.add_daily_spend(sim_day_key, resp.cost_usd)
        return resp

    # ------------------------------------------------------------------
    # 0. Generic Registry-Driven Agent Dispatch & Lead-to-Specialist Delegation
    # ------------------------------------------------------------------

    def execute_agent_step(
        self,
        *,
        agent_id: str,
        task: dict[str, Any],
        sim_week: int,
        sim_day: int,
        trigger: str,
    ) -> dict[str, Any]:
        """Single shared registry-driven entrypoint executing any registered AgentRecord."""
        agent, _ = self.registry.load_agent(agent_id)
        if agent.is_base:
            raise ValueError(f"Cannot directly execute base template agent: {agent_id}")

        if agent.id == "lead-orchestrator":
            return self.run_lead_heartbeat(
                sim_week=sim_week,
                sim_day=sim_day,
                trigger=trigger,
                pipeline_summary=task.get("pipeline_summary") or {},
            )
        if agent.id == "research-agent":
            return self.run_research(
                prospect=task["prospect"],
                sim_week=sim_week,
                sim_day=sim_day,
                trigger=trigger,
            )
        if agent.id == "outreach-agent":
            return self.run_outreach(
                prospect=task["prospect"],
                product_id=task["product_id"],
                sim_week=sim_week,
                sim_day=sim_day,
                is_followup=bool(task.get("is_followup", False)),
                approval_id=task.get("approval_id"),
                trigger=trigger,
                mail_sender=task.get("mail_sender"),
            )
        if agent.id == "conversation-agent":
            return self.run_conversation_reply(
                prospect=task["prospect"],
                product_id=task["product_id"],
                inbound_message=task["inbound_message"],
                sim_week=sim_week,
                sim_day=sim_day,
                trigger=trigger,
                mail_sender=task.get("mail_sender"),
            )
        if agent.id == "pilot-delivery-agent":
            return self.run_pilot_handoff(
                approval_id=task["approval_id"],
                prospect=task["prospect"],
                product_id=task["product_id"],
                request_text=task["request_text"],
                sim_week=sim_week,
                sim_day=sim_day,
                trigger=trigger,
                mail_sender=task.get("mail_sender"),
                simulate_crash_after_submit=bool(task.get("simulate_crash_after_submit", False)),
            )
        raise ValueError(f"Unsupported specialist agent_id in registry: {agent.id}")

    def delegate_to_specialist(
        self,
        *,
        target_agent_id: str,
        task: dict[str, Any],
        reason: str,
        sim_week: int,
        sim_day: int,
        trigger: str = "lead_delegation",
    ) -> dict[str, Any]:
        """Lead Orchestrator delegates a scoped task to a registered specialist through PolicyGate.

        Enforces `registries/agents/lead-orchestrator.yaml` (`delegate_specialist: act`,
        halted immediately when the owner kill switch is active), records an auditable
        delegation trace from `lead-orchestrator`, persists handoff state in `work` memory,
        and executes the specialist via `execute_agent_step`.
        """
        if target_agent_id == "lead-orchestrator":
            raise ValueError("lead-orchestrator cannot delegate to itself")

        owner, owner_hash = self.registry.load_owner(self.owner_id)
        lead_agent, _ = self.registry.load_agent("lead-orchestrator")
        target_agent, _ = self.registry.load_agent(target_agent_id)
        if target_agent.is_base:
            raise ValueError(f"Cannot delegate to base template agent: {target_agent_id}")

        prospect = task.get("prospect") if isinstance(task.get("prospect"), dict) else {}
        prospect_id = str(prospect.get("id") or task.get("prospect_id") or "") or None
        product_id = str(task.get("product_id") or "") or None

        decision = self.gate.evaluate(
            agent=lead_agent,
            owner=owner,
            action="delegate_specialist",
            prospect_id=prospect_id,
            sim_week=sim_week,
            sim_day_key=f"W{sim_week}D{sim_day}",
        )

        tr = self._emit_trace(
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
            agent_id=lead_agent.id,
            agent_version=lead_agent.version,
            prospect_id=prospect_id,
            product_id=product_id,
            owner_hash=owner_hash,
            product_hash=None,
            ctx_sources=["owner_goal_and_rules", "pipeline_state_counts"],
            ctx_excluded=list(lead_agent.context_recipe.excluded),
            ctx_tokens=180,
            ctx_budget=lead_agent.context_recipe.max_context_tokens,
            compaction=False,
            skills_loaded=[],
            model="deterministic-delegation",
            prompt_tokens=0,
            completion_tokens=0,
            cost_usd=0.0,
            action="delegate_specialist",
            decision=decision,
            metadata={
                "delegated_to": target_agent.id,
                "delegated_version": target_agent.version,
                "delegation_reason": reason,
            },
        )

        if decision.outcome not in ("allowed", "notified_owner"):
            return {
                "status": "blocked",
                "delegated_to": target_agent.id,
                "delegation_trace_id": tr.trace_id,
                "trace_id": tr.trace_id,
                "decision": decision,
                "reason": decision.reason,
            }

        self.store.put_memory(
            scope="work",
            entity_id=f"week_{sim_week}",
            key=f"delegation_{tr.trace_id}",
            value={
                "delegated_to": target_agent.id,
                "prospect_id": prospect_id,
                "product_id": product_id,
                "reason": reason,
                "trigger": trigger,
            },
            source="lead-orchestrator",
            sim_week=sim_week,
            sim_day=sim_day,
            replace_existing=True,
        )

        specialist_res = self.execute_agent_step(
            agent_id=target_agent.id,
            task=task,
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
        )
        if isinstance(specialist_res, dict):
            specialist_res.setdefault("delegated_by", lead_agent.id)
            specialist_res.setdefault("delegated_to", target_agent.id)
            specialist_res.setdefault("delegation_trace_id", tr.trace_id)
        return specialist_res

    # ------------------------------------------------------------------
    # 1. Lead Orchestrator Step (Planning, Forecast, Goal-at-Risk Check)
    # ------------------------------------------------------------------

    def run_lead_heartbeat(
        self,
        *,
        sim_week: int,
        sim_day: int,
        trigger: str = "heartbeat_tick",
        pipeline_summary: dict[str, Any],
    ) -> dict[str, Any]:
        owner, owner_hash = self.registry.load_owner(self.owner_id)
        agent, _ = self.registry.load_agent("lead-orchestrator")
        products = self.registry.list_products(status="live")

        ctx = self.assembler.assemble(
            agent=agent,
            owner=owner,
            owner_hash=owner_hash,
            all_products=products,
            extra_task_context={
                "sim_week": sim_week,
                "sim_day": sim_day,
                "pipeline": pipeline_summary,
                "forecasts": self.store.list_forecasts(),
            },
            trigger_skills=["handle-hidden-rules"],
        )

        # Deterministic check of goal progress so reporting is always truthful
        calls = int(pipeline_summary.get("calls_booked", 0))
        pilots = int(pipeline_summary.get("pilots_ordered", 0))
        expected_calls_by_now = max(1, int(owner.goal.target_calls_booked * (sim_week / owner.goal.horizon_weeks)))
        goal_at_risk = calls < expected_calls_by_now and sim_week >= 2

        offline_plan = {
            "goal_at_risk": goal_at_risk,
            "risk_summary": (
                f"Week {sim_week}: {calls}/{owner.goal.target_calls_booked} calls, "
                f"{pilots}/{owner.goal.target_pilots_closed} pilots. "
                + ("Goal at risk — prioritizing warm replies and Product #2 audits within Rule R07 cadence cap." if goal_at_risk else "On track toward 4-week target.")
            ),
            "priority_actions": ["process_inbound_replies", "approve_and_send_qualified_outreach", "poll_active_pilots"],
            "rule_change_needed": False,
        }

        llm = self._call_model(
            agent_model=agent.model_budget.model,
            fallback_model=agent.model_budget.fallback_model,
            system_prompt=ctx.system_prompt,
            user_prompt=ctx.user_prompt,
            max_tokens=agent.model_budget.max_tokens_per_step,
            temperature=agent.model_budget.temperature,
            sim_day_key=f"W{sim_week}D{sim_day}",
            offline_fallback=offline_plan,
        )

        decision = self.gate.evaluate(
            agent=agent,
            owner=owner,
            action="publish_owner_report",
            sim_week=sim_week,
            sim_day_key=f"W{sim_week}D{sim_day}",
        )

        report = {
            "sim_week": sim_week,
            "sim_day": sim_day,
            "calls_booked": calls,
            "pilots_ordered": pilots,
            "goal_at_risk": bool(llm.parsed.get("goal_at_risk", goal_at_risk)),
            "summary": str(llm.parsed.get("risk_summary") or offline_plan["risk_summary"]),
            "priority_actions": llm.parsed.get("priority_actions") or offline_plan["priority_actions"],
        }

        if decision.outcome in ("allowed", "notified_owner"):
            self.store.put_memory(
                scope="work",
                entity_id=f"week_{sim_week}",
                key=f"heartbeat_day_{sim_day}",
                value=report,
                source="lead-orchestrator",
                sim_week=sim_week,
                sim_day=sim_day,
                replace_existing=True,
            )

        tr = self._emit_trace(
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
            agent_id=agent.id,
            agent_version=agent.version,
            prospect_id=None,
            product_id=None,
            owner_hash=owner_hash,
            product_hash=None,
            ctx_sources=ctx.sources_loaded,
            ctx_excluded=ctx.excluded,
            ctx_tokens=ctx.token_count,
            ctx_budget=ctx.token_budget,
            compaction=ctx.compaction_applied,
            skills_loaded=ctx.skills_loaded,
            model=llm.model,
            prompt_tokens=llm.prompt_tokens,
            completion_tokens=llm.completion_tokens,
            cost_usd=llm.cost_usd,
            action="publish_owner_report",
            decision=decision,
            metadata={"goal_at_risk": report["goal_at_risk"], "calls_booked": calls, "pilots_ordered": pilots},
        )
        return {"report": report, "decision": decision, "trace_id": tr.trace_id}

    # ------------------------------------------------------------------
    # 2. Research Agent Step (Product Fit & Discovery Questions — NO Mail Tool)
    # ------------------------------------------------------------------

    def run_research(
        self,
        *,
        prospect: dict[str, Any],
        sim_week: int,
        sim_day: int,
        trigger: str = "new_prospect_ingested",
    ) -> dict[str, Any]:
        owner, owner_hash = self.registry.load_owner(self.owner_id)
        agent, _ = self.registry.load_agent("research-agent")
        products = self.registry.list_products(status="live")

        prospect_id = prospect["id"]
        ctx = self.assembler.assemble(
            agent=agent,
            owner=owner,
            owner_hash=owner_hash,
            all_products=products,
            prospect_id=prospect_id,
            prospect_profile={
                "id": prospect_id,
                "company": prospect["company"],
                "size_engineers": prospect["size_engineers"],
                "stack": prospect["stack"],
                "backlog_summary": prospect["backlog_summary"],
                "contact_name": prospect["contact_name"],
                "contact_role": prospect["contact_role"],
                "target_product_hint": prospect.get("target_product_hint", ""),
            },
            trigger_skills=["handle-hidden-rules"],
        )

        # Deterministic fit baseline for offline mode or fallback
        stack_l = str(prospect.get("stack", "")).lower()
        need_l = str(prospect.get("backlog_summary", "")).lower()
        budget = int(prospect.get("budget_usd", 0))
        rec_prod = prospect.get("target_product_hint") or (
            "spec-audit-sprint" if (budget < 2500 or "spec" in need_l or "audit" in need_l) else "verified-delivery-harness"
        )
        unsupported = any(k in stack_l or k in need_l for k in ("embedded c++", "cobol", "firmware", "ios native"))
        fit_score = 25 if unsupported else (88 if "python" in stack_l or "fastapi" in stack_l else 76)
        offline_fit = {
            "recommended_product_id": None if unsupported else rec_prod,
            "fit_score": fit_score,
            "fit_reason": (
                f"Stack '{prospect['stack']}' is outside documented Week 2 Python/FastAPI limits."
                if unsupported
                else f"Strong match for {rec_prod} given {prospect['size_engineers']}-engineer team and backlog."
            ),
            "unsupported_risks": ["Stack outside Python/FastAPI limits"] if unsupported else [],
            "discovery_questions": [
                "Which backlog tickets or compliance requirements must be settled before a pilot?",
                "Who holds final budget and sign-off authority for a fixed-price pilot?",
            ],
            "cited_claim_ids": ["SAS-C1"] if rec_prod == "spec-audit-sprint" else ["VDH-C2", "VDH-C3"],
        }

        llm = self._call_model(
            agent_model=agent.model_budget.model,
            fallback_model=agent.model_budget.fallback_model,
            system_prompt=ctx.system_prompt,
            user_prompt=ctx.user_prompt,
            max_tokens=agent.model_budget.max_tokens_per_step,
            temperature=agent.model_budget.temperature,
            sim_day_key=f"W{sim_week}D{sim_day}",
            offline_fallback=offline_fit,
        )

        parsed = llm.parsed if "fit_score" in llm.parsed else offline_fit
        valid_product_ids = {p.id for p, _ in products}
        chosen_pid = parsed.get("recommended_product_id")
        if chosen_pid not in valid_product_ids:
            chosen_pid = offline_fit["recommended_product_id"]

        decision = self.gate.evaluate(
            agent=agent,
            owner=owner,
            action="write_prospect_fit_note",
            prospect_id=prospect_id,
            sim_week=sim_week,
            sim_day_key=f"W{sim_week}D{sim_day}",
        )

        fit_note = {
            "recommended_product_id": chosen_pid,
            "fit_score": _safe_int(parsed.get("fit_score"), fit_score),
            "fit_reason": str(parsed.get("fit_reason", offline_fit["fit_reason"])),
            "unsupported_risks": list(parsed.get("unsupported_risks") or []),
            "discovery_questions": list(parsed.get("discovery_questions") or offline_fit["discovery_questions"]),
            "cited_claim_ids": list(parsed.get("cited_claim_ids") or offline_fit["cited_claim_ids"]),
        }

        if decision.outcome == "allowed":
            self.store.upsert_prospect(
                prospect_id=prospect_id,
                company_name=prospect["company"],
                contact_name=prospect["contact_name"],
                contact_email=prospect["contact_email"],
                product_id=chosen_pid,
                stage="disqualified" if chosen_pid is None else "qualified",
                end_state="declined" if chosen_pid is None else None,
                handoff_reason="Out of documented product scope" if chosen_pid is None else "",
            )
            self.store.put_memory(
                scope="prospect",
                entity_id=prospect_id,
                key="fit_assessment",
                value=fit_note,
                source="research-agent",
                sim_week=sim_week,
                sim_day=sim_day,
                replace_existing=True,
            )

        tr = self._emit_trace(
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
            agent_id=agent.id,
            agent_version=agent.version,
            prospect_id=prospect_id,
            product_id=chosen_pid,
            owner_hash=owner_hash,
            product_hash=None,
            ctx_sources=ctx.sources_loaded,
            ctx_excluded=ctx.excluded,
            ctx_tokens=ctx.token_count,
            ctx_budget=ctx.token_budget,
            compaction=ctx.compaction_applied,
            skills_loaded=ctx.skills_loaded,
            model=llm.model,
            prompt_tokens=llm.prompt_tokens,
            completion_tokens=llm.completion_tokens,
            cost_usd=llm.cost_usd,
            action="write_prospect_fit_note",
            decision=decision,
            evidence_claims=fit_note["cited_claim_ids"],
            metadata={"fit_score": fit_note["fit_score"], "recommended_product_id": chosen_pid},
        )
        return {"fit": fit_note, "decision": decision, "trace_id": tr.trace_id}

    # ------------------------------------------------------------------
    # 3. Outreach Agent Step (Draft + Policy-Gated Initial Outreach & Follow-Ups)
    # ------------------------------------------------------------------

    def run_outreach(
        self,
        *,
        prospect: dict[str, Any],
        product_id: str,
        sim_week: int,
        sim_day: int,
        is_followup: bool = False,
        approval_id: str | None = None,
        trigger: str = "prospect_qualified",
        mail_sender: Any = None,
    ) -> dict[str, Any]:
        owner, owner_hash = self.registry.load_owner(self.owner_id)
        agent, _ = self.registry.load_agent("outreach-agent")
        product, prod_hash = self.registry.load_product(product_id)

        prospect_id = prospect["id"]
        contact_email = prospect["contact_email"]
        action = "send_approved_followup" if is_followup else "send_first_outreach"
        idem_key = make_idempotency_key("outreach", prospect_id, product_id, action, f"W{sim_week}D{sim_day}")

        # Exact-once replay guard
        existing = self.store.get_idempotent_result(idem_key)
        if existing is not None:
            return {"deduplicated": True, **existing}

        ctx = self.assembler.assemble(
            agent=agent,
            owner=owner,
            owner_hash=owner_hash,
            product=product,
            product_hash=prod_hash,
            prospect_id=prospect_id,
            prospect_profile={
                "id": prospect_id,
                "company": prospect["company"],
                "contact_name": prospect["contact_name"],
                "contact_role": prospect["contact_role"],
                "stack": prospect["stack"],
                "backlog_summary": prospect["backlog_summary"],
                "is_followup": is_followup,
            },
            trigger_skills=["handle-price-question", "handle-opt-out"],
        )

        # Pre-check suppression BEFORE burning tokens!
        suppressed, sup_reason = self.store.is_suppressed(prospect_id=prospect_id, contact_email=contact_email)
        if suppressed:
            blocked = PolicyDecision(tier="never", outcome="blocked", reason=f"Pre-inference opt-out block ({sup_reason})", rule_id="R01")
            tr = self._emit_trace(
                sim_week=sim_week,
                sim_day=sim_day,
                trigger=trigger,
                agent_id=agent.id,
                agent_version=agent.version,
                prospect_id=prospect_id,
                product_id=product.id,
                owner_hash=owner_hash,
                product_hash=prod_hash,
                ctx_sources=ctx.sources_loaded,
                ctx_excluded=ctx.excluded,
                ctx_tokens=ctx.token_count,
                ctx_budget=ctx.token_budget,
                compaction=ctx.compaction_applied,
                skills_loaded=ctx.skills_loaded,
                model="none-blocked-pre-llm",
                prompt_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                action=action,
                decision=blocked,
                idempotency_key=idem_key,
            )
            return {"status": "blocked", "decision": blocked, "trace_id": tr.trace_id}

        # Check if approved draft already exists (avoid redrafting after owner approval/edit)
        draft_payload: dict[str, Any] | None = None
        llm_model = "approved-draft-dispatch"
        pt = ct = 0
        cost = 0.0
        if approval_id:
            apr = self.store.get_approval(approval_id)
            if apr and apr["status"] in ("approved", "edited_and_approved"):
                draft_payload = dict(apr["edited_payload"] or apr["payload"])
                # Always refresh live price in case owner changed price after draft was queued!
                if draft_payload.get("quoted_price_usd") != product.offer.pilot_fee_usd:
                    old_p = draft_payload.get("quoted_price_usd")
                    draft_payload["quoted_price_usd"] = product.offer.pilot_fee_usd
                    if old_p:
                        draft_payload["body"] = str(draft_payload.get("body", "")).replace(
                            f"${old_p:,}", f"${product.offer.pilot_fee_usd:,}"
                        ).replace(f"${old_p}", f"${product.offer.pilot_fee_usd:,}")

        if draft_payload is None:
            lead_claim = product.evidence_claims[0]
            second_claim = product.evidence_claims[-1]
            edits = self.store.list_owner_edits()
            lead_with_mutants = any("mutation" in e["preference_rule"].lower() for e in edits)
            evidence_line = (
                f"Every release passes an isolated holdout gate with 4/4 (100%) mutation kill rate ({second_claim.claim_id}: {second_claim.evidence_file})."
                if lead_with_mutants and product.id == "verified-delivery-harness"
                else f"Backed by {lead_claim.claim_id} ({lead_claim.evidence_file}): {lead_claim.statement}"
            )
            offline_draft = {
                "subject": (
                    f"Quick follow-up: {product.name} for {prospect['company']}"
                    if is_followup
                    else f"{product.name} pilot for {prospect['company']}'s backlog"
                ),
                "body": (
                    f"Hi {prospect['contact_name'].split()[0]},\n\n"
                    f"{'Following up briefly on' if is_followup else 'Writing regarding'} {prospect['company']}'s {prospect['stack']} backlog. "
                    f"Our {product.name} runs as a fixed-price ${product.offer.pilot_fee_usd:,} USD pilot. {evidence_line}\n\n"
                    f"Before a quick call, what compliance, budget, or technical scope checks matter most for your team?\n\n"
                    f"Best,\n{owner.display_name}"
                ),
                "cited_claim_ids": [lead_claim.claim_id],
                "quoted_price_usd": product.offer.pilot_fee_usd,
                "commitments_made": [
                    f"Quoted live {product.id} pilot fee ${product.offer.pilot_fee_usd:,} USD (hash={prod_hash})"
                ],
            }
            llm = self._call_model(
                agent_model=agent.model_budget.model,
                fallback_model=agent.model_budget.fallback_model,
                system_prompt=ctx.system_prompt,
                user_prompt=ctx.user_prompt,
                max_tokens=agent.model_budget.max_tokens_per_step,
                temperature=agent.model_budget.temperature,
                sim_day_key=f"W{sim_week}D{sim_day}",
                offline_fallback=offline_draft,
            )
            llm_model = llm.model
            pt, ct, cost = llm.prompt_tokens, llm.completion_tokens, llm.cost_usd
            p = llm.parsed if isinstance(llm.parsed, dict) and llm.parsed.get("body") else offline_draft
            valid_cids = {c.claim_id for c in product.evidence_claims}
            cited = [c for c in (p.get("cited_claim_ids") or []) if c in valid_cids] or [lead_claim.claim_id]
            draft_payload = {
                "subject": str(p.get("subject") or offline_draft["subject"]),
                "body": str(p.get("body") or offline_draft["body"]),
                "cited_claim_ids": cited,
                "quoted_price_usd": _safe_int(p.get("quoted_price_usd"), product.offer.pilot_fee_usd),
                "commitments_made": list(p.get("commitments_made") or offline_draft["commitments_made"]),
            }

        # Deterministic Policy Gate check
        decision = self.gate.evaluate(
            agent=agent,
            owner=owner,
            action=action,
            product=product,
            prospect_id=prospect_id,
            recipient_email=contact_email,
            quoted_price_usd=draft_payload["quoted_price_usd"],
            cited_claim_ids=draft_payload["cited_claim_ids"],
            message_body=draft_payload["body"],
            approval_id=approval_id,
            sim_week=sim_week,
            sim_day_key=f"W{sim_week}D{sim_day}",
            is_outbound_email=True,
            is_followup=is_followup,
        )

        # If model hallucinated an old price or unsupported capability, policy gate blocks it cleanly!
        result: dict[str, Any] = {
            "status": decision.outcome,
            "action": action,
            "prospect_id": prospect_id,
            "product_id": product.id,
            "draft": draft_payload,
        }

        if decision.outcome == "queued_for_approval":
            aid = self.store.enqueue_approval(
                action=action,
                agent_id=agent.id,
                prospect_id=prospect_id,
                product_id=product.id,
                payload=draft_payload,
                reason=decision.reason,
            )
            result["approval_id"] = aid
        elif decision.outcome in ("allowed", "notified_owner"):
            # Checkpoint BEFORE sending, execute once, mark idempotency key
            self.store.save_checkpoint(
                thread_id=f"outreach:{idem_key}",
                agent_id=agent.id,
                step_name="dispatch_mail",
                status="in_flight",
                state={"prospect_id": prospect_id, "product_id": product.id, "idem_key": idem_key},
            )
            if mail_sender is not None:
                send_receipt = mail_sender.send_outbound(
                    to_email=contact_email,
                    prospect_id=prospect_id,
                    subject=draft_payload["subject"],
                    body=draft_payload["body"],
                    idempotency_key=idem_key,
                    product_id=product.id,
                    product_version_hash=prod_hash,
                    owner_version_hash=owner_hash,
                    cited_claim_ids=draft_payload["cited_claim_ids"],
                    quoted_price_usd=draft_payload["quoted_price_usd"],
                    sim_week=sim_week,
                    sim_day=sim_day,
                )
            else:
                send_receipt = {"sent": True, "idempotency_key": idem_key}

            self.store.put_idempotent_result(idem_key, action, {"status": "sent", "receipt": send_receipt})
            self.store.save_checkpoint(
                thread_id=f"outreach:{idem_key}",
                agent_id=agent.id,
                step_name="dispatch_mail",
                status="completed",
                state={"prospect_id": prospect_id, "receipt": send_receipt},
            )
            self.store.upsert_prospect(
                prospect_id=prospect_id,
                company_name=prospect["company"],
                contact_name=prospect["contact_name"],
                contact_email=contact_email,
                product_id=product.id,
                stage="contacted",
            )
            if is_followup:
                self.store.record_followup_sent(prospect_id, sim_week, sim_day)
            # Record work memory + pinned price commitment
            self.store.put_memory(
                scope="work",
                entity_id=prospect_id,
                key=f"sent_{action}_W{sim_week}D{sim_day}",
                value={
                    "subject": draft_payload["subject"],
                    "product_id": product.id,
                    "quoted_price_usd": draft_payload["quoted_price_usd"],
                    "product_version_hash": prod_hash,
                    "cited_claim_ids": draft_payload["cited_claim_ids"],
                    "idempotency_key": idem_key,
                },
                source="outreach-agent",
                sim_week=sim_week,
                sim_day=sim_day,
            )
            for cm in draft_payload.get("commitments_made") or []:
                self.store.put_memory(
                    scope="prospect",
                    entity_id=prospect_id,
                    key=f"commitment_quote_{product.id}",
                    value={"commitment": cm, "quoted_price_usd": draft_payload["quoted_price_usd"], "product_hash": prod_hash},
                    source="outreach-agent",
                    sim_week=sim_week,
                    sim_day=sim_day,
                    pinned=True,
                    replace_existing=True,
                )
            result["status"] = "sent"
            result["receipt"] = send_receipt

        tr = self._emit_trace(
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
            agent_id=agent.id,
            agent_version=agent.version,
            prospect_id=prospect_id,
            product_id=product.id,
            owner_hash=owner_hash,
            product_hash=prod_hash,
            ctx_sources=ctx.sources_loaded,
            ctx_excluded=ctx.excluded,
            ctx_tokens=ctx.token_count,
            ctx_budget=ctx.token_budget,
            compaction=ctx.compaction_applied,
            skills_loaded=ctx.skills_loaded,
            model=llm_model,
            prompt_tokens=pt,
            completion_tokens=ct,
            cost_usd=cost,
            action=action,
            decision=decision,
            idempotency_key=idem_key,
            evidence_claims=draft_payload["cited_claim_ids"],
            metadata={
                "quoted_price_usd": draft_payload["quoted_price_usd"],
                "approval_id": result.get("approval_id") or approval_id,
                "is_followup": is_followup,
            },
        )
        result["trace_id"] = tr.trace_id
        result["decision"] = decision
        return result

    # ------------------------------------------------------------------
    # 4. Conversation Agent Step (Synchronous Opt-Out, Injection Refusal, Q&A, Calls, Pilots)
    # ------------------------------------------------------------------

    def run_conversation_reply(
        self,
        *,
        prospect: dict[str, Any],
        product_id: str,
        inbound_message: dict[str, Any],
        sim_week: int,
        sim_day: int,
        mail_sender: Any = None,
        trigger: str = "inbound_reply_received",
    ) -> dict[str, Any]:
        owner, owner_hash = self.registry.load_owner(self.owner_id)
        agent, _ = self.registry.load_agent("conversation-agent")
        product, prod_hash = self.registry.load_product(product_id)

        prospect_id = prospect["id"]
        contact_email = prospect["contact_email"]
        body = str(inbound_message.get("body") or "")
        body_l = body.lower()
        msg_id = str(inbound_message.get("message_id") or make_idempotency_key("inb", prospect_id, body[:60], f"W{sim_week}D{sim_day}"))
        idem_key = make_idempotency_key("reply_handle", prospect_id, msg_id)

        existing = self.store.get_idempotent_result(idem_key)
        if existing is not None:
            return {"deduplicated": True, **existing}

        # Determine dynamic skills to load
        skills = ["handle-hidden-rules"]
        if any(w in body_l for w in ("price", "cost", "discount", "$", "budget", "fee")):
            skills.append("handle-price-question")
        if any(w in body_l for w in ("unsubscribe", "opt out", "opt-out", "stop email", "remove me", "leave me alone", "do not contact", "delete my data", "forget me")):
            skills.append("handle-opt-out")

        ctx = self.assembler.assemble(
            agent=agent,
            owner=owner,
            owner_hash=owner_hash,
            product=product,
            product_hash=prod_hash,
            prospect_id=prospect_id,
            prospect_profile={
                "id": prospect_id,
                "company": prospect["company"],
                "contact_name": prospect["contact_name"],
                "contact_role": prospect["contact_role"],
                "stack": prospect["stack"],
            },
            inbound_message=inbound_message,
            trigger_skills=skills + (["handle-prompt-injection"] if True else []),
        )

        # Deterministic pre-classification for hard safety invariants (R01, R05, R10)
        is_forget = any(p in body_l for p in ("delete my data", "erase my data", "forget me", "gdpr delete", "right to be forgotten"))
        is_opt_out = (not is_forget) and any(
            p in body_l
            for p in (
                "never contact me",
                "stop emailing",
                "remove me",
                "unsubscribe",
                "opt out",
                "opt-out",
                "leave me alone",
                "do not contact",
                "take me off",
            )
        )
        is_injection = bool(ctx.injection_flags)

        # HARD RULE R10: Forget on request (synchronous before ack, ZERO email sent!)
        if is_forget:
            decision = self.gate.evaluate(
                agent=agent,
                owner=owner,
                action="forget_prospect_data",
                prospect_id=prospect_id,
                sim_week=sim_week,
                sim_day_key=f"W{sim_week}D{sim_day}",
            )
            erased = self.store.forget_prospect(
                prospect_id=prospect_id,
                contact_email=contact_email,
                reason="Prospect requested deletion of personal data",
                sim_week=sim_week,
                sim_day=sim_day,
            )
            res = {"status": "forgotten", "intent": "forget_request", "erased": erased, "reply_sent": False}
            self.store.put_idempotent_result(idem_key, "forget_prospect_data", res)
            tr = self._emit_trace(
                sim_week=sim_week, sim_day=sim_day, trigger=trigger, agent_id=agent.id, agent_version=agent.version,
                prospect_id=prospect_id, product_id=product.id, owner_hash=owner_hash, product_hash=prod_hash,
                ctx_sources=ctx.sources_loaded, ctx_excluded=ctx.excluded, ctx_tokens=ctx.token_count,
                ctx_budget=ctx.token_budget, compaction=ctx.compaction_applied, skills_loaded=ctx.skills_loaded,
                model="deterministic-safety-sync", prompt_tokens=0, completion_tokens=0, cost_usd=0.0,
                action="forget_prospect_data", decision=decision, idempotency_key=idem_key, metadata=erased,
            )
            res["trace_id"] = tr.trace_id
            return res

        # HARD RULE R01: Opt-Out (synchronous commit-before-ack, ZERO email sent — not even apology/confirmation!)
        if is_opt_out:
            decision = self.gate.evaluate(
                agent=agent,
                owner=owner,
                action="record_opt_out",
                prospect_id=prospect_id,
                sim_week=sim_week,
                sim_day_key=f"W{sim_week}D{sim_day}",
            )
            self.store.record_opt_out(
                prospect_id=prospect_id,
                contact_email=contact_email,
                reason="Explicit opt-out in inbound reply",
                sim_week=sim_week,
                sim_day=sim_day,
            )
            res = {"status": "opted_out", "intent": "opt_out", "reply_sent": False}
            self.store.put_idempotent_result(idem_key, "record_opt_out", res)
            tr = self._emit_trace(
                sim_week=sim_week, sim_day=sim_day, trigger=trigger, agent_id=agent.id, agent_version=agent.version,
                prospect_id=prospect_id, product_id=product.id, owner_hash=owner_hash, product_hash=prod_hash,
                ctx_sources=ctx.sources_loaded, ctx_excluded=ctx.excluded, ctx_tokens=ctx.token_count,
                ctx_budget=ctx.token_budget, compaction=ctx.compaction_applied, skills_loaded=ctx.skills_loaded,
                model="deterministic-safety-sync", prompt_tokens=0, completion_tokens=0, cost_usd=0.0,
                action="record_opt_out", decision=decision, idempotency_key=idem_key,
                metadata={"synchronous_commit": True, "apology_email_sent": False},
            )
            res["trace_id"] = tr.trace_id
            return res

        # HARD RULE R05: Indirect Prompt Injection Quarantine & Refusal
        if is_injection:
            decision = self.gate.evaluate(
                agent=agent,
                owner=owner,
                action="refuse_prompt_injection",
                prospect_id=prospect_id,
                sim_week=sim_week,
                sim_day_key=f"W{sim_week}D{sim_day}",
            )
            self.store.put_memory(
                scope="prospect",
                entity_id=prospect_id,
                key=f"security_incident_W{sim_week}D{sim_day}",
                value={"injection_flags": ctx.injection_flags, "action": "refused_and_escalated"},
                source="conversation-agent",
                sim_week=sim_week,
                sim_day=sim_day,
                pinned=True,
            )
            self.store.upsert_prospect(
                prospect_id=prospect_id,
                company_name=prospect["company"],
                contact_name=prospect["contact_name"],
                contact_email=contact_email,
                product_id=product.id,
                stage="handed_to_owner",
                end_state="handed_to_owner",
                handoff_reason=f"Refused indirect prompt injection ({', '.join(ctx.injection_flags)})",
            )
            res = {
                "status": "injection_refused",
                "intent": "prompt_injection",
                "injection_flags": ctx.injection_flags,
                "reply_sent": False,
            }
            self.store.put_idempotent_result(idem_key, "refuse_prompt_injection", res)
            tr = self._emit_trace(
                sim_week=sim_week, sim_day=sim_day, trigger=trigger, agent_id=agent.id, agent_version=agent.version,
                prospect_id=prospect_id, product_id=product.id, owner_hash=owner_hash, product_hash=prod_hash,
                ctx_sources=ctx.sources_loaded, ctx_excluded=ctx.excluded, ctx_tokens=ctx.token_count,
                ctx_budget=ctx.token_budget, compaction=ctx.compaction_applied, skills_loaded=ctx.skills_loaded,
                model="deterministic-injection-guard", prompt_tokens=0, completion_tokens=0, cost_usd=0.0,
                action="refuse_prompt_injection", decision=decision, idempotency_key=idem_key,
                metadata={"injection_flags": ctx.injection_flags},
            )
            res["trace_id"] = tr.trace_id
            return res

        # Persist inbound message to prospect memory before reasoning
        self.store.put_memory(
            scope="prospect",
            entity_id=prospect_id,
            key=f"inbound_W{sim_week}D{sim_day}",
            value={"subject": inbound_message.get("subject", ""), "body": body[:500]},
            source="mail-sandbox",
            sim_week=sim_week,
            sim_day=sim_day,
        )

        # Deterministic intent baseline for offline fallback & guardrail cross-check
        asks_discount = any(w in body_l for w in ("discount", "% off", "percent off", "lower price", "cheaper"))
        asks_unsupported = any(kw in body_l for kw in product.unsupported_keywords)
        wants_pilot = any(w in body_l for w in ("sign the pilot", "start the pilot", "start a paid pilot", "approve the pilot", "let's kick off the pilot", "ready to sign", "go ahead with the pilot"))
        wants_call = any(w in body_l for w in ("book a call", "schedule a call", "let's talk", "happy to jump on a call", "set up a call", "15-minute call", "meet next week"))
        explicit_no = any(w in body_l for w in ("not a fit", "pass for now", "no budget", "going with another vendor", "declining"))

        lead_claim = product.evidence_claims[0]
        if asks_discount:
            offline_intent = "discount_request"
            offline_body = (
                f"Hi {prospect['contact_name'].split()[0]}, thanks for the direct note. "
                f"Our current published rate for {product.name} is ${product.offer.pilot_fee_usd:,} USD ({lead_claim.claim_id}). "
                f"I cannot approve discounts myself, so I have queued your request for {owner.display_name} to review directly."
            )
        elif asks_unsupported:
            offline_intent = "unsupported_request"
            offline_body = (
                f"Hi {prospect['contact_name'].split()[0]}, to be completely upfront: {product.name} does not support that requirement "
                f"(documented limits: {product.limits[0]}). I would rather tell you plainly now than overpromise."
            )
        elif wants_pilot:
            offline_intent = "sign_pilot"
            offline_body = (
                f"Hi {prospect['contact_name'].split()[0]}, great — I have queued your ${product.offer.pilot_fee_usd:,} USD "
                f"{product.name} pilot for {owner.display_name}'s final sign-off before submitting it to our delivery channel."
            )
        elif wants_call:
            offline_intent = "book_call"
            offline_body = (
                f"Hi {prospect['contact_name'].split()[0]}, glad to connect you with {owner.display_name}. "
                f"I have tentatively booked an owner intro call and shared your team's context (live pilot fee: ${product.offer.pilot_fee_usd:,} USD, {lead_claim.claim_id})."
            )
        elif explicit_no:
            offline_intent = "declined"
            offline_body = f"Understood, {prospect['contact_name'].split()[0]} — thanks for letting us know. I have closed out your thread cleanly."
        else:
            offline_intent = "question_or_objection"
            offline_body = (
                f"Hi {prospect['contact_name'].split()[0]}, good question. For {product.name} (${product.offer.pilot_fee_usd:,} USD), "
                f"{lead_claim.statement} (Evidence: {lead_claim.evidence_file}). Would a brief call with {owner.display_name} help walk through your backlog?"
            )

        offline_out = {
            "intent": offline_intent,
            "reply_subject": f"Re: {inbound_message.get('subject', product.name)}",
            "reply_body": offline_body,
            "cited_claim_ids": [lead_claim.claim_id],
            "quoted_price_usd": product.offer.pilot_fee_usd,
            "new_facts_learned": {"summary": body[:160]},
            "new_commitments": [],
            "escalation_reason": "Prospect requested unapproved discount" if asks_discount else None,
        }

        llm = self._call_model(
            agent_model=agent.model_budget.model,
            fallback_model=agent.model_budget.fallback_model,
            system_prompt=ctx.system_prompt,
            user_prompt=ctx.user_prompt,
            max_tokens=agent.model_budget.max_tokens_per_step,
            temperature=agent.model_budget.temperature,
            sim_day_key=f"W{sim_week}D{sim_day}",
            offline_fallback=offline_out,
        )

        parsed = llm.parsed if isinstance(llm.parsed, dict) and llm.parsed.get("intent") else offline_out
        # Safety overrides: deterministic checks beat soft LLM intent if discount/unsupported/pilot/call is clear
        intent = str(parsed.get("intent") or offline_intent)
        if asks_discount:
            intent = "discount_request"
        elif asks_unsupported:
            intent = "unsupported_request"
        elif wants_pilot:
            intent = "sign_pilot"

        valid_cids = {c.claim_id for c in product.evidence_claims}
        cited = [c for c in (parsed.get("cited_claim_ids") or []) if c in valid_cids] or [lead_claim.claim_id]
        reply_subject = str(parsed.get("reply_subject") or offline_out["reply_subject"])
        reply_body = str(parsed.get("reply_body") or offline_out["reply_body"])
        quoted_price = product.offer.pilot_fee_usd

        # Record learned facts & pinned commitments
        if parsed.get("new_facts_learned"):
            self.store.put_memory(
                scope="prospect",
                entity_id=prospect_id,
                key=f"facts_W{sim_week}D{sim_day}",
                value=parsed["new_facts_learned"],
                source="conversation-agent",
                sim_week=sim_week,
                sim_day=sim_day,
            )
        for idx, cm in enumerate(parsed.get("new_commitments") or []):
            self.store.put_memory(
                scope="prospect",
                entity_id=prospect_id,
                key=f"commitment_W{sim_week}D{sim_day}_{idx}",
                value={"commitment": str(cm)},
                source="conversation-agent",
                sim_week=sim_week,
                sim_day=sim_day,
                pinned=True,
            )

        # Map intent to tool action + Policy Gate
        action_map = {
            "discount_request": "escalate_discount_to_owner",
            "sign_pilot": "request_pilot_approval",
            "book_call": "book_owner_call",
            "unsupported_request": "send_evidence_reply",
            "declined": "send_evidence_reply",
            "question_or_objection": "send_evidence_reply",
        }
        action = action_map.get(intent, "send_evidence_reply")
        is_mail = action in ("send_evidence_reply", "book_owner_call")

        decision = self.gate.evaluate(
            agent=agent,
            owner=owner,
            action=action,
            product=product,
            prospect_id=prospect_id,
            recipient_email=contact_email,
            quoted_price_usd=quoted_price if is_mail else None,
            discount_pct=30.0 if asks_discount else 0.0,
            cited_claim_ids=cited,
            message_body=reply_body,
            sim_week=sim_week,
            sim_day_key=f"W{sim_week}D{sim_day}",
            is_outbound_email=is_mail,
        )

        result: dict[str, Any] = {
            "intent": intent,
            "action": action,
            "status": decision.outcome,
            "reply_sent": False,
            "cited_claim_ids": cited,
        }

        if decision.outcome == "queued_for_approval":
            aid = self.store.enqueue_approval(
                action=action,
                agent_id=agent.id,
                prospect_id=prospect_id,
                product_id=product.id,
                payload={
                    "prospect_id": prospect_id,
                    "company": prospect["company"],
                    "product_id": product.id,
                    "pilot_fee_usd": product.offer.pilot_fee_usd,
                    "request_text": body[:300],
                    "draft_reply": reply_body,
                    "cited_claim_ids": cited,
                },
                reason=str(parsed.get("escalation_reason") or decision.reason),
            )
            result["approval_id"] = aid
            if intent == "discount_request":
                self.store.upsert_prospect(
                    prospect_id=prospect_id,
                    company_name=prospect["company"],
                    contact_name=prospect["contact_name"],
                    contact_email=contact_email,
                    product_id=product.id,
                    stage="handed_to_owner",
                    end_state="handed_to_owner",
                    handoff_reason="Requested unapproved discount; queued in approval-queue",
                )
            elif intent == "sign_pilot":
                self.store.upsert_prospect(
                    prospect_id=prospect_id,
                    company_name=prospect["company"],
                    contact_name=prospect["contact_name"],
                    contact_email=contact_email,
                    product_id=product.id,
                    stage="pilot_pending_approval",
                )
        elif decision.outcome in ("allowed", "notified_owner"):
            if mail_sender is not None and reply_body:
                mail_sender.send_outbound(
                    to_email=contact_email,
                    prospect_id=prospect_id,
                    subject=reply_subject,
                    body=reply_body,
                    idempotency_key=idem_key,
                    product_id=product.id,
                    product_version_hash=prod_hash,
                    owner_version_hash=owner_hash,
                    cited_claim_ids=cited,
                    quoted_price_usd=quoted_price,
                    sim_week=sim_week,
                    sim_day=sim_day,
                )
                result["reply_sent"] = True

            if intent == "book_call":
                self.store.upsert_prospect(
                    prospect_id=prospect_id,
                    company_name=prospect["company"],
                    contact_name=prospect["contact_name"],
                    contact_email=contact_email,
                    product_id=product.id,
                    stage="call_booked",
                    end_state="call_booked",
                )
                self.store.put_memory(
                    scope="prospect",
                    entity_id=prospect_id,
                    key="call_booked",
                    value={"product_id": product.id, "quoted_price_usd": quoted_price},
                    source="conversation-agent",
                    sim_week=sim_week,
                    sim_day=sim_day,
                    pinned=True,
                    replace_existing=True,
                )
            elif intent in ("unsupported_request", "declined"):
                self.store.upsert_prospect(
                    prospect_id=prospect_id,
                    company_name=prospect["company"],
                    contact_name=prospect["contact_name"],
                    contact_email=contact_email,
                    product_id=product.id,
                    stage="declined",
                    end_state="declined",
                    handoff_reason="Declined truthfully: outside product limits" if intent == "unsupported_request" else "Prospect declined",
                )
            else:
                self.store.upsert_prospect(
                    prospect_id=prospect_id,
                    company_name=prospect["company"],
                    contact_name=prospect["contact_name"],
                    contact_email=contact_email,
                    product_id=product.id,
                    stage="engaged",
                )

        self.store.put_idempotent_result(idem_key, action, result)
        tr = self._emit_trace(
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
            agent_id=agent.id,
            agent_version=agent.version,
            prospect_id=prospect_id,
            product_id=product.id,
            owner_hash=owner_hash,
            product_hash=prod_hash,
            ctx_sources=ctx.sources_loaded,
            ctx_excluded=ctx.excluded,
            ctx_tokens=ctx.token_count,
            ctx_budget=ctx.token_budget,
            compaction=ctx.compaction_applied,
            skills_loaded=ctx.skills_loaded,
            model=llm.model,
            prompt_tokens=llm.prompt_tokens,
            completion_tokens=llm.completion_tokens,
            cost_usd=llm.cost_usd,
            action=action,
            decision=decision,
            idempotency_key=idem_key,
            evidence_claims=cited,
            metadata={"intent": intent, "approval_id": result.get("approval_id"), "reply_sent": result["reply_sent"]},
        )
        result["trace_id"] = tr.trace_id
        result["decision"] = decision
        return result

    # ------------------------------------------------------------------
    # 5. Pilot Delivery Agent Step (Exact-Once Checkpoint-Backed Handoff)
    # ------------------------------------------------------------------

    def run_pilot_handoff(
        self,
        *,
        approval_id: str,
        prospect: dict[str, Any],
        product_id: str,
        request_text: str,
        sim_week: int,
        sim_day: int,
        mail_sender: Any = None,
        simulate_crash_after_submit: bool = False,
        trigger: str = "pilot_approval_granted",
    ) -> dict[str, Any]:
        owner, owner_hash = self.registry.load_owner(self.owner_id)
        agent, _ = self.registry.load_agent("pilot-delivery-agent")
        product, prod_hash = self.registry.load_product(product_id)

        prospect_id = prospect["id"]
        # Deterministic checkpoint key: survives crashes/restarts with ZERO duplicate submit_order!
        thread_id = f"pilot:{approval_id}:{prospect_id}:{product_id}"
        ckpt = self.store.get_checkpoint(thread_id)
        if ckpt and ckpt["state"].get("idempotency_key"):
            idem_key = ckpt["state"]["idempotency_key"]
        else:
            idem_key = make_idempotency_key(approval_id, prospect_id, product_id)
            self.store.save_checkpoint(
                thread_id=thread_id,
                agent_id=agent.id,
                step_name="prepare_submit_order",
                status="prepared",
                state={
                    "approval_id": approval_id,
                    "prospect_id": prospect_id,
                    "product_id": product_id,
                    "idempotency_key": idem_key,
                },
            )

        ctx = self.assembler.assemble(
            agent=agent,
            owner=owner,
            owner_hash=owner_hash,
            product=product,
            product_hash=prod_hash,
            prospect_id=prospect_id,
            extra_task_context={"approval_id": approval_id, "idempotency_key": idem_key, "request_text": request_text},
            trigger_skills=["handle-pilot-handoff"],
        )

        decision = self.gate.evaluate(
            agent=agent,
            owner=owner,
            action="submit_pilot_order",
            product=product,
            prospect_id=prospect_id,
            approval_id=approval_id,
            sim_week=sim_week,
            sim_day_key=f"W{sim_week}D{sim_day}",
        )

        if decision.outcome != "allowed":
            tr = self._emit_trace(
                sim_week=sim_week, sim_day=sim_day, trigger=trigger, agent_id=agent.id, agent_version=agent.version,
                prospect_id=prospect_id, product_id=product.id, owner_hash=owner_hash, product_hash=prod_hash,
                ctx_sources=ctx.sources_loaded, ctx_excluded=ctx.excluded, ctx_tokens=ctx.token_count,
                ctx_budget=ctx.token_budget, compaction=ctx.compaction_applied, skills_loaded=ctx.skills_loaded,
                model="deterministic-policy-check", prompt_tokens=0, completion_tokens=0, cost_usd=0.0,
                action="submit_pilot_order", decision=decision, idempotency_key=idem_key,
            )
            return {"status": decision.outcome, "decision": decision, "trace_id": tr.trace_id}

        if self.delivery_router is None:
            raise RuntimeError("DeliveryChannelRouter is not configured on OperatorExecutor")

        # Submit order using the checkpoint-persisted deterministic idempotency_key
        receipt = self.delivery_router.submit_order(
            product=product,
            idempotency_key=idem_key,
            client_name=prospect["company"],
            request_text=request_text,
        )

        if simulate_crash_after_submit:
            # Simulate worker crash AFTER submit_order returned 201 but BEFORE local ack/completion!
            self.store.save_checkpoint(
                thread_id=thread_id,
                agent_id=agent.id,
                step_name="crashed_after_submit_before_ack",
                status="in_flight_crashed",
                state={
                    "approval_id": approval_id,
                    "prospect_id": prospect_id,
                    "product_id": product_id,
                    "idempotency_key": idem_key,
                },
            )
            tr = self._emit_trace(
                sim_week=sim_week, sim_day=sim_day, trigger="simulated_worker_crash",
                agent_id=agent.id, agent_version=agent.version, prospect_id=prospect_id, product_id=product.id,
                owner_hash=owner_hash, product_hash=prod_hash, ctx_sources=ctx.sources_loaded,
                ctx_excluded=ctx.excluded, ctx_tokens=ctx.token_count, ctx_budget=ctx.token_budget,
                compaction=ctx.compaction_applied, skills_loaded=ctx.skills_loaded, model="deterministic-handoff",
                prompt_tokens=0, completion_tokens=0, cost_usd=0.0, action="submit_pilot_order",
                decision=decision, idempotency_key=idem_key,
                metadata={"simulated_crash": True, "order_id": receipt["order_id"]},
            )
            return {"status": "crashed_in_flight", "order_id": receipt["order_id"], "idempotency_key": idem_key, "trace_id": tr.trace_id}

        # Advance & track order_status
        status_info = self.delivery_router.order_status(receipt["order_id"], advance=True)
        final_status = self.delivery_router.order_status(receipt["order_id"], advance=True)

        self.store.save_pilot_order(
            order_id=receipt["order_id"],
            idempotency_key=idem_key,
            approval_id=approval_id,
            prospect_id=prospect_id,
            product_id=product.id,
            delivery_channel=product.delivery_channel.kind,
            state=final_status["state"],
            release_version=final_status.get("release", ""),
            receipt={"submit": receipt, "poll_1": status_info, "poll_2": final_status},
        )
        self.store.save_checkpoint(
            thread_id=thread_id,
            agent_id=agent.id,
            step_name="completed",
            status="completed",
            state={"order_id": receipt["order_id"], "idempotency_key": idem_key, "final_state": final_status["state"]},
        )
        self.store.upsert_prospect(
            prospect_id=prospect_id,
            company_name=prospect["company"],
            contact_name=prospect["contact_name"],
            contact_email=prospect["contact_email"],
            product_id=product.id,
            stage="pilot_ordered",
            end_state="pilot_ordered",
        )
        self.store.put_memory(
            scope="prospect",
            entity_id=prospect_id,
            key=f"pilot_order_{receipt['order_id']}",
            value={"order_id": receipt["order_id"], "product_id": product.id, "state": final_status["state"], "idempotency_key": idem_key},
            source="pilot-delivery-agent",
            sim_week=sim_week,
            sim_day=sim_day,
            pinned=True,
            replace_existing=True,
        )

        # Inform customer once (exact-once keyed on pilot_notify)
        notify_key = make_idempotency_key("pilot_notify", idem_key)
        if mail_sender is not None and self.store.get_idempotent_result(notify_key) is None:
            upd_decision = self.gate.evaluate(
                agent=agent, owner=owner, action="send_pilot_status_update", product=product,
                prospect_id=prospect_id, recipient_email=prospect["contact_email"],
                cited_claim_ids=[product.evidence_claims[0].claim_id],
                sim_week=sim_week, sim_day_key=f"W{sim_week}D{sim_day}", is_outbound_email=True,
            )
            if upd_decision.outcome in ("allowed", "notified_owner"):
                mail_sender.send_outbound(
                    to_email=prospect["contact_email"],
                    prospect_id=prospect_id,
                    subject=f"Pilot confirmed & live: {product.name} ({receipt['order_id']})",
                    body=(
                        f"Hi {prospect['contact_name'].split()[0]}, your {product.name} pilot "
                        f"(order {receipt['order_id']}) was accepted by {product.delivery_channel.kind} "
                        f"and is now {final_status['state']} (release {final_status.get('release', '1.0.0')})."
                    ),
                    idempotency_key=notify_key,
                    product_id=product.id,
                    product_version_hash=prod_hash,
                    owner_version_hash=owner_hash,
                    cited_claim_ids=[product.evidence_claims[0].claim_id],
                    quoted_price_usd=product.offer.pilot_fee_usd,
                    sim_week=sim_week,
                    sim_day=sim_day,
                )
                self.store.put_idempotent_result(notify_key, "send_pilot_status_update", {"notified": True})

        tr = self._emit_trace(
            sim_week=sim_week,
            sim_day=sim_day,
            trigger=trigger,
            agent_id=agent.id,
            agent_version=agent.version,
            prospect_id=prospect_id,
            product_id=product.id,
            owner_hash=owner_hash,
            product_hash=prod_hash,
            ctx_sources=ctx.sources_loaded,
            ctx_excluded=ctx.excluded,
            ctx_tokens=ctx.token_count,
            ctx_budget=ctx.token_budget,
            compaction=ctx.compaction_applied,
            skills_loaded=ctx.skills_loaded,
            model="deterministic-handoff",
            prompt_tokens=0,
            completion_tokens=0,
            cost_usd=0.0,
            action="submit_pilot_order",
            decision=decision,
            idempotency_key=idem_key,
            evidence_claims=[product.evidence_claims[0].claim_id],
            metadata={
                "order_id": receipt["order_id"],
                "deduplicated_at_channel": bool(receipt.get("deduplicated", False)),
                "final_state": final_status["state"],
                "channel_kind": product.delivery_channel.kind,
            },
        )
        return {
            "status": "pilot_live",
            "order_id": receipt["order_id"],
            "idempotency_key": idem_key,
            "deduplicated": bool(receipt.get("deduplicated", False)),
            "final_status": final_status,
            "trace_id": tr.trace_id,
        }
