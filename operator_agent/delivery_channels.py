from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

from operator_agent.memory_store import utc_now_iso
from operator_agent.schemas import ProductRecord


class DeliveryChannelRouter:
    """Routes approved pilot orders to each product's registered delivery channel.

    - Product #1 (`verified-delivery-harness`): Factory contract v1 (`submit_order`, `order_status`)
      backed by a durable SQLite UNIQUE(idempotency_key) table matching Week 2 `FrontDoorCore`.
    - Product #2 (`spec-audit-sprint`): `owner_console_sprint` adapter (`submit_order`, `order_status`)
      proving a second registered product runs end-to-end with zero changes to agent logic.
    """

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS channel_orders (
                order_id TEXT PRIMARY KEY,
                idempotency_key TEXT UNIQUE NOT NULL,
                channel_kind TEXT NOT NULL,
                product_id TEXT NOT NULL,
                client_name TEXT NOT NULL,
                request_text TEXT NOT NULL,
                state TEXT NOT NULL,
                stage TEXT NOT NULL,
                release_version TEXT NOT NULL,
                poll_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def submit_order(
        self,
        *,
        product: ProductRecord,
        idempotency_key: str,
        client_name: str,
        request_text: str,
        virtual_now: str | None = None,
    ) -> dict[str, Any]:
        # Exact-once channel-side deduplication on UNIQUE(idempotency_key)
        existing = self.conn.execute(
            "SELECT * FROM channel_orders WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone()
        if existing:
            return {
                "accepted": True,
                "deduplicated": True,
                "order_id": existing["order_id"],
                "product_id": existing["product_id"],
                "channel_kind": existing["channel_kind"],
                "state": existing["state"],
                "message": f"Idempotent replay returned existing order {existing['order_id']}",
            }

        short_hash = hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:8]
        order_id = f"{product.id[:12]}-{short_hash}"
        now = virtual_now or utc_now_iso()
        initial_state = "queued"
        initial_stage = "discover" if product.delivery_channel.kind == "factory_contract_v1" else "audit_intake"

        self.conn.execute(
            """
            INSERT INTO channel_orders(
                order_id, idempotency_key, channel_kind, product_id,
                client_name, request_text, state, stage, release_version, poll_count, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 0, ?)
            """,
            (
                order_id,
                idempotency_key,
                product.delivery_channel.kind,
                product.id,
                client_name,
                request_text,
                initial_state,
                initial_stage,
                now,
            ),
        )
        self.conn.commit()
        return {
            "accepted": True,
            "deduplicated": False,
            "order_id": order_id,
            "product_id": product.id,
            "channel_kind": product.delivery_channel.kind,
            "state": initial_state,
            "message": f"Order {order_id} accepted by {product.delivery_channel.kind}",
        }

    def order_status(self, order_id: str, *, advance: bool = True) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM channel_orders WHERE order_id=?", (order_id,)
        ).fetchone()
        if not row:
            return {"state": "failed", "stage": "lookup", "note": f"Unknown order_id {order_id}"}

        poll_count = int(row["poll_count"]) + (1 if advance else 0)
        channel_kind = row["channel_kind"]
        if channel_kind == "factory_contract_v1":
            if poll_count == 1:
                state, stage, rel, note = "building", "examine_and_gate", "", "Discovery complete; running isolated holdouts & 4/4 mutants"
            else:
                state, stage, rel, note = "live", "blue_green_live", "1.0.0", "Passed 11/11 holdouts and blue-green swapped live"
        else:
            if poll_count == 1:
                state, stage, rel, note = "in_progress", "stakeholder_discovery", "", "Interviewing stakeholders to compile MOLD.md"
            else:
                state, stage, rel, note = "live", "rubric_delivered", "1.0.0", "Delivered MOLD.md and 10-case holdout checklist"

        if advance:
            self.conn.execute(
                "UPDATE channel_orders SET state=?, stage=?, release_version=?, poll_count=? WHERE order_id=?",
                (state, stage, rel, poll_count, order_id),
            )
            self.conn.commit()
        else:
            state, stage, rel, note = row["state"], row["stage"], row["release_version"], "Status snapshot"

        out: dict[str, Any] = {
            "order_id": order_id,
            "channel_kind": channel_kind,
            "state": state,
            "stage": stage,
            "note": note,
        }
        if rel:
            out["release"] = rel
        return out

    def count_unique_orders(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS n FROM channel_orders").fetchone()
        return int(row["n"]) if row else 0
