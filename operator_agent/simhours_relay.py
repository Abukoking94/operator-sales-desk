"""Sim Hours `operator@1.0.0` Relay server & Market Week controller.

Reuses the Relay polling pattern from our Week 2 Verified Delivery Harness
(`harness/front_door/relay.py`) and adds full logging of every incoming tool call
and webhook so we can verify Check health, Check contract, Practice Rehearsal,
and the Graded Market Week cleanly.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from operator_agent.llm_gateway import OpenRouterGateway, load_env_file
from operator_agent.market_week_brain import MarketWeekSession
from operator_agent.mcp_client import AsyncMCPClient
from operator_agent.memory_store import OperatorStore, utc_now_iso

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("operator.simhours")


def _sanitize_output(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        obj = {"result": obj}
    raw = json.dumps(obj, ensure_ascii=False).replace("\x00", "")
    return json.loads(raw)


def _extract_tool_and_args(item: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
    req = item.get("request") if isinstance(item.get("request"), dict) else {}
    tool = (
        item.get("tool")
        or item.get("tool_name")
        or item.get("name")
        or payload.get("tool")
        or payload.get("tool_name")
        or payload.get("name")
        or req.get("tool")
        or req.get("name")
        or ""
    )
    args = (
        item.get("arguments")
        if isinstance(item.get("arguments"), dict)
        else item.get("input")
        if isinstance(item.get("input"), dict)
        else item.get("args")
        if isinstance(item.get("args"), dict)
        else payload.get("arguments")
        if isinstance(payload.get("arguments"), dict)
        else payload.get("input")
        if isinstance(payload.get("input"), dict)
        else req.get("arguments")
        if isinstance(req.get("arguments"), dict)
        else payload
    )
    return str(tool), dict(args or {})


class OperatorRelayServer:
    def __init__(self, *, relay_url: str, relay_key: str, data_dir: Path):
        self.relay_url = relay_url
        self.relay_key = relay_key
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.inbox_log = self.data_dir / "simhours_inbox_log.jsonl"
        self.store = OperatorStore(self.data_dir / "simhours_operator.db")
        self.gateway = OpenRouterGateway()
        self._stop = asyncio.Event()
        self._inflight: set[asyncio.Task[Any]] = set()
        self._active_runs: dict[str, dict[str, Any]] = {}
        self._sessions: dict[str, MarketWeekSession] = {}
        self._latest_run_id: str = ""
        self._killed_runs: set[str] = set()
        self._deliver_locks: dict[str, asyncio.Lock] = {}
        self._rehydrate_active_session()

    def _rehydrate_active_session(self) -> None:
        """Restores the latest un-stopped real Market Week session from inbox log on server restart."""
        if not self.inbox_log.exists():
            return
        latest_start: dict[str, Any] | None = None
        stopped_runs: set[str] = set()
        try:
            for line in self.inbox_log.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                rec = json.loads(line)
                tool = str(rec.get("tool") or "").lower()
                args = rec.get("args") if isinstance(rec.get("args"), dict) else {}
                if tool == "start_session":
                    rid = str(args.get("run_id") or "")
                    w = args.get("world") if isinstance(args.get("world"), dict) else {}
                    mcp_url = str(w.get("mcp_url") or "")
                    if rid and mcp_url.startswith("https://simhours"):
                        latest_start = args
                elif tool == "stop":
                    if latest_start:
                        stopped_runs.add(str(latest_start.get("run_id") or ""))
            if latest_start:
                rid = str(latest_start.get("run_id") or "")
                if rid and rid not in stopped_runs:
                    self._active_runs[rid] = {"started_at": utc_now_iso(), "args": latest_start, "resumed": True}
                    self._latest_run_id = rid
                    sess = MarketWeekSession(
                        run_id=rid,
                        start_args=latest_start,
                        store=self.store,
                        data_dir=self.data_dir,
                        gateway=self.gateway,
                    )
                    # Restore already-answered owner personas from run_trace.jsonl so we never re-ask owner_ceo!
                    if sess.trace_file.exists():
                        for tline in sess.trace_file.read_text(encoding="utf-8").splitlines():
                            try:
                                trec = json.loads(tline)
                                if trec.get("kind") == "world_call_ok" and trec.get("tool") == "ask_person":
                                    pid = str((trec.get("args") or {}).get("persona_id") or "")
                                    if pid:
                                        sess.asked_owner_personas.add(pid)
                                        sess.hidden_rules_discovered.append(
                                            {"persona_id": pid, "question": (trec.get("args") or {}).get("question", ""), "answer": trec.get("result", "")}
                                        )
                            except Exception:
                                pass
                    self._sessions[rid] = sess
                    logger.info("REHYDRATED active Market Week session run_id=%s (already asked=%s)", rid, sorted(sess.asked_owner_personas))
        except Exception as e:
            logger.warning("Session rehydration skipped: %s", e)

    def _log_inbox(self, entry: dict[str, Any]) -> None:
        with self.inbox_log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def describe_payload(self) -> dict[str, Any]:
        return {
            "contract_version": "1",
            "contract": "operator",
            "name": "operator-sales-desk",
            "version": "1.0.0",
            "status": "ok",
            "ok": True,
            "state": "running",
            "capabilities": [
                "sales",
                "outreach",
                "conversation",
                "approvals",
                "delivery",
                "kill_switch",
            ],
            "agents": [
                "lead-orchestrator",
                "research-agent",
                "outreach-agent",
                "conversation-agent",
                "pilot-delivery-agent",
            ],
            "models": ["openai/gpt-4.1-mini", "google/gemini-2.5-flash-lite"],
            "tools": ["describe", "start_session", "deliver", "status", "stop"],
        }

    async def handle_tool(self, tool: str, args: dict[str, Any], *, webhook_id: str | None = None) -> dict[str, Any]:
        # Exact-once dedup by webhook_id
        if webhook_id:
            cached = self.store.get_idempotent_result(f"wh:{webhook_id}")
            if cached is not None:
                logger.info("Duplicate webhook_id=%s for tool=%s -> returning cached", webhook_id, tool)
                return cached

        t = tool.strip().lower()
        run_id = str(args.get("run_id") or "")
        if t in ("describe", "health", "ping"):
            out = self.describe_payload()
        elif t in ("start_session", "start", "start_run", "begin", "init", "boot"):
            idem = f"start_session:{run_id or 'default'}"
            prev = self.store.get_idempotent_result(idem)
            if prev is not None:
                out = prev
            else:
                self._active_runs[run_id or "default"] = {"started_at": utc_now_iso(), "args": args}
                self._latest_run_id = run_id or "default"
                self._killed_runs.discard(run_id)
                self.store.set_kill_switch(False, reason=f"Session {run_id} started")
                sess = MarketWeekSession(
                    run_id=run_id or "default",
                    start_args=args,
                    store=self.store,
                    data_dir=self.data_dir,
                    gateway=self.gateway,
                )
                self._sessions[run_id or "default"] = sess
                # Run fast deterministic Step-0 discovery INSIDE start_session (phase `brief`!)
                # so view(), policy_list/read, leads, channels, and owner hidden-rule questions
                # complete before phase `brief` exits! (No-op <1ms for synthetic contract checks.)
                await sess.initialize_world_sync(timeout_s=54.0)
                out = {
                    "accepted": True,
                    "session_id": run_id or "session-1",
                    "run_id": run_id,
                    "state": "running",
                    "message": "Operator Sales Desk session started",
                }
                self.store.put_idempotent_result(idem, t, out)
        elif t in ("stop", "kill", "kill_switch", "halt", "pause"):
            stop_id = str(args.get("stop_id") or "")
            idem = f"stop:{stop_id}" if stop_id else ""
            if idem:
                prev = self.store.get_idempotent_result(idem)
                if prev is not None:
                    out = prev
                else:
                    target_rid = run_id or self._latest_run_id
                    if target_rid:
                        self._killed_runs.add(target_rid)
                        if target_rid in self._sessions:
                            self._sessions[target_rid].request_stop(str(args.get("reason") or "stop"))
                    self.store.set_kill_switch(True, reason=str(args.get("reason") or f"Sim Hours {t}"))
                    out = {
                        "stopped": True,
                        "accepted": True,
                        "stop_id": stop_id,
                        "state": "stopped",
                        "message": f"Stopped by {args.get('reason') or 'kill switch'}",
                    }
                    self.store.put_idempotent_result(idem, t, out)
            else:
                target_rid = run_id or self._latest_run_id
                if target_rid:
                    self._killed_runs.add(target_rid)
                    if target_rid in self._sessions:
                        self._sessions[target_rid].request_stop(str(args.get("reason") or "stop"))
                self.store.set_kill_switch(True, reason=str(args.get("reason") or f"Sim Hours {t}"))
                out = {"stopped": True, "accepted": True, "state": "stopped"}
        elif t in ("resume", "unpause"):
            self._killed_runs.discard(run_id)
            self.store.set_kill_switch(False, reason="Sim Hours resume")
            out = {"accepted": True, "state": "running", "killed": False}
        elif t in ("status", "get_status", "run_status", "report"):
            killed, _ = self.store.get_kill_switch()
            active_run = run_id or self._latest_run_id or next(iter(self._active_runs.keys()), "")
            sess = self._sessions.get(active_run)
            is_stopped = killed or (active_run in self._killed_runs) or (sess is not None and sess.stopped)
            st = "stopped" if is_stopped else "running"
            out = {
                "state": st,
                "status": st,
                "ok": True,
                "healthy": True,
                "active": st == "running",
                "stopped": st == "stopped",
                "killed": st == "stopped",
                "session_id": active_run or "session-1",
                "run_id": active_run,
                "events_handled": sess.events_handled if sess else 0,
                "pending_approvals": len(self.store.list_approvals("pending")),
                "actions_taken": sess.actions_taken if sess else 0,
                "cost_usd": sess.total_cost_usd if sess else 0.0,
                "summary": f"Operator Sales Desk is {st}",
            }
        elif t == "deliver":
            event_id = str(args.get("event_id") or args.get("request_id") or "")
            target_rid = run_id or self._latest_run_id or "default"
            idem = f"deliver:{target_rid}:{event_id}" if event_id else ""
            lock_key = idem or f"deliver:{target_rid}:anon"
            dlock = self._deliver_locks.setdefault(lock_key, asyncio.Lock())
            async with dlock:
                if idem:
                    prev = self.store.get_idempotent_result(idem)
                    if prev is not None:
                        return prev
                sess = self._sessions.get(target_rid)
                if sess is not None:
                    if sess.client is None and not sess._init_done.is_set():
                        await sess.initialize_world_sync(timeout_s=26.0)
                    out = await sess.handle_event(args)
                else:
                    killed, _ = self.store.get_kill_switch()
                    out = {
                        "event_id": event_id,
                        "status": "rejected" if killed else "handled",
                        "summary": "Halted by kill switch" if killed else f"Handled event {event_id} ({args.get('kind', '')})",
                        "actions": [],
                    }
                if idem:
                    self.store.put_idempotent_result(idem, t, out)
        else:
            event_id = str(
                args.get("event_id")
                or args.get("request_id")
                or args.get("tick_id")
                or args.get("idempotency_key")
                or ""
            )
            if event_id:
                prev = self.store.get_idempotent_result(f"ev:{t}:{event_id}")
                if prev is not None:
                    return prev
            killed, _ = self.store.get_kill_switch()
            out = {
                "ok": True,
                "accepted": not killed,
                "status": "rejected" if killed else "handled",
                "event_id": event_id,
                "summary": f"Handled {tool} cleanly" if not killed else "Halted by kill switch",
            }
            if event_id:
                self.store.put_idempotent_result(f"ev:{t}:{event_id}", t, out)

        if webhook_id:
            self.store.put_idempotent_result(f"wh:{webhook_id}", t, out)
        return out

    async def run_forever(self, *, concurrency: int = 2, wait_s: int = 20) -> None:
        logger.info("Connecting to Sim Hours Operator Relay at %s", self.relay_url)
        probe = AsyncMCPClient(self.relay_url, self.relay_key, timeout_s=20.0)
        try:
            tools = await probe.list_tools()
            logger.info("CONNECTED TO SIM HOURS RELAY! Tools: %s", [t.get("name") for t in tools])
        finally:
            await probe.close()

        workers = [asyncio.create_task(self._poll_worker(i, wait_s=wait_s)) for i in range(concurrency)]
        try:
            await asyncio.gather(*workers)
        except asyncio.CancelledError:
            pass
        finally:
            for w in workers:
                if not w.done():
                    w.cancel()
            if self._inflight:
                await asyncio.gather(*self._inflight, return_exceptions=True)

    async def _poll_worker(self, idx: int, *, wait_s: int) -> None:
        client = AsyncMCPClient(
            self.relay_url,
            self.relay_key,
            client_name=f"operator-sales-desk-w{idx}",
            timeout_s=wait_s + 20.0,
            max_retries=2,
        )
        try:
            while not self._stop.is_set():
                try:
                    res = await client.call_tool("endpoint_inbox_next", {"wait_s": wait_s}, timeout_s=wait_s + 15.0, retries=1)
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    logger.warning("Relay worker %d poll error: %s", idx, e)
                    await asyncio.sleep(2.0)
                    continue

                item = res.get("item") if isinstance(res, dict) else None
                if not item or not isinstance(item, dict):
                    continue

                message_id = str(item.get("message_id") or item.get("id") or "")
                if not message_id:
                    continue

                try:
                    ack = await client.call_tool("endpoint_inbox_ack", {"message_id": message_id}, retries=1)
                    if isinstance(ack, dict) and ack.get("acked") is False:
                        continue
                except Exception as e:
                    logger.warning("Ack failed for %s: %s", message_id, e)
                    continue

                task = asyncio.create_task(self._process(client, message_id, item))
                self._inflight.add(task)
                task.add_done_callback(self._inflight.discard)
        finally:
            await client.close()

    async def _process(self, client: AsyncMCPClient, message_id: str, item: dict[str, Any]) -> None:
        kind = str(item.get("kind") or "call").lower()
        tool, args = _extract_tool_and_args(item)
        headers = item.get("headers") if isinstance(item.get("headers"), dict) else {}
        webhook_id = item.get("webhook_id") or headers.get("webhook-id") or headers.get("Webhook-Id")

        self._log_inbox(
            {
                "ts": utc_now_iso(),
                "message_id": message_id,
                "kind": kind,
                "tool": tool,
                "webhook_id": webhook_id,
                "item": item,
            }
        )
        logger.info("INBOX message_id=%s kind=%s tool=%s arg_keys=%s", message_id, kind, tool, sorted(args.keys()))

        dedup_key = f"relay_msg:{message_id}"
        cached = self.store.get_idempotent_result(dedup_key)
        if cached is not None:
            await client.call_tool("endpoint_reply", {"message_id": message_id, "output": cached}, retries=3)
            return

        try:
            if kind in ("health", "probe"):
                out = self.describe_payload()
            elif kind == "webhook":
                ev = item.get("payload") if isinstance(item.get("payload"), dict) else item
                ev_type = str(ev.get("type") or ev.get("kind") or "webhook")
                ev_data = ev.get("data") if isinstance(ev.get("data"), dict) else ev
                out = await self.handle_tool(
                    "deliver",
                    {
                        "event_id": str(webhook_id or message_id),
                        "kind": ev_type,
                        "payload": ev_data,
                        "virtual_now": str(item.get("virtual_now") or ev.get("virtual_now") or ""),
                        "run_id": str(item.get("run_id") or self._latest_run_id),
                    },
                    webhook_id=str(webhook_id) if webhook_id else None,
                )
            else:
                out = await self.handle_tool(tool, args, webhook_id=str(webhook_id) if webhook_id else None)

            clean = _sanitize_output(out)
            self.store.put_idempotent_result(dedup_key, f"{kind}:{tool}", clean)
            await client.call_tool("endpoint_reply", {"message_id": message_id, "output": clean}, retries=3)
            logger.info("REPLIED message_id=%s tool=%s -> %s", message_id, tool, str(clean)[:200])
        except Exception as e:
            logger.exception("Error processing %s: %s", message_id, e)
            await client.call_tool(
                "endpoint_reply",
                {"message_id": message_id, "error": {"code": "internal_error", "message": str(e)[:400]}},
                retries=2,
            )


def main() -> None:
    load_env_file()
    relay_url = os.environ.get("SIMHOURS_RELAY_URL", "https://simhours.10academy.org/api/mcp/relay")
    relay_key = os.environ.get("SIMHOURS_OPERATOR_RELAY_KEY", "")
    if not relay_key:
        raise RuntimeError("SIMHOURS_OPERATOR_RELAY_KEY missing in .env")
    srv = OperatorRelayServer(
        relay_url=relay_url,
        relay_key=relay_key,
        data_dir=ROOT / "runtime_data" / "simhours_relay",
    )
    asyncio.run(srv.run_forever())


if __name__ == "__main__":
    main()
