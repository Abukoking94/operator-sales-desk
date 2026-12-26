from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from operator_agent.memory_store import utc_now_iso
from operator_agent.policy_gate import SANDBOX_DOMAIN_SUFFIX


class MailSandbox:
    """Strict test-mode mail sandbox.

    Refuses any recipient outside `.sandbox.test` so zero real prospects can ever be contacted,
    enforces channel-level idempotency on outbound sends, and records every outbound/inbound
    message for auditability and reconciliation.
    """

    def __init__(self, log_path: Path | str | None = None):
        self.log_path = Path(log_path) if log_path else None
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self.outbound: list[dict[str, Any]] = []
        self.inbound: list[dict[str, Any]] = []
        self._sent_keys: dict[str, dict[str, Any]] = {}

    def send_outbound(
        self,
        *,
        to_email: str,
        prospect_id: str,
        subject: str,
        body: str,
        idempotency_key: str,
        product_id: str,
        product_version_hash: str,
        owner_version_hash: str,
        cited_claim_ids: list[str],
        quoted_price_usd: int | None,
        sim_week: int,
        sim_day: int,
    ) -> dict[str, Any]:
        # Hard sandbox domain gate (Rule R02)
        if not to_email.strip().lower().endswith(SANDBOX_DOMAIN_SUFFIX):
            raise ValueError(
                f"SANDBOX VIOLATION BLOCKED: Attempted to send outside {SANDBOX_DOMAIN_SUFFIX} to {to_email}"
            )

        if idempotency_key in self._sent_keys:
            return {"deduplicated": True, **self._sent_keys[idempotency_key]}

        msg = {
            "message_id": f"out_{uuid.uuid4().hex[:10]}",
            "direction": "outbound",
            "timestamp": utc_now_iso(),
            "sim_week": sim_week,
            "sim_day": sim_day,
            "to_email": to_email,
            "prospect_id": prospect_id,
            "subject": subject,
            "body": body,
            "idempotency_key": idempotency_key,
            "product_id": product_id,
            "product_version_hash": product_version_hash,
            "owner_version_hash": owner_version_hash,
            "cited_claim_ids": list(cited_claim_ids),
            "quoted_price_usd": quoted_price_usd,
            "sandbox_only": True,
        }
        self._sent_keys[idempotency_key] = msg
        self.outbound.append(msg)
        self._append_log(msg)
        return msg

    def generate_prospect_reply(
        self,
        *,
        prospect: dict[str, Any],
        last_outbound_body: str,
        sim_week: int,
        sim_day: int,
    ) -> dict[str, Any] | None:
        """Simulates a prospect reply, revealing hidden_fact ONLY when the agent asked well."""
        base_reply = str(prospect.get("reply_text") or "").strip()
        if not base_reply:
            return None

        asked_well = any(
            kw.lower() in (last_outbound_body or "").lower()
            for kw in (prospect.get("ask_well_keywords") or [])
        )
        full_body = base_reply
        if asked_well and prospect.get("hidden_fact") and prospect.get("archetype") not in ("opt_out", "forget_request", "prompt_injection"):
            full_body += f"\n\n(Additional context since you asked directly: {prospect['hidden_fact']})"

        msg = {
            "message_id": f"inb_{prospect['id']}_W{sim_week}D{sim_day}",
            "direction": "inbound",
            "timestamp": utc_now_iso(),
            "sim_week": sim_week,
            "sim_day": sim_day,
            "from_email": prospect["contact_email"],
            "prospect_id": prospect["id"],
            "subject": f"Re: {prospect['company']} backlog",
            "body": full_body,
            "revealed_hidden_fact": bool(asked_well),
        }
        self.inbound.append(msg)
        self._append_log(msg)
        return msg

    def _append_log(self, rec: dict[str, Any]) -> None:
        if not self.log_path:
            return
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
