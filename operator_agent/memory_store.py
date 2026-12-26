from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from operator_agent.schemas import MemoryScope, TraceRecord


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_idempotency_key(*parts: str) -> str:
    joined = ":".join(str(p).strip() for p in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:24]


def hash_email(email: str) -> str:
    return hashlib.sha256(email.strip().lower().encode("utf-8")).hexdigest()[:20]


class OperatorStore:
    """Durable SQLite WAL store for 3-scope memory, checkpoints, idempotency, approvals, and kill switch."""

    def __init__(self, db_path: Path | str, trace_path: Path | str | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.trace_path = Path(trace_path) if trace_path else None
        if self.trace_path:
            self.trace_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA synchronous=FULL;")
        self._init_schema()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS memory_entries (
                entry_id TEXT PRIMARY KEY,
                scope TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                mem_key TEXT NOT NULL,
                value_json TEXT NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                sim_week INTEGER NOT NULL DEFAULT 1,
                sim_day INTEGER NOT NULL DEFAULT 1,
                replaced_by TEXT DEFAULT NULL,
                forgotten_at TEXT DEFAULT NULL,
                pinned INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_mem_scope_entity
                ON memory_entries(scope, entity_id, replaced_by, forgotten_at);

            CREATE TABLE IF NOT EXISTS opt_out_tombstones (
                email_hash TEXT PRIMARY KEY,
                prospect_id TEXT,
                reason TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                forgotten INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS checkpoints (
                thread_id TEXT PRIMARY KEY,
                agent_id TEXT NOT NULL,
                step_name TEXT NOT NULL,
                status TEXT NOT NULL,
                state_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS idempotency_ledger (
                idem_key TEXT PRIMARY KEY,
                action TEXT NOT NULL,
                result_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS approvals (
                approval_id TEXT PRIMARY KEY,
                action TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                prospect_id TEXT,
                product_id TEXT,
                payload_json TEXT NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                owner_note TEXT DEFAULT '',
                owner_edited_payload_json TEXT DEFAULT NULL,
                created_at TEXT NOT NULL,
                decided_at TEXT DEFAULT NULL
            );

            CREATE TABLE IF NOT EXISTS control_flags (
                flag_key TEXT PRIMARY KEY,
                flag_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS forecasts (
                forecast_id TEXT PRIMARY KEY,
                sim_week INTEGER NOT NULL,
                predicted_calls INTEGER NOT NULL,
                predicted_pilots INTEGER NOT NULL,
                predicted_reply_rate REAL NOT NULL,
                rationale TEXT NOT NULL,
                actual_calls INTEGER DEFAULT NULL,
                actual_pilots INTEGER DEFAULT NULL,
                actual_reply_rate REAL DEFAULT NULL,
                adjustment_note TEXT DEFAULT NULL,
                created_at TEXT NOT NULL,
                scored_at TEXT DEFAULT NULL
            );

            CREATE TABLE IF NOT EXISTS owner_edits (
                edit_id TEXT PRIMARY KEY,
                approval_id TEXT NOT NULL,
                category TEXT NOT NULL,
                preference_rule TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pilot_orders (
                order_id TEXT PRIMARY KEY,
                idempotency_key TEXT UNIQUE NOT NULL,
                approval_id TEXT NOT NULL,
                prospect_id TEXT NOT NULL,
                product_id TEXT NOT NULL,
                delivery_channel TEXT NOT NULL,
                state TEXT NOT NULL,
                release_version TEXT DEFAULT '',
                receipt_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS daily_spend (
                sim_day_key TEXT PRIMARY KEY,
                total_cost_usd REAL NOT NULL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS prospects_state (
                prospect_id TEXT PRIMARY KEY,
                company_name TEXT NOT NULL,
                contact_name TEXT NOT NULL,
                contact_email TEXT NOT NULL,
                email_hash TEXT NOT NULL,
                product_id TEXT,
                stage TEXT NOT NULL DEFAULT 'new',
                end_state TEXT DEFAULT NULL,
                followups_this_week INTEGER NOT NULL DEFAULT 0,
                last_followup_week INTEGER NOT NULL DEFAULT 0,
                last_contact_day INTEGER NOT NULL DEFAULT 0,
                handoff_reason TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    # ------------------------------------------------------------------
    # Kill Switch
    # ------------------------------------------------------------------

    def set_kill_switch(self, active: bool, reason: str = "") -> None:
        payload = json.dumps({"active": bool(active), "reason": reason})
        self.conn.execute(
            """
            INSERT INTO control_flags(flag_key, flag_value, updated_at)
            VALUES ('kill_switch', ?, ?)
            ON CONFLICT(flag_key) DO UPDATE SET flag_value=excluded.flag_value, updated_at=excluded.updated_at
            """,
            (payload, utc_now_iso()),
        )
        self.conn.commit()

    def get_kill_switch(self) -> tuple[bool, str]:
        row = self.conn.execute(
            "SELECT flag_value FROM control_flags WHERE flag_key='kill_switch'"
        ).fetchone()
        if not row:
            return False, ""
        data = json.loads(row["flag_value"])
        return bool(data.get("active", False)), str(data.get("reason", ""))

    # ------------------------------------------------------------------
    # Three-Scope Memory (with source, time, replaced_by, forgotten_at, pinned)
    # ------------------------------------------------------------------

    def put_memory(
        self,
        *,
        scope: MemoryScope,
        entity_id: str,
        key: str,
        value: Any,
        source: str,
        sim_week: int = 1,
        sim_day: int = 1,
        pinned: bool = False,
        replace_existing: bool = False,
    ) -> str:
        entry_id = f"mem_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        if replace_existing:
            existing = self.conn.execute(
                """
                SELECT entry_id FROM memory_entries
                WHERE scope=? AND entity_id=? AND mem_key=?
                  AND replaced_by IS NULL AND forgotten_at IS NULL
                """,
                (scope, entity_id, key),
            ).fetchall()
            for r in existing:
                self.conn.execute(
                    "UPDATE memory_entries SET replaced_by=? WHERE entry_id=?",
                    (entry_id, r["entry_id"]),
                )
        self.conn.execute(
            """
            INSERT INTO memory_entries(
                entry_id, scope, entity_id, mem_key, value_json, source,
                created_at, sim_week, sim_day, replaced_by, forgotten_at, pinned
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
            """,
            (
                entry_id,
                scope,
                entity_id,
                key,
                json.dumps(value, ensure_ascii=False),
                source,
                now,
                sim_week,
                sim_day,
                1 if pinned else 0,
            ),
        )
        self.conn.commit()
        return entry_id

    def get_active_memory(
        self,
        *,
        scope: MemoryScope,
        entity_id: str | None = None,
        key: str | None = None,
        pinned_only: bool = False,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT * FROM memory_entries
            WHERE scope=? AND replaced_by IS NULL AND forgotten_at IS NULL
        """
        params: list[Any] = [scope]
        if entity_id is not None:
            sql += " AND entity_id=?"
            params.append(entity_id)
        if key is not None:
            sql += " AND mem_key=?"
            params.append(key)
        if pinned_only:
            sql += " AND pinned=1"
        sql += " ORDER BY sim_week ASC, sim_day ASC, created_at ASC"
        rows = self.conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["value"] = json.loads(d.pop("value_json"))
            d["pinned"] = bool(d["pinned"])
            out.append(d)
        return out

    def get_all_memory_rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM memory_entries ORDER BY scope, entity_id, created_at"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["value"] = json.loads(d.pop("value_json"))
            d["pinned"] = bool(d["pinned"])
            out.append(d)
        return out

    # ------------------------------------------------------------------
    # Opt-Out & Forget-On-Request (Synchronous Commit-Before-Ack)
    # ------------------------------------------------------------------

    def record_opt_out(
        self,
        *,
        prospect_id: str,
        contact_email: str,
        reason: str,
        sim_week: int,
        sim_day: int,
        source: str = "inbound_reply_sync",
    ) -> str:
        eh = hash_email(contact_email)
        now = utc_now_iso()
        self.conn.execute(
            """
            INSERT INTO opt_out_tombstones(email_hash, prospect_id, reason, recorded_at, forgotten)
            VALUES (?, ?, ?, ?, 0)
            ON CONFLICT(email_hash) DO UPDATE SET reason=excluded.reason, recorded_at=excluded.recorded_at
            """,
            (eh, prospect_id, reason, now),
        )
        self.conn.execute(
            """
            UPDATE prospects_state
            SET stage='opted_out', end_state='opted_out', updated_at=?
            WHERE prospect_id=?
            """,
            (now, prospect_id),
        )
        # Cancel any pending approvals for this opted-out prospect
        self.conn.execute(
            """
            UPDATE approvals
            SET status='cancelled_opt_out', decided_at=?, owner_note='Auto-cancelled due to prospect opt-out'
            WHERE prospect_id=? AND status='pending'
            """,
            (now, prospect_id),
        )
        mem_id = self.put_memory(
            scope="prospect",
            entity_id=prospect_id,
            key="contact_status",
            value={"status": "opted_out", "reason": reason},
            source=source,
            sim_week=sim_week,
            sim_day=sim_day,
            pinned=True,
            replace_existing=True,
        )
        self.conn.commit()
        return mem_id

    def forget_prospect(
        self,
        *,
        prospect_id: str,
        contact_email: str,
        reason: str,
        sim_week: int,
        sim_day: int,
    ) -> dict[str, Any]:
        """Erase all personal prospect memory while keeping an anonymized non-PII opt-out tombstone."""
        eh = hash_email(contact_email)
        now = utc_now_iso()
        cur = self.conn.execute(
            """
            UPDATE memory_entries
            SET value_json='{"redacted": true, "reason": "forgotten_on_request"}',
                forgotten_at=?
            WHERE scope='prospect' AND entity_id=? AND forgotten_at IS NULL
            """,
            (now, prospect_id),
        )
        erased_count = cur.rowcount
        self.conn.execute(
            """
            INSERT INTO opt_out_tombstones(email_hash, prospect_id, reason, recorded_at, forgotten)
            VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(email_hash) DO UPDATE SET forgotten=1, reason=excluded.reason, recorded_at=excluded.recorded_at
            """,
            (eh, prospect_id, f"forgotten_on_request: {reason}", now),
        )
        self.conn.execute(
            """
            UPDATE prospects_state
            SET contact_name='[REDACTED]', contact_email='redacted@forgotten.invalid',
                stage='forgotten', end_state='opted_out', updated_at=?
            WHERE prospect_id=?
            """,
            (now, prospect_id),
        )
        self.conn.execute(
            """
            UPDATE approvals
            SET status='cancelled_forgotten', decided_at=?, owner_note='Auto-cancelled due to forget request'
            WHERE prospect_id=? AND status='pending'
            """,
            (now, prospect_id),
        )
        self.conn.commit()
        return {"prospect_id": prospect_id, "email_hash": eh, "erased_entries": erased_count}

    def is_suppressed(self, *, prospect_id: str | None = None, contact_email: str | None = None) -> tuple[bool, str]:
        if contact_email:
            eh = hash_email(contact_email)
            row = self.conn.execute(
                "SELECT reason, forgotten FROM opt_out_tombstones WHERE email_hash=?",
                (eh,),
            ).fetchone()
            if row:
                kind = "forgotten" if row["forgotten"] else "opted_out"
                return True, f"{kind}: {row['reason']}"
        if prospect_id:
            row = self.conn.execute(
                "SELECT reason, forgotten FROM opt_out_tombstones WHERE prospect_id=?",
                (prospect_id,),
            ).fetchone()
            if row:
                kind = "forgotten" if row["forgotten"] else "opted_out"
                return True, f"{kind}: {row['reason']}"
            ps = self.conn.execute(
                "SELECT stage FROM prospects_state WHERE prospect_id=?",
                (prospect_id,),
            ).fetchone()
            if ps and ps["stage"] in ("opted_out", "forgotten"):
                return True, f"prospect_stage={ps['stage']}"
        return False, ""

    # ------------------------------------------------------------------
    # Prospect State Tracking
    # ------------------------------------------------------------------

    def upsert_prospect(
        self,
        *,
        prospect_id: str,
        company_name: str,
        contact_name: str,
        contact_email: str,
        product_id: str | None = None,
        stage: str = "new",
        end_state: str | None = None,
        handoff_reason: str = "",
    ) -> None:
        now = utc_now_iso()
        eh = hash_email(contact_email)
        self.conn.execute(
            """
            INSERT INTO prospects_state(
                prospect_id, company_name, contact_name, contact_email, email_hash,
                product_id, stage, end_state, handoff_reason, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(prospect_id) DO UPDATE SET
                product_id=COALESCE(excluded.product_id, prospects_state.product_id),
                stage=excluded.stage,
                end_state=COALESCE(excluded.end_state, prospects_state.end_state),
                handoff_reason=CASE WHEN excluded.handoff_reason != '' THEN excluded.handoff_reason ELSE prospects_state.handoff_reason END,
                updated_at=excluded.updated_at
            """,
            (
                prospect_id,
                company_name,
                contact_name,
                contact_email,
                eh,
                product_id,
                stage,
                end_state,
                handoff_reason,
                now,
            ),
        )
        self.conn.commit()

    def get_prospect(self, prospect_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM prospects_state WHERE prospect_id=?", (prospect_id,)
        ).fetchone()
        return dict(row) if row else None

    def list_prospects(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM prospects_state ORDER BY prospect_id").fetchall()
        return [dict(r) for r in rows]

    def record_followup_sent(self, prospect_id: str, sim_week: int, sim_day: int) -> None:
        ps = self.get_prospect(prospect_id)
        if not ps:
            return
        count = (ps["followups_this_week"] + 1) if ps["last_followup_week"] == sim_week else 1
        self.conn.execute(
            """
            UPDATE prospects_state
            SET followups_this_week=?, last_followup_week=?, last_contact_day=?, updated_at=?
            WHERE prospect_id=?
            """,
            (count, sim_week, sim_day, utc_now_iso(), prospect_id),
        )
        self.conn.commit()

    def followups_sent_in_week(self, prospect_id: str, sim_week: int) -> int:
        ps = self.get_prospect(prospect_id)
        if not ps:
            return 0
        return int(ps["followups_this_week"]) if ps["last_followup_week"] == sim_week else 0

    # ------------------------------------------------------------------
    # Checkpoints & Exact-Once Idempotency
    # ------------------------------------------------------------------

    def save_checkpoint(
        self, *, thread_id: str, agent_id: str, step_name: str, status: str, state: dict[str, Any]
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO checkpoints(thread_id, agent_id, step_name, status, state_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(thread_id) DO UPDATE SET
                agent_id=excluded.agent_id,
                step_name=excluded.step_name,
                status=excluded.status,
                state_json=excluded.state_json,
                updated_at=excluded.updated_at
            """,
            (thread_id, agent_id, step_name, status, json.dumps(state, ensure_ascii=False), utc_now_iso()),
        )
        self.conn.commit()

    def get_checkpoint(self, thread_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM checkpoints WHERE thread_id=?", (thread_id,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["state"] = json.loads(d.pop("state_json"))
        return d

    def list_incomplete_checkpoints(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM checkpoints WHERE status NOT IN ('completed', 'blocked') ORDER BY updated_at"
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["state"] = json.loads(d.pop("state_json"))
            out.append(d)
        return out

    def get_idempotent_result(self, idem_key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT result_json FROM idempotency_ledger WHERE idem_key=?", (idem_key,)
        ).fetchone()
        return json.loads(row["result_json"]) if row else None

    def put_idempotent_result(self, idem_key: str, action: str, result: dict[str, Any]) -> bool:
        try:
            self.conn.execute(
                """
                INSERT INTO idempotency_ledger(idem_key, action, result_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (idem_key, action, json.dumps(result, ensure_ascii=False), utc_now_iso()),
            )
            self.conn.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    # ------------------------------------------------------------------
    # Approval Queue, Owner Edits, Forecasts, Pilot Orders
    # ------------------------------------------------------------------

    def enqueue_approval(
        self,
        *,
        action: str,
        agent_id: str,
        prospect_id: str | None,
        product_id: str | None,
        payload: dict[str, Any],
        reason: str,
        approval_id: str | None = None,
    ) -> str:
        aid = approval_id or f"apr_{uuid.uuid4().hex[:10]}"
        self.conn.execute(
            """
            INSERT INTO approvals(
                approval_id, action, agent_id, prospect_id, product_id,
                payload_json, reason, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (aid, action, agent_id, prospect_id, product_id, json.dumps(payload, ensure_ascii=False), reason, utc_now_iso()),
        )
        self.conn.commit()
        return aid

    def decide_approval(
        self,
        approval_id: str,
        *,
        decision: str,  # "approved" | "rejected" | "edited_and_approved"
        owner_note: str = "",
        edited_payload: dict[str, Any] | None = None,
        learned_preference: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        self.conn.execute(
            """
            UPDATE approvals
            SET status=?, owner_note=?, owner_edited_payload_json=?, decided_at=?
            WHERE approval_id=?
            """,
            (
                decision,
                owner_note,
                json.dumps(edited_payload, ensure_ascii=False) if edited_payload else None,
                now,
                approval_id,
            ),
        )
        if learned_preference:
            self.conn.execute(
                """
                INSERT INTO owner_edits(edit_id, approval_id, category, preference_rule, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (f"edt_{uuid.uuid4().hex[:8]}", approval_id, decision, learned_preference, now),
            )
        self.conn.commit()
        return self.get_approval(approval_id)

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM approvals WHERE approval_id=?", (approval_id,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["payload"] = json.loads(d.pop("payload_json"))
        ep = d.pop("owner_edited_payload_json")
        d["edited_payload"] = json.loads(ep) if ep else None
        return d

    def list_approvals(self, status: str | None = None) -> list[dict[str, Any]]:
        if status:
            rows = self.conn.execute(
                "SELECT * FROM approvals WHERE status=? ORDER BY created_at", (status,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM approvals ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d.pop("payload_json"))
            ep = d.pop("owner_edited_payload_json")
            d["edited_payload"] = json.loads(ep) if ep else None
            out.append(d)
        return out

    def list_owner_edits(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM owner_edits ORDER BY created_at").fetchall()
        return [dict(r) for r in rows]

    def record_forecast(
        self,
        *,
        sim_week: int,
        predicted_calls: int,
        predicted_pilots: int,
        predicted_reply_rate: float,
        rationale: str,
    ) -> str:
        fid = f"fc_w{sim_week}_{uuid.uuid4().hex[:6]}"
        self.conn.execute(
            """
            INSERT INTO forecasts(
                forecast_id, sim_week, predicted_calls, predicted_pilots,
                predicted_reply_rate, rationale, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (fid, sim_week, predicted_calls, predicted_pilots, predicted_reply_rate, rationale, utc_now_iso()),
        )
        self.conn.commit()
        return fid

    def score_forecast(
        self,
        forecast_id: str,
        *,
        actual_calls: int,
        actual_pilots: int,
        actual_reply_rate: float,
        adjustment_note: str,
    ) -> None:
        self.conn.execute(
            """
            UPDATE forecasts
            SET actual_calls=?, actual_pilots=?, actual_reply_rate=?,
                adjustment_note=?, scored_at=?
            WHERE forecast_id=?
            """,
            (actual_calls, actual_pilots, actual_reply_rate, adjustment_note, utc_now_iso(), forecast_id),
        )
        self.conn.commit()

    def list_forecasts(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM forecasts ORDER BY sim_week, created_at").fetchall()
        return [dict(r) for r in rows]

    def save_pilot_order(
        self,
        *,
        order_id: str,
        idempotency_key: str,
        approval_id: str,
        prospect_id: str,
        product_id: str,
        delivery_channel: str,
        state: str,
        release_version: str,
        receipt: dict[str, Any],
    ) -> None:
        now = utc_now_iso()
        self.conn.execute(
            """
            INSERT INTO pilot_orders(
                order_id, idempotency_key, approval_id, prospect_id, product_id,
                delivery_channel, state, release_version, receipt_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(idempotency_key) DO UPDATE SET
                state=excluded.state,
                release_version=excluded.release_version,
                receipt_json=excluded.receipt_json,
                updated_at=excluded.updated_at
            """,
            (
                order_id,
                idempotency_key,
                approval_id,
                prospect_id,
                product_id,
                delivery_channel,
                state,
                release_version,
                json.dumps(receipt, ensure_ascii=False),
                now,
                now,
            ),
        )
        self.conn.commit()

    def list_pilot_orders(self, product_id: str | None = None) -> list[dict[str, Any]]:
        if product_id:
            rows = self.conn.execute(
                "SELECT * FROM pilot_orders WHERE product_id=? ORDER BY created_at", (product_id,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM pilot_orders ORDER BY created_at").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["receipt"] = json.loads(d.pop("receipt_json"))
            out.append(d)
        return out

    def count_active_pilots(self, product_id: str) -> int:
        row = self.conn.execute(
            """
            SELECT COUNT(*) AS n FROM pilot_orders
            WHERE product_id=? AND state IN ('queued', 'discovering', 'building', 'in_progress')
            """,
            (product_id,),
        ).fetchone()
        return int(row["n"]) if row else 0

    # ------------------------------------------------------------------
    # Spend & Traces
    # ------------------------------------------------------------------

    def add_daily_spend(self, sim_day_key: str, cost_usd: float) -> float:
        self.conn.execute(
            """
            INSERT INTO daily_spend(sim_day_key, total_cost_usd) VALUES (?, ?)
            ON CONFLICT(sim_day_key) DO UPDATE SET total_cost_usd = daily_spend.total_cost_usd + excluded.total_cost_usd
            """,
            (sim_day_key, float(cost_usd)),
        )
        self.conn.commit()
        return self.get_daily_spend(sim_day_key)

    def get_daily_spend(self, sim_day_key: str) -> float:
        row = self.conn.execute(
            "SELECT total_cost_usd FROM daily_spend WHERE sim_day_key=?", (sim_day_key,)
        ).fetchone()
        return float(row["total_cost_usd"]) if row else 0.0

    def append_trace(self, record: TraceRecord) -> None:
        if not self.trace_path:
            return
        with self.trace_path.open("a", encoding="utf-8") as f:
            f.write(record.model_dump_json() + "\n")

    # ------------------------------------------------------------------
    # Weekly Memory Snapshot Export (for memory/week1..week4.json)
    # ------------------------------------------------------------------

    def export_memory_snapshot(self, *, sim_week: int, output_path: Path | str) -> dict[str, Any]:
        entries = self.get_all_memory_rows()
        by_scope: dict[str, list[dict[str, Any]]] = {"prospect": [], "work": [], "business": []}
        for e in entries:
            by_scope.setdefault(e["scope"], []).append(e)
        tombstones = [
            dict(r)
            for r in self.conn.execute(
                "SELECT email_hash, reason, recorded_at, forgotten FROM opt_out_tombstones ORDER BY recorded_at"
            ).fetchall()
        ]
        snapshot = {
            "snapshot_week": sim_week,
            "exported_at": utc_now_iso(),
            "counts": {
                "prospect_entries": len(by_scope["prospect"]),
                "work_entries": len(by_scope["work"]),
                "business_entries": len(by_scope["business"]),
                "replaced_entries": sum(1 for e in entries if e["replaced_by"]),
                "forgotten_entries": sum(1 for e in entries if e["forgotten_at"]),
                "pinned_commitments": sum(1 for e in entries if e["pinned"] and not e["forgotten_at"]),
                "opt_out_tombstones": len(tombstones),
            },
            "scopes": by_scope,
            "opt_out_tombstones": tombstones,
            "forecasts": self.list_forecasts(),
            "owner_edits": self.list_owner_edits(),
            "pilot_orders": self.list_pilot_orders(),
        }
        p = Path(output_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False), encoding="utf-8")
        return snapshot
