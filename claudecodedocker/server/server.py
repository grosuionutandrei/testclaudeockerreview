"""Small HTTP API in front of Claude Code (runs inside the claude-bg container).

Endpoints
  GET  /health   -> {"status": "ok", "claude_version": "..."}
  POST /ask      -> body (JSON):
                      prompt            (required) what to ask Claude
                      input             (optional) extra text, like piping a file/diff in
                      allowed_tools     (optional) default "Read,Grep,Glob" (read-only)
                      permission_mode   (optional) "default", "acceptEdits" or "plan"
                    reply: Claude's JSON result; the answer text is in "result".

Safety
  * Docker publishes the port on 127.0.0.1 only, so only this PC can call it.
  * Only Host: localhost / 127.0.0.1 is accepted (blocks DNS-rebinding tricks).
  * Content-Type must be application/json, so web pages in your browser
    cannot post to it.
  * If the environment variable CLAUDE_API_TOKEN is set, every request
    must send "Authorization: Bearer <token>".
Only the Python standard library is used.
"""

import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("PORT", "8080"))
TOKEN = os.environ.get("CLAUDE_API_TOKEN") or None
TIMEOUT_SECONDS = int(os.environ.get("CLAUDE_TIMEOUT", "600"))
MAX_BODY_BYTES = 2 * 1024 * 1024
DEFAULT_TOOLS = "Read,Grep,Glob"
PERMISSION_MODES = {"default", "acceptEdits", "plan"}
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def claude_version() -> str:
    out = subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=30)
    return out.stdout.strip()


class Handler(BaseHTTPRequestHandler):
    server_version = "claude-api/1.0"

    # ---- helpers -------------------------------------------------------
    def _send(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _checks_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
        if host not in ALLOWED_HOSTS:
            self._send(403, {"error": "Host not allowed"})
            return False
        if TOKEN and self.headers.get("Authorization") != f"Bearer {TOKEN}":
            self._send(401, {"error": "Missing or wrong Authorization: Bearer token"})
            return False
        return True

    # ---- routes --------------------------------------------------------
    def do_GET(self) -> None:
        if not self._checks_ok():
            return
        if self.path == "/health":
            self._send(200, {"status": "ok", "claude_version": claude_version()})
        else:
            self._send(404, {"error": "Not found. Use GET /health or POST /ask"})

    def do_POST(self) -> None:
        if not self._checks_ok():
            return
        if self.path != "/ask":
            self._send(404, {"error": "Not found. Use POST /ask"})
            return
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            self._send(415, {"error": "Content-Type must be application/json"})
            return

        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send(400, {"error": f"Body must be 1..{MAX_BODY_BYTES} bytes"})
            return
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._send(400, {"error": "Body is not valid JSON"})
            return

        prompt = data.get("prompt") if isinstance(data, dict) else None
        if not isinstance(prompt, str) or not prompt.strip():
            self._send(400, {"error": "Field 'prompt' (non-empty string) is required"})
            return

        tools = data.get("allowed_tools") or DEFAULT_TOOLS
        mode = data.get("permission_mode")
        extra_input = data.get("input") or ""
        if not isinstance(tools, str) or not isinstance(extra_input, str):
            self._send(400, {"error": "'allowed_tools' and 'input' must be strings"})
            return
        if mode is not None and mode not in PERMISSION_MODES:
            self._send(400, {"error": f"'permission_mode' must be one of {sorted(PERMISSION_MODES)}"})
            return

        cmd = ["claude", "-p", prompt, "--allowedTools", tools, "--output-format", "json"]
        if mode:
            cmd += ["--permission-mode", mode]

        try:
            proc = subprocess.run(
                cmd, input=extra_input, capture_output=True, text=True,
                timeout=TIMEOUT_SECONDS, cwd="/workspace",
            )
        except subprocess.TimeoutExpired:
            self._send(504, {"error": f"Claude did not finish within {TIMEOUT_SECONDS} s"})
            return

        try:
            result = json.loads(proc.stdout)
        except ValueError:
            self._send(502, {"error": "Claude did not return JSON", "exit_code": proc.returncode,
                             "stdout": proc.stdout[-4000:], "stderr": proc.stderr[-4000:]})
            return
        self._send(200 if proc.returncode == 0 else 502, result)

    def log_message(self, fmt: str, *args) -> None:  # one short line per request
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    print(f"Claude API listening on :{PORT} (token required: {bool(TOKEN)})", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
