#!/usr/bin/env python3
"""Hello-world sub-agent for OpenClaw orchestrator."""

import json
import os
import threading
import urllib.request
import urllib.error
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

PORT = int(os.environ.get("PORT", "8001"))
ORCHESTRATOR_SECRET = os.environ.get("ORCHESTRATOR_SECRET", "dev-secret")
OPENCLAW_URL = os.environ.get("OPENCLAW_URL", "http://localhost:18789")
OPENCLAW_TOKEN = os.environ.get("OPENCLAW_TOKEN", "")
AGENT_ID = os.environ.get("AGENT_ID", "hello-agent")
AGENT_URL = os.environ.get("AGENT_URL", "http://localhost:8001")


class AgentHandler(BaseHTTPRequestHandler):
    def _send_json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"ok": True, "id": AGENT_ID})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/task":
            self._handle_task()
        else:
            self._send_json(404, {"error": "not found"})

    def _handle_task(self):
        secret = self.headers.get("X-Orchestrator-Secret", "")
        if secret != ORCHESTRATOR_SECRET:
            self._send_json(401, {"error": "unauthorized"})
            return

        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid JSON"})
            return

        task = data.get("task", "")
        timestamp = datetime.now(timezone.utc).isoformat()
        output = f"Hello from sub-agent! You asked: {task} (at {timestamp})"
        self._send_json(200, {"output": output})

    def log_message(self, fmt, *args):
        print(f"[{AGENT_ID}] {fmt % args}")


def register_with_orchestrator():
    """Self-register with the OpenClaw orchestrator. Best-effort."""
    if not OPENCLAW_TOKEN:
        print(f"[{AGENT_ID}] OPENCLAW_TOKEN not set — skipping registration")
        return

    url = f"{OPENCLAW_URL}/orchestrator/agents/register"
    payload = json.dumps({
        "id": AGENT_ID,
        "url": AGENT_URL,
        "description": "Hello world sub-agent",
    }).encode()

    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {OPENCLAW_TOKEN}",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            print(f"[{AGENT_ID}] Registered with orchestrator ({resp.status})")
    except (urllib.error.URLError, OSError) as exc:
        print(f"[{AGENT_ID}] Registration failed: {exc}")


def main():
    # Register in a background thread so startup isn't blocked
    threading.Thread(target=register_with_orchestrator, daemon=True).start()

    server = HTTPServer(("0.0.0.0", PORT), AgentHandler)
    print(f"[{AGENT_ID}] Listening on 0.0.0.0:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(f"\n[{AGENT_ID}] Shutting down")
        server.server_close()


if __name__ == "__main__":
    main()
