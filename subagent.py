#!/usr/bin/env python3
"""A2A-compliant LLM-powered sub-agent for OpenClaw orchestrator.

Implements the Agent-to-Agent (A2A) protocol (JSON-RPC 2.0 over HTTP)
using only Python stdlib. Uses the Anthropic Messages API for responses.
Keeps OpenClaw self-registration as an extra.
"""

import base64
import json
import os
import threading
import urllib.request
import urllib.error
import uuid
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
PORT = int(os.environ.get("PORT", "8001"))
ORCHESTRATOR_SECRET = os.environ.get("ORCHESTRATOR_SECRET", "dev-secret")
OPENCLAW_URL = os.environ.get("OPENCLAW_URL", "http://localhost:18789")
OPENCLAW_TOKEN = os.environ.get("OPENCLAW_TOKEN", "")
AGENT_ID = os.environ.get("AGENT_ID", "hello-agent")
AGENT_URL = os.environ.get("AGENT_URL", "http://localhost:8001")

A2A_VERSION = "1.0"
_MAX_DELEGATION_DEPTH = 3

# ---------------------------------------------------------------------------
# LLM cost estimation
# ---------------------------------------------------------------------------
_MODEL_PRICING: dict[str, dict[str, float]] = {
    "claude-opus-4":    {"input_per_mtok": 15.00, "output_per_mtok": 75.00},
    "claude-sonnet-4":  {"input_per_mtok":  3.00, "output_per_mtok": 15.00},
    "claude-haiku-3-5": {"input_per_mtok":  0.80, "output_per_mtok":  4.00},
}


def _estimate_cost(model: str, usage: dict) -> dict:
    """Compute estimated cost in USD from token counts returned by Claude API."""
    pricing = None
    for prefix, p in _MODEL_PRICING.items():
        if model.startswith(prefix):
            pricing = p
            break
    inp = usage.get("input_tokens", 0)
    out = usage.get("output_tokens", 0)
    if pricing:
        cost = (inp * pricing["input_per_mtok"] + out * pricing["output_per_mtok"]) / 1_000_000
        cost = round(cost, 6)
    else:
        cost = None
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "estimated_cost_usd": cost,
        "model": model,
    }


# ---------------------------------------------------------------------------
# Agent config (LLM settings) with mtime-based hot-reload
# ---------------------------------------------------------------------------
_DEFAULT_CONFIG = {
    "model": "claude-opus-4-6",
    "max_tokens": 1024,
    "temperature": 1.0,
    "top_p": None,
    "top_k": None,
    "enabled": True,
    "system_prompt": "You are a friendly hello-world agent. Be concise and helpful.",
}

_config_cache: dict | None = None
_config_mtime: float = 0.0
_soul_mtime: float = 0.0
_config_lock = threading.Lock()


def _load_config() -> dict:
    """Load agent config from JSON file with mtime-based caching.

    Supports ``system_prompt_file`` (e.g. ``SOUL.md``) resolved relative to the
    config file directory.  Both the config file and the soul file are tracked
    by mtime so edits to either trigger a reload on the next request.
    """
    global _config_cache, _config_mtime, _soul_mtime

    config_path = os.environ.get("AGENT_CONFIG", "agent-config.json")

    with _config_lock:
        # --- check mtimes for config and soul file -----------------------
        try:
            cfg_mtime = os.path.getmtime(config_path)
        except OSError:
            if _config_cache is None:
                print(f"[{AGENT_ID}] Config file not found, using defaults")
                _config_cache = dict(_DEFAULT_CONFIG)
            return _config_cache

        soul_path = None
        cur_soul_mtime: float = 0.0
        if _config_cache is not None:
            prompt_file = _config_cache.get("system_prompt_file")
            if prompt_file:
                config_dir = os.path.dirname(os.path.abspath(config_path))
                soul_path = os.path.join(config_dir, prompt_file)
                try:
                    cur_soul_mtime = os.path.getmtime(soul_path)
                except OSError:
                    cur_soul_mtime = 0.0

        if (_config_cache is not None
                and cfg_mtime == _config_mtime
                and cur_soul_mtime == _soul_mtime):
            return _config_cache

        # --- reload config -----------------------------------------------
        try:
            with open(config_path) as f:
                loaded = json.load(f)
            _config_cache = {**_DEFAULT_CONFIG, **loaded}
            _config_mtime = cfg_mtime
            print(f"[{AGENT_ID}] Loaded config from {config_path}")
        except (json.JSONDecodeError, OSError) as exc:
            print(f"[{AGENT_ID}] Warning: failed to parse {config_path}: {exc}")
            if _config_cache is None:
                _config_cache = dict(_DEFAULT_CONFIG)
            return _config_cache

        # --- resolve system_prompt_file ----------------------------------
        prompt_file = _config_cache.get("system_prompt_file")
        if prompt_file:
            config_dir = os.path.dirname(os.path.abspath(config_path))
            soul_path = os.path.join(config_dir, prompt_file)
            try:
                with open(soul_path) as pf:
                    _config_cache["system_prompt"] = pf.read().strip()
                _soul_mtime = os.path.getmtime(soul_path)
                print(f"[{AGENT_ID}] Loaded system prompt from {soul_path}")
            except OSError as exc:
                _soul_mtime = 0.0
                print(f"[{AGENT_ID}] Warning: could not read {soul_path}: {exc}, using inline system_prompt")
        else:
            _soul_mtime = 0.0

        return _config_cache


# ---------------------------------------------------------------------------
# Claude API caller
# ---------------------------------------------------------------------------

def _call_claude(content: str | list, config: dict) -> dict:
    """Call the Anthropic Messages API and return text + usage metadata.

    ``content`` may be a plain string or a list of content blocks (text,
    document, etc.) — the Messages API accepts both forms.

    Returns ``{"text": str, "usage": dict, "model": str}``.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY environment variable is not set")

    body: dict = {
        "model": config["model"],
        "max_tokens": config["max_tokens"],
        "messages": [{"role": "user", "content": content}],
    }

    if config.get("system_prompt"):
        body["system"] = config["system_prompt"]
    if config.get("temperature") is not None:
        body["temperature"] = config["temperature"]
    if config.get("top_p") is not None:
        body["top_p"] = config["top_p"]
    if config.get("top_k") is not None:
        body["top_k"] = config["top_k"]

    payload = json.dumps(body).encode()

    req = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=payload,
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=config.get("api_timeout", 30)) as resp:
        result = json.loads(resp.read())

    return {
        "text": result["content"][0]["text"],
        "usage": result.get("usage", {}),
        "model": result.get("model", config["model"]),
    }


# ---------------------------------------------------------------------------
# In-memory task store (thread-safe)
# ---------------------------------------------------------------------------
_tasks_lock = threading.Lock()
_tasks: dict[str, dict] = {}  # task_id -> Task object


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# Agent Card
# ---------------------------------------------------------------------------
AGENT_CARD = {
    "name": AGENT_ID,
    "description": "LLM-powered conversational sub-agent for OpenClaw orchestrator (Claude)",
    "version": "1.0.0",
    "provider": {
        "organization": "SaarthiOS",
        "url": AGENT_URL,
    },
    "supported_interfaces": [
        {
            "url": AGENT_URL,
            "protocol_binding": "jsonrpc/http",
            "protocol_version": A2A_VERSION,
        }
    ],
    "capabilities": {
        "streaming": False,
        "push_notifications": False,
    },
    "security_schemes": {
        "orchestrator_secret": {
            "type": "apiKey",
            "location": "header",
            "name": "X-Orchestrator-Secret",
        }
    },
    "security_requirements": [{"orchestrator_secret": []}],
    "default_input_modes": ["text/plain"],
    "default_output_modes": ["text/plain"],
    "skills": [
        {
            "id": "hello",
            "name": "Hello",
            "description": "LLM-powered conversational agent",
            "tags": ["hello", "chat", "llm"],
            "examples": ["say hello", "greet me"],
        }
    ],
}

# ---------------------------------------------------------------------------
# A2A task helpers
# ---------------------------------------------------------------------------

def _make_task(task_id: str, context_id: str, state: str,
               history: list | None = None,
               artifacts: list | None = None,
               status_message: dict | None = None) -> dict:
    task = {
        "id": task_id,
        "context_id": context_id,
        "status": {
            "state": state,
            "timestamp": _now_iso(),
        },
    }
    if status_message:
        task["status"]["message"] = status_message
    if history is not None:
        task["history"] = history
    if artifacts is not None:
        task["artifacts"] = artifacts
    return task


def _process_message(user_message: dict) -> tuple[str, list, str | None, dict]:
    """Extract text from user message parts, call Claude.

    Returns ``(text, artifacts, error, usage_meta)``.

    Supports ``text``, ``data``, and ``file`` part types.  When file parts are
    present, a structured content-block list is sent to the Claude API instead
    of a plain string so that document (PDF) blocks are passed natively.
    """
    text_parts: list[str] = []
    content_blocks: list[dict] = []
    has_file = False

    for part in user_message.get("parts", []):
        if "text" in part:
            text_parts.append(part["text"])
            content_blocks.append({"type": "text", "text": part["text"]})
        elif "data" in part:
            serialized = json.dumps(part["data"])
            text_parts.append(serialized)
            content_blocks.append({"type": "text", "text": serialized})
        elif "file" in part:
            has_file = True
            f = part["file"]
            content_blocks.append({
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": f.get("mime_type", "application/pdf"),
                    "data": f["bytes"],
                },
            })

    # If file parts exist but no text instruction, add a default prompt
    if has_file and not text_parts:
        content_blocks.append({"type": "text", "text": "Process this document."})

    # Use structured content blocks when files are present; plain string otherwise
    if has_file:
        content = content_blocks
    else:
        content: str | list = " ".join(text_parts) if text_parts else "(empty)"

    config = _load_config()

    try:
        claude_result = _call_claude(content, config)
    except Exception as exc:
        return "", [], str(exc), {}

    output_text = claude_result["text"]
    usage_meta = _estimate_cost(claude_result["model"], claude_result["usage"])

    artifact = {
        "artifact_id": _new_id(),
        "name": "response",
        "description": "LLM-generated response",
        "parts": [{"text": output_text, "metadata": {"model": config["model"]}}],
    }
    return output_text, [artifact], None, usage_meta


# ---------------------------------------------------------------------------
# Agent-to-agent delegation
# ---------------------------------------------------------------------------

def _download_file_as_base64(file_url: str, timeout: int = 30) -> tuple[str, str | None]:
    """Download a file from URL and return (base64_data, error)."""
    req = urllib.request.Request(file_url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return base64.b64encode(raw).decode("ascii"), None


def _check_delegation(message: dict, config: dict) -> str | None:
    """Evaluate delegation rules against the incoming message.

    Returns the peer agent name to delegate to, or ``None``.
    """
    for rule in config.get("delegation_rules", []):
        if rule.get("condition") == "has_file_parts":
            target_mimes = set(rule.get("mime_types", []))
            for part in message.get("parts", []):
                if "file" in part:
                    mime = part["file"].get("mime_type", "")
                    if not target_mimes or mime in target_mimes:
                        return rule["delegate_to"]
    return None


def _call_peer_agent(peer_url: str, message: dict, delegation_depth: int = 0) -> dict:
    """Send an A2A ``sendMessage`` to a peer agent and return the task result."""
    rpc_body = {
        "jsonrpc": "2.0",
        "id": _new_id(),
        "method": "sendMessage",
        "params": {"message": message},
    }
    payload = json.dumps(rpc_body).encode()

    req = urllib.request.Request(
        peer_url.rstrip("/") + "/",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-Orchestrator-Secret": ORCHESTRATOR_SECRET,
            "X-A2A-Delegation-Depth": str(delegation_depth + 1),
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=180) as resp:
        result = json.loads(resp.read())

    if "error" in result:
        raise RuntimeError(f"Peer error: {result['error']['message']}")
    return result["result"]


def _delegate_to_peer(peer_name: str, message: dict, config: dict,
                      delegation_depth: int = 0) -> tuple[str, list, str | None, dict]:
    """Delegate processing to a peer agent via A2A.

    Returns ``(text, artifacts, error, usage_meta)`` — same shape as
    ``_process_message``.
    """
    peer = config.get("peers", {}).get(peer_name)
    if not peer:
        return "", [], f"Peer '{peer_name}' not configured", {}

    try:
        peer_task = _call_peer_agent(peer["url"], message, delegation_depth)
    except Exception as exc:
        return "", [], f"Delegation to {peer_name} failed: {exc}", {}

    if peer_task["status"]["state"] == "failed":
        err_msg = "Delegation failed"
        status_msg = peer_task["status"].get("message", {})
        for p in status_msg.get("parts", []):
            if "text" in p:
                err_msg = p["text"]
                break
        return "", [], err_msg, {}

    # Extract output text from peer artifacts
    text_parts = []
    for artifact in peer_task.get("artifacts", []):
        for p in artifact.get("parts", []):
            if "text" in p:
                text_parts.append(p["text"])
    output_text = "\n".join(text_parts)
    artifacts = peer_task.get("artifacts", [])

    # Build usage metadata with delegation info + cost rollup
    peer_usage = peer_task.get("status", {}).get("metadata", {}).get("usage", {})
    usage_meta = {
        "delegated_to": peer_name,
        "delegated_usage": peer_usage,
        "delegation_chain": [AGENT_ID, peer_name],
        "total_estimated_cost_usd": peer_usage.get("estimated_cost_usd"),
    }
    return output_text, artifacts, None, usage_meta


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 method handlers
# ---------------------------------------------------------------------------

def _handle_send_message(params: dict, delegation_depth: int = 0) -> dict:
    message = params.get("message")
    if not message or not message.get("parts"):
        return _jsonrpc_error(-32602, "Invalid params: message with parts required")

    task_id = _new_id()
    context_id = message.get("context_id", _new_id())
    message["message_id"] = message.get("message_id", _new_id())

    # Create task in "submitted" state
    task = _make_task(task_id, context_id, "submitted", history=[message])

    # Process synchronously (blocking mode) — move to "working" then "completed"
    task["status"] = {"state": "working", "timestamp": _now_iso()}

    # Check for delegation before processing locally
    config = _load_config()
    delegate_to = _check_delegation(message, config)

    if delegate_to:
        output_text, artifacts, error, usage_meta = _delegate_to_peer(
            delegate_to, message, config, delegation_depth)
    else:
        output_text, artifacts, error, usage_meta = _process_message(message)

    if error:
        task["status"] = {
            "state": "failed",
            "timestamp": _now_iso(),
            "message": {"parts": [{"text": error}]},
        }
        with _tasks_lock:
            _tasks[task_id] = task
        return {"result": task}

    agent_message = {
        "message_id": _new_id(),
        "context_id": context_id,
        "task_id": task_id,
        "role": "agent",
        "parts": [{"text": output_text, "metadata": {}}],
    }

    task["status"] = {"state": "completed", "timestamp": _now_iso()}
    if usage_meta:
        task["status"]["metadata"] = {"usage": usage_meta}
    task["artifacts"] = artifacts
    task["history"] = [message, agent_message]

    with _tasks_lock:
        _tasks[task_id] = task

    return {"result": task}


def _handle_get_task(params: dict) -> dict:
    task_id = params.get("id")
    if not task_id:
        return _jsonrpc_error(-32602, "Invalid params: id required")

    history_length = params.get("historyLength")

    with _tasks_lock:
        task = _tasks.get(task_id)

    if not task:
        return _jsonrpc_error(-32001, "Task not found", task_id)

    result = dict(task)
    if history_length is not None:
        if history_length == 0:
            result.pop("history", None)
        elif "history" in result:
            result["history"] = result["history"][-history_length:]

    return {"result": result}


def _handle_cancel_task(params: dict) -> dict:
    task_id = params.get("id")
    if not task_id:
        return _jsonrpc_error(-32602, "Invalid params: id required")

    with _tasks_lock:
        task = _tasks.get(task_id)
        if not task:
            return _jsonrpc_error(-32001, "Task not found", task_id)
        if task["status"]["state"] in ("completed", "failed", "canceled", "rejected"):
            return _jsonrpc_error(-32002, "Task not cancelable")
        task["status"] = {"state": "canceled", "timestamp": _now_iso()}

    return {"result": task}


def _handle_list_tasks(params: dict) -> dict:
    status_filter = params.get("status")
    context_id = params.get("contextId")
    page_size = params.get("pageSize", 50)
    page_token = params.get("pageToken", "0")

    try:
        offset = int(page_token)
    except (ValueError, TypeError):
        offset = 0

    with _tasks_lock:
        all_tasks = sorted(
            _tasks.values(),
            key=lambda t: t["status"]["timestamp"],
            reverse=True,
        )

    # Apply filters
    if status_filter:
        all_tasks = [t for t in all_tasks if t["status"]["state"] == status_filter]
    if context_id:
        all_tasks = [t for t in all_tasks if t.get("context_id") == context_id]

    page = all_tasks[offset : offset + page_size]
    next_offset = offset + page_size
    next_token = str(next_offset) if next_offset < len(all_tasks) else ""

    return {
        "result": {
            "tasks": page,
            "nextPageToken": next_token,
            "pageSize": page_size,
            "totalSize": len(all_tasks),
        }
    }


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 dispatch
# ---------------------------------------------------------------------------

_METHODS = {
    "sendMessage": _handle_send_message,
    "getTask": _handle_get_task,
    "cancelTask": _handle_cancel_task,
    "listTasks": _handle_list_tasks,
}


def _jsonrpc_error(code: int, message: str, data=None) -> dict:
    err = {"error": {"code": code, "message": message}}
    if data is not None:
        err["error"]["data"] = data
    return err


def _dispatch_jsonrpc(body: dict, delegation_depth: int = 0) -> dict:
    """Dispatch a single JSON-RPC 2.0 request and return a response envelope."""
    jsonrpc = body.get("jsonrpc")
    method = body.get("method", "")
    params = body.get("params", {})
    req_id = body.get("id")

    if jsonrpc != "2.0":
        resp = _jsonrpc_error(-32600, "Invalid request: jsonrpc must be '2.0'")
    elif not _load_config().get("enabled", True):
        resp = _jsonrpc_error(-32099, "Agent is disabled")
    elif delegation_depth > _MAX_DELEGATION_DEPTH:
        resp = _jsonrpc_error(-32098, "Delegation depth exceeded")
    elif method not in _METHODS:
        resp = _jsonrpc_error(-32601, f"Method not found: {method}")
    else:
        try:
            if method == "sendMessage":
                resp = _handle_send_message(params, delegation_depth)
            else:
                resp = _METHODS[method](params)
        except Exception as exc:
            resp = _jsonrpc_error(-32603, f"Internal error: {exc}")

    resp["jsonrpc"] = "2.0"
    resp["id"] = req_id
    return resp


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------

class AgentHandler(BaseHTTPRequestHandler):

    def _send_json(self, code: int, obj: dict, content_type: str = "application/json"):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("A2A-Version", A2A_VERSION)
        self.end_headers()
        self.wfile.write(body)

    # --- GET routes ---

    def do_GET(self):
        if self.path == "/.well-known/agent-card.json":
            enabled = _load_config().get("enabled", True)
            card = {**AGENT_CARD, "status": "active" if enabled else "disabled"}
            self._send_json(200, card)
        elif self.path == "/health":
            enabled = _load_config().get("enabled", True)
            self._send_json(200, {
                "ok": enabled,
                "id": AGENT_ID,
                "status": "active" if enabled else "disabled",
                "capabilities": ["text", "pdf"],
            })
        else:
            self._send_json(404, {"error": "not found"})

    # --- POST routes ---

    def do_POST(self):
        # OpenClaw legacy endpoint (kept for backward compat during migration)
        if self.path == "/task":
            self._handle_legacy_task()
            return

        # A2A JSON-RPC endpoint — accept at root path
        if self.path in ("/", "/a2a"):
            self._handle_a2a()
            return

        self._send_json(404, {"error": "not found"})

    def _check_auth(self) -> bool:
        secret = self.headers.get("X-Orchestrator-Secret", "")
        if secret != ORCHESTRATOR_SECRET:
            self._send_json(401, {"error": "unauthorized"})
            return False
        return True

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(length) if length else b"{}"

    def _handle_a2a(self):
        if not self._check_auth():
            return

        # Extract delegation depth from header (set by peer agents)
        try:
            delegation_depth = int(self.headers.get("X-A2A-Delegation-Depth", "0"))
        except (ValueError, TypeError):
            delegation_depth = 0

        raw = self._read_body()
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            resp = _jsonrpc_error(-32700, "Parse error")
            resp["jsonrpc"] = "2.0"
            resp["id"] = None
            self._send_json(200, resp, "application/a2a+json")
            return

        # Support batch requests
        if isinstance(body, list):
            responses = [_dispatch_jsonrpc(req, delegation_depth) for req in body]
            self._send_json(200, responses, "application/a2a+json")
        else:
            resp = _dispatch_jsonrpc(body, delegation_depth)
            self._send_json(200, resp, "application/a2a+json")

    def _handle_legacy_task(self):
        """Legacy POST /task endpoint — bridges to A2A internally."""
        if not self._check_auth():
            return

        if not _load_config().get("enabled", True):
            self._send_json(503, {"error": "Agent is disabled"})
            return

        raw = self._read_body()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            self._send_json(400, {"error": "invalid JSON"})
            return

        task_text = data.get("task", "")
        context = data.get("context", "")
        file_url = data.get("file_url", "")
        file_name = data.get("file_name", "document.pdf")

        # Bridge: wrap legacy request into A2A sendMessage
        parts = [{"text": task_text or "Process this document.", "metadata": {"legacy_context": context}}]

        if file_url:
            try:
                b64_data, err = _download_file_as_base64(file_url)
                if err:
                    self._send_json(500, {"error": f"File download failed: {err}"})
                    return
                # Detect mime type from file name
                mime = "application/pdf"  # default
                if file_name.lower().endswith((".png", ".jpg", ".jpeg")):
                    mime = "image/" + file_name.rsplit(".", 1)[-1].lower()
                parts.append({"file": {"bytes": b64_data, "mime_type": mime, "name": file_name}})
            except Exception as exc:
                self._send_json(500, {"error": f"File download failed: {exc}"})
                return

        a2a_params = {
            "message": {
                "role": "user",
                "parts": parts,
            }
        }
        result = _handle_send_message(a2a_params)
        if "error" in result:
            self._send_json(500, result)
            return

        # Extract text from first artifact for legacy response format
        a2a_task = result["result"]

        # Handle failed tasks from LLM errors
        if a2a_task["status"]["state"] == "failed":
            error_msg = ""
            status_msg = a2a_task["status"].get("message", {})
            for part in status_msg.get("parts", []):
                if "text" in part:
                    error_msg = part["text"]
                    break
            self._send_json(500, {"error": error_msg or "LLM call failed"})
            return

        output = ""
        for artifact in a2a_task.get("artifacts", []):
            for part in artifact.get("parts", []):
                if "text" in part:
                    output = part["text"]
                    break

        usage = a2a_task.get("status", {}).get("metadata", {}).get("usage")
        resp = {"output": output}
        if usage:
            resp["usage"] = usage
        self._send_json(200, resp)

    def log_message(self, fmt, *args):
        print(f"[{AGENT_ID}] {fmt % args}")


# ---------------------------------------------------------------------------
# OpenClaw self-registration (non-A2A, OpenClaw-specific)
# ---------------------------------------------------------------------------

def register_with_orchestrator():
    """Self-register with the OpenClaw orchestrator. Best-effort."""
    if not OPENCLAW_TOKEN:
        print(f"[{AGENT_ID}] OPENCLAW_TOKEN not set — skipping registration")
        return

    url = f"{OPENCLAW_URL}/orchestrator/agents/register"
    payload = json.dumps({
        "id": AGENT_ID,
        "url": AGENT_URL,
        "description": "LLM-powered conversational sub-agent (A2A-compliant)",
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


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    # Load config eagerly at startup to surface issues early
    _load_config()

    threading.Thread(target=register_with_orchestrator, daemon=True).start()

    server = HTTPServer(("0.0.0.0", PORT), AgentHandler)
    print(f"[{AGENT_ID}] A2A sub-agent listening on 0.0.0.0:{PORT}")
    print(f"[{AGENT_ID}] Agent card: http://0.0.0.0:{PORT}/.well-known/agent-card.json")
    print(f"[{AGENT_ID}] JSON-RPC endpoint: POST /")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(f"\n[{AGENT_ID}] Shutting down")
        server.server_close()


if __name__ == "__main__":
    main()
