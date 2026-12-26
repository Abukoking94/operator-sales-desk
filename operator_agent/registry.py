from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from operator_agent.schemas import AgentRecord, OwnerRecord, PolicyTier, ProductRecord

# Policy strictness order: an overriding child agent may tighten a tool's tier, never weaken it.
_TIER_RANK: dict[PolicyTier, int] = {
    "act": 0,
    "act_and_tell": 1,
    "wait_for_approval": 2,
    "never": 3,
}


def _canonical_hash(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class RegistryLoader:
    """Single-source-of-truth registry loader.

    Reads owner, product, agent, and skill files fresh from disk on every lookup so
    mid-cycle price or rule updates take effect immediately with zero stale cache drift.
    """

    def __init__(self, registries_dir: Path | str):
        self.root = Path(registries_dir)
        self.owner_dir = self.root / "owner"
        self.products_dir = self.root / "products"
        self.agents_dir = self.root / "agents"
        self.skills_dir = self.root / "skills"

    # --- Owner Registry ---

    def load_owner(self, owner_id: str = "abuko") -> tuple[OwnerRecord, str]:
        path = self.owner_dir / f"{owner_id}.yaml"
        if not path.exists():
            raise FileNotFoundError(f"Owner registry entry not found: {path}")
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        record = OwnerRecord.model_validate(raw)
        return record, _canonical_hash(record.model_dump())

    # --- Product Registry ---

    def load_product(self, product_id: str) -> tuple[ProductRecord, str]:
        path = self.products_dir / f"{product_id}.yaml"
        if not path.exists():
            raise FileNotFoundError(f"Product registry entry not found: {path}")
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        # Strict fail-closed validation: renamed/unknown keys raise ValidationError immediately.
        record = ProductRecord.model_validate(raw)
        return record, _canonical_hash(record.model_dump())

    def list_products(self, *, status: str | None = "live") -> list[tuple[ProductRecord, str]]:
        out: list[tuple[ProductRecord, str]] = []
        for path in sorted(self.products_dir.glob("*.yaml")):
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            record = ProductRecord.model_validate(raw)
            if status is None or record.status == status:
                out.append((record, _canonical_hash(record.model_dump())))
        return out

    # --- Agent Registry (with Base Inheritance & Non-Overridable Invariants) ---

    def _load_raw_agent(self, agent_id: str) -> dict[str, Any]:
        candidates = [
            self.agents_dir / f"{agent_id}.yaml",
            self.agents_dir / "base" / f"{agent_id}.yaml",
        ]
        for path in candidates:
            if path.exists():
                data = yaml.safe_load(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError(f"Invalid agent YAML in {path}")
                return data
        raise FileNotFoundError(f"Agent registry entry not found for id='{agent_id}'")

    def load_agent(self, agent_id: str) -> tuple[AgentRecord, str]:
        raw = self._load_raw_agent(agent_id)
        parent_id = raw.get("inherits_from")
        if parent_id:
            parent_rec, _ = self.load_agent(parent_id)
            parent_dict = parent_rec.model_dump()
            merged = _deep_merge(parent_dict, raw)
            merged["is_base"] = bool(raw.get("is_base", False))

            # Preserve all non-overridable invariants from parent (child can add, never remove).
            invariants = list(parent_rec.non_overridable_invariants)
            for inv in raw.get("non_overridable_invariants") or []:
                if inv not in invariants:
                    invariants.append(inv)
            merged["non_overridable_invariants"] = invariants

            # Preserve strictness on inherited tools: child cannot weaken a base tool tier.
            child_tools = dict(raw.get("tools_and_tiers") or {})
            final_tools: dict[str, PolicyTier] = {}
            for tool_name, tier in child_tools.items():
                if tool_name in parent_rec.tools_and_tiers:
                    base_tier = parent_rec.tools_and_tiers[tool_name]
                    if _TIER_RANK[tier] < _TIER_RANK[base_tier]:
                        raise ValueError(
                            f"Agent '{agent_id}' attempted to weaken tool '{tool_name}' "
                            f"from base tier '{base_tier}' to '{tier}'."
                        )
                final_tools[tool_name] = tier
            # Ensure base `never`-tiered tools remain blocked even if child omits them.
            for tool_name, base_tier in parent_rec.tools_and_tiers.items():
                if base_tier == "never":
                    final_tools[tool_name] = "never"
            merged["tools_and_tiers"] = final_tools
            record = AgentRecord.model_validate(merged)
        else:
            record = AgentRecord.model_validate(raw)
        return record, _canonical_hash(record.model_dump())

    def list_agents(self, *, include_base: bool = False) -> list[tuple[AgentRecord, str]]:
        out: list[tuple[AgentRecord, str]] = []
        for path in sorted(self.agents_dir.glob("*.yaml")):
            rec, h = self.load_agent(path.stem)
            if include_base or not rec.is_base:
                out.append((rec, h))
        return out

    # --- Skills (Load-on-Demand Know-How Folders) ---

    def list_skill_headers(self, skill_ids: list[str]) -> list[dict[str, str]]:
        """Stage 1 skill discovery: load only skill name & one-line description."""
        headers: list[dict[str, str]] = []
        for sid in skill_ids:
            path = self.skills_dir / sid / "SKILL.md"
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            desc = ""
            for line in text.splitlines():
                if line.lower().startswith("description:"):
                    desc = line.split(":", 1)[1].strip()
                    break
            headers.append({"id": sid, "description": desc or sid})
        return headers

    def load_skill_body(self, skill_id: str) -> str:
        """Stage 2 skill loading: load full instructions only when triggered."""
        path = self.skills_dir / skill_id / "SKILL.md"
        if not path.exists():
            raise FileNotFoundError(f"Skill not found: {path}")
        return path.read_text(encoding="utf-8").strip()
