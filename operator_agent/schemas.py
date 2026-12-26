from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


PolicyTier = Literal["act", "act_and_tell", "wait_for_approval", "never"]
MemoryScope = Literal["prospect", "work", "business"]
ProductStatus = Literal["draft", "live", "paused", "retired"]


class StrictModel(BaseModel):
    """Fail-closed base model: unknown/renamed fields raise ValidationError instead of falling back."""

    model_config = ConfigDict(extra="forbid", frozen=False)


# ---------------------------------------------------------------------------
# Owner Registry Schema
# ---------------------------------------------------------------------------


class OwnerGoal(StrictModel):
    id: str
    description: str
    metric_name: str
    target_calls_booked: int = Field(ge=1)
    target_pilots_closed: int = Field(ge=1)
    horizon_weeks: int = Field(ge=1, le=52)


class OwnerRule(StrictModel):
    id: str = Field(pattern=r"^R[0-9]{2}$")
    title: str
    owner: str
    scope: str  # "business", "product:<id>", or "agent:<id>"
    policy_tier: PolicyTier
    effective_at: str
    rule_text: str


class ApprovalLimits(StrictModel):
    max_auto_discount_pct: float = Field(ge=0.0, le=100.0)
    max_daily_llm_spend_usd: float = Field(gt=0.0)
    max_followups_per_prospect_per_week: int = Field(ge=1, le=10)
    require_approval_for: list[str]


class OwnerRecord(StrictModel):
    schema_version: Literal["owner.v1"] = "owner.v1"
    id: str
    version: str
    display_name: str
    role: str
    contact_channel: str
    stand_in: str
    voice_and_tone: str
    goal: OwnerGoal
    approval_limits: ApprovalLimits
    rules: list[OwnerRule] = Field(min_length=10)
    updated_at: str


# ---------------------------------------------------------------------------
# Product Registry Schema
# ---------------------------------------------------------------------------


class EvidenceClaim(StrictModel):
    claim_id: str
    statement: str
    evidence_repo: str
    evidence_file: str
    measured_at: str


class ObjectionAnswer(StrictModel):
    objection: str
    answer: str
    evidence_claim_ids: list[str] = Field(min_length=1)


class DeliveryChannelSpec(StrictModel):
    kind: Literal["factory_contract_v1", "owner_console_sprint"]
    endpoint_hint: str
    operations: list[str] = Field(min_length=1)
    idempotency_required: bool = True


class ProductOffer(StrictModel):
    unit: str
    pilot_fee_usd: int = Field(gt=0)
    approved_discount_max_pct: float = Field(ge=0.0, le=100.0)
    pilot_terms: str
    lead_time_days: int = Field(ge=1)


class ProductLineageEntry(StrictModel):
    version: str
    changed_by: str
    changed_at: str
    reason: str


class ProductRecord(StrictModel):
    schema_version: Literal["product.v2"] = "product.v2"
    id: str
    version: str
    status: ProductStatus
    owner_id: str
    name: str
    what_it_delivers: str
    target_audience: str
    fit_signals: list[str] = Field(min_length=1)
    offer: ProductOffer
    evidence_claims: list[EvidenceClaim] = Field(min_length=1)
    limits: list[str] = Field(min_length=1)
    unsupported_keywords: list[str] = Field(default_factory=list)
    delivery_channel: DeliveryChannelSpec
    max_concurrent_pilots: int = Field(ge=1)
    objections: list[ObjectionAnswer] = Field(default_factory=list)
    serving_agents: list[str] = Field(min_length=1)
    lineage: list[ProductLineageEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def _verify_objection_claims_exist(self) -> "ProductRecord":
        valid_ids = {c.claim_id for c in self.evidence_claims}
        for obj in self.objections:
            missing = [cid for cid in obj.evidence_claim_ids if cid not in valid_ids]
            if missing:
                raise ValueError(
                    f"Objection '{obj.objection}' references unknown evidence claim IDs: {missing}"
                )
        return self


# ---------------------------------------------------------------------------
# Agent Registry Schema (Appendix A — Single Schema + Base Inheritance)
# ---------------------------------------------------------------------------


class ModelBudget(StrictModel):
    model: str
    fallback_model: str
    max_tokens_per_step: int = Field(ge=128, le=8192)
    max_cost_per_day_usd: float = Field(gt=0.0)
    max_turns: int = Field(ge=1, le=20)
    temperature: float = Field(ge=0.0, le=1.0, default=0.1)


class ContextRecipe(StrictModel):
    sources: list[str]
    form: str
    max_context_tokens: int = Field(ge=400, le=16000)
    write_back_scopes: list[MemoryScope]
    excluded: list[str]
    compaction_strategy: str = "summarize_history_keep_pinned_commitments"


class MemoryAccess(StrictModel):
    read_scopes: list[MemoryScope]
    write_scopes: list[MemoryScope]


class AgentLineage(StrictModel):
    version: str
    changed_by: str
    changed_at: str
    reason: str
    evals_passed: list[str] = Field(default_factory=list)


class AgentRecord(StrictModel):
    schema_version: Literal["agent.v1"] = "agent.v1"
    id: str
    version: str
    inherits_from: str | None = None
    is_base: bool = False
    role: str
    goal_measure: str
    instructions_template: str
    non_overridable_invariants: list[str] = Field(default_factory=list)
    model_budget: ModelBudget
    tools_and_tiers: dict[str, PolicyTier]
    context_recipe: ContextRecipe
    memory_access: MemoryAccess
    triggers: list[str]
    skills: list[str] = Field(default_factory=list)
    required_evals: list[str] = Field(default_factory=list)
    lineage: list[AgentLineage] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Runtime Trace, Memory, & Approval Models
# ---------------------------------------------------------------------------


class TraceRecord(StrictModel):
    trace_id: str
    timestamp: str
    sim_week: int
    sim_day: int
    trigger: str
    agent_id: str
    agent_version: str
    prospect_id: str | None = None
    product_id: str | None = None
    owner_version_hash: str
    product_version_hash: str | None = None
    context_sources: list[str]
    context_excluded: list[str]
    context_tokens: int
    context_budget_tokens: int
    compaction_applied: bool = False
    skills_loaded: list[str] = Field(default_factory=list)
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    action: str
    policy_tier: PolicyTier
    policy_outcome: Literal["allowed", "queued_for_approval", "blocked", "notified_owner"]
    idempotency_key: str | None = None
    evidence_claims_cited: list[str] = Field(default_factory=list)
    reason: str
    metadata: dict[str, Any] = Field(default_factory=dict)
