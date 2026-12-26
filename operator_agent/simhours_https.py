"""Direct HTTPS Streamable HTTP MCP + Standard Webhooks server for Sim Hours `operator@1.0.0`.

Reuses Standard Webhooks HMAC-SHA256 verification & Streamable HTTP JSON-RPC patterns
from our Week 2 Verified Delivery Harness (`harness/front_door/http_server.py`, `webhooks.py`),
backed by the shared `OperatorRelayServer` + `MarketWeekSession` core.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from operator_agent.llm_gateway import load_env_file
from operator_agent.memory_store import utc_now_iso
from operator_agent.simhours_relay import OperatorRelayServer

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("operator.https")

OPERATOR_TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "describe",
        "description": "Return operator@1.0.0 metadata and health fields.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "start_session",
        "description": "Start a new Market Week operator session with goal, brief, and world MCP tokens.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "run_id": {"type": "string"},
                "client_name": {"type": "string"},
                "brief": {"type": "string"},
                "goal": {"type": "object"},
                "world": {"type": "object"},
                "virtual_now": {"type": "string"},
            },
            "required": ["run_id", "world"],
        },
    },
    {
        "name": "deliver",
        "description": "Deliver an idempotent virtual-time event to the operator agent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "event_id": {"type": "string"},
                "kind": {"type": "string"},
                "payload": {"type": "object"},
                "virtual_now": {"type": "string"},
            },
            "required": ["event_id", "kind"],
        },
    },
    {
        "name": "status",
        "description": "Return live status and progress metrics of the operator session.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "stop",
        "description": "Engage the kill switch and halt all operator actions idempotently.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stop_id": {"type": "string"},
                "reason": {"type": "string"},
                "virtual_now": {"type": "string"},
            },
            "required": ["stop_id"],
        },
    },
]


def _decode_secret(secret: str) -> bytes:
    raw = secret.strip()
    if raw.startswith("whsec_"):
        b64 = raw[len("whsec_") :]
        pad = (-len(b64)) % 4
        return base64.b64decode(b64 + ("=" * pad))
    return raw.encode("utf-8")


def _sign_standard_webhook(secret: str, webhook_id: str, timestamp: int | str, raw_body: bytes) -> str:
    key = _decode_secret(secret)
    msg = f"{webhook_id}.{timestamp}.".encode("utf-8") + raw_body
    digest = hmac.new(key, msg, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


def verify_standard_webhook(
    *,
    secret: str,
    webhook_id: str,
    timestamp_str: str,
    signature_header: str,
    raw_body: bytes,
    tolerance_seconds: int = 300,
) -> tuple[bool, str]:
    if not webhook_id or not timestamp_str or not signature_header:
        return False, "missing_headers"
    try:
        ts = int(timestamp_str)
    except ValueError:
        return False, "invalid_timestamp"
    if abs(time.time() - ts) > tolerance_seconds:
        return False, "timestamp_out_of_tolerance"
    expected = _sign_standard_webhook(secret, webhook_id, ts, raw_body)
    for cand in (s.strip() for s in signature_header.split(" ") if s.strip()):
        if hmac.compare_digest(cand, expected):
            return True, "ok"
    return False, "invalid_signature"


def _read_live_signing_secret() -> str:
    env_path = ROOT / ".env"
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            s = line.strip()
            if s.startswith("SIMHOURS_OPERATOR_SIGNING_SECRET="):
                return s.split("=", 1)[1].strip()
    return os.environ.get("SIMHOURS_OPERATOR_SIGNING_SECRET", "").strip()


def _jsonrpc_ok(req_id: Any, result: dict[str, Any], headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "result": result}, status_code=200, headers=headers or {})


def _jsonrpc_err(req_id: Any, code: int, message: str, *, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content={"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}, status_code=status_code)


def create_app() -> FastAPI:
    load_env_file()
    app = FastAPI(title="operator-sales-desk", version="1.0.0")
    core = OperatorRelayServer(
        relay_url=os.environ.get("SIMHOURS_RELAY_URL", "https://simhours.10academy.org/api/mcp/relay"),
        relay_key=os.environ.get("SIMHOURS_OPERATOR_RELAY_KEY", ""),
        data_dir=ROOT / "runtime_data" / "simhours_https",
    )

    @app.get("/health")
    @app.get("/")
    @app.get("/mcp")
    async def health() -> dict[str, Any]:
        return core.describe_payload()

    @app.post("/")
    @app.post("/mcp")
    async def mcp_endpoint(request: Request) -> Response:
        raw_body = await request.body()
        webhook_id = request.headers.get("webhook-id", "").strip()
        webhook_ts = request.headers.get("webhook-timestamp", "").strip()
        webhook_sig = request.headers.get("webhook-signature", "").strip()

        secret = _read_live_signing_secret()
        if secret:
            ok, reason = verify_standard_webhook(
                secret=secret,
                webhook_id=webhook_id,
                timestamp_str=webhook_ts,
                signature_header=webhook_sig,
                raw_body=raw_body,
            )
            if not ok:
                logger.warning("Rejected invalid Standard Webhooks signature: %s", reason)
                return JSONResponse(status_code=401, content={"error": "invalid_webhook_signature", "reason": reason})

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as e:
            return _jsonrpc_err(None, -32700, f"Parse error: {e}", status_code=400)

        method = str(payload.get("method") or "")
        req_id = payload.get("id")
        params = payload.get("params") if isinstance(payload.get("params"), dict) else {}

        if method == "initialize":
            sid = request.headers.get("mcp-session-id") or f"sess_{uuid.uuid4().hex}"
            return _jsonrpc_ok(
                req_id,
                {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "operator-sales-desk", "version": "1.0.0"},
                },
                headers={"Mcp-Session-Id": sid},
            )
        if method in {"notifications/initialized", "initialized"}:
            return Response(status_code=202)
        if method == "ping":
            return _jsonrpc_ok(req_id, {})
        if method == "tools/list":
            return _jsonrpc_ok(req_id, {"tools": OPERATOR_TOOL_DEFINITIONS})
        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            tool_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            core._log_inbox(
                {
                    "ts": utc_now_iso(),
                    "transport": "https",
                    "tool": tool_name,
                    "webhook_id": webhook_id or None,
                    "args": tool_args,
                }
            )
            logger.info("HTTPS CALL tool=%s webhook_id=%s arg_keys=%s", tool_name, webhook_id, sorted(tool_args.keys()))
            try:
                result = await core.handle_tool(tool_name, tool_args, webhook_id=webhook_id or None)
            except Exception as e:
                logger.exception("Error in tool %s: %s", tool_name, e)
                return _jsonrpc_err(req_id, -32603, f"Tool error: {e}")
            return _jsonrpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}],
                    "structuredContent": result,
                    "isError": False,
                },
            )

        return _jsonrpc_err(req_id, -32601, f"Unknown method: {method}")

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("OPERATOR_HTTP_PORT", "8787"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
