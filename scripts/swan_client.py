import json
import sys
import urllib.error
import urllib.request

ENV_PATH = r"c:\Users\Abuko\OneDrive\Desktop\10Academy\week3-operator\.env"
URL = "https://swan.10academy.org/api/mcp/author"


def load_token():
    with open(ENV_PATH, encoding="utf-8") as f:
        for line in f:
            if line.startswith("SWAN_OAUTH_TOKEN="):
                return line.split("=", 1)[1].strip()
    raise RuntimeError("SWAN_OAUTH_TOKEN not found in .env")


class SwanMCP:
    def __init__(self):
        self.token = load_token()
        self.session_id = None
        self.req_id = 0
        self._init()

    def _rpc(self, method, params=None, notify=False):
        payload = {"jsonrpc": "2.0", "method": method}
        if not notify:
            self.req_id += 1
            payload["id"] = self.req_id
        if params is not None:
            payload["params"] = params
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        req = urllib.request.Request(
            URL,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                sid = resp.headers.get("Mcp-Session-Id")
                if sid:
                    self.session_id = sid
                raw = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"HTTP {e.code}: {err_body}") from e

        if notify or not raw.strip():
            return None
        text = raw.strip()
        if text.startswith("data:") or "\ndata:" in text:
            last_data = None
            for line in text.splitlines():
                if line.startswith("data:"):
                    last_data = line[5:].strip()
            if last_data:
                return json.loads(last_data)
        return json.loads(text)

    def _init(self):
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "week3-local-author", "version": "0.1"},
            },
        )
        self._rpc("notifications/initialized", {}, notify=True)

    def list_tools(self):
        res = self._rpc("tools/list", {})
        return [t["name"] for t in res.get("result", {}).get("tools", [])]

    def call(self, name, arguments=None):
        res = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if "error" in res:
            return {"_rpc_error": res["error"]}
        content = res.get("result", {}).get("content", [])
        is_err = res.get("result", {}).get("isError", False)
        texts = [c.get("text", "") for c in content if c.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            parsed = json.loads(joined)
        except Exception:
            parsed = joined
        if is_err:
            return {"_tool_error": parsed}
        return parsed


if __name__ == "__main__":
    c = SwanMCP()
    if len(sys.argv) < 2:
        print("TOOLS:", json.dumps(c.list_tools(), indent=2))
    else:
        tool = sys.argv[1]
        args = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
        out = c.call(tool, args)
        print(json.dumps(out, indent=2, ensure_ascii=False))
