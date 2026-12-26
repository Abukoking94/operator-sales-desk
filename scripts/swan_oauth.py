import base64
import hashlib
import http.server
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request

CLIENT_ID = "85549c28-df7f-498b-9d5d-f47a66bd102a"
REDIRECT_URI = "http://127.0.0.1:8765/callback"
AUTH_URL = "https://swan.10academy.org/oauth/authorize"
TOKEN_URL = "https://swan.10academy.org/oauth/token"
RESOURCE = "https://swan.10academy.org/api/mcp/author"
ENV_PATH = r"c:\Users\Abuko\OneDrive\Desktop\10Academy\week3-operator\.env"

code_verifier = secrets.token_urlsafe(48)
code_challenge = base64.urlsafe_b64encode(
    hashlib.sha256(code_verifier.encode("ascii")).digest()
).rstrip(b"=").decode("ascii")
state = secrets.token_urlsafe(24)

params = {
    "response_type": "code",
    "client_id": CLIENT_ID,
    "redirect_uri": REDIRECT_URI,
    "scope": "content.read content.author ask.use offline_access",
    "state": state,
    "code_challenge": code_challenge,
    "code_challenge_method": "S256",
    "resource": RESOURCE,
}
auth_link = AUTH_URL + "?" + urllib.parse.urlencode(params)
print("AUTH_URL:", auth_link, flush=True)

result = {}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path != "/callback":
            self.send_response(404)
            self.end_headers()
            return
        qs = urllib.parse.parse_qs(parsed.query)
        if "error" in qs:
            result["error"] = qs.get("error_description", qs["error"])[0]
            self.send_response(400)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f"<h2>Sign-in failed: {result['error']}</h2>".encode())
            return
        if qs.get("state", [None])[0] != state:
            result["error"] = "state_mismatch"
            self.send_response(400)
            self.end_headers()
            return
        result["code"] = qs["code"][0]
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(
            b"<h2>Sim Hours Week 3 connected! You can close this tab and return to Antigravity.</h2>"
        )

    def log_message(self, format, *args):
        pass


server = http.server.HTTPServer(("127.0.0.1", 8765), Handler)
server.timeout = 600
while "code" not in result and "error" not in result:
    server.handle_request()
server.server_close()

if "error" in result:
    print("OAUTH_ERROR:", result["error"], flush=True)
    raise SystemExit(1)

data = urllib.parse.urlencode(
    {
        "grant_type": "authorization_code",
        "code": result["code"],
        "redirect_uri": REDIRECT_URI,
        "client_id": CLIENT_ID,
        "code_verifier": code_verifier,
        "resource": RESOURCE,
    }
).encode()

req = urllib.request.Request(
    TOKEN_URL,
    data=data,
    headers={"Content-Type": "application/x-www-form-urlencoded"},
    method="POST",
)
try:
    with urllib.request.urlopen(req, timeout=20) as resp:
        tok = json.loads(resp.read().decode())
except urllib.error.HTTPError as e:
    print("TOKEN_ERROR:", e.code, e.read().decode(), flush=True)
    raise SystemExit(1)

lines = []
if os.path.exists(ENV_PATH):
    with open(ENV_PATH, encoding="utf-8") as f:
        lines = [
            l
            for l in f.read().splitlines()
            if not l.startswith("SWAN_OAUTH_TOKEN=")
            and not l.startswith("SWAN_REFRESH_TOKEN=")
        ]

lines.append(f"SWAN_OAUTH_TOKEN={tok.get('access_token', '')}")
if tok.get("refresh_token"):
    lines.append(f"SWAN_REFRESH_TOKEN={tok['refresh_token']}")
with open(ENV_PATH, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")

print("TOKEN_SAVED: OK scope=", tok.get("scope"), flush=True)
