# Agent Orchestrator — Architecture

> Multi-agent swarm architecture built on the A2A (Agent-to-Agent) protocol.
> Python stdlib only. No external dependencies.

---

## System Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                        EXTERNAL CLIENTS                            │
│                                                                     │
│   Telegram User ──► OpenClaw Gateway ──► POST /task (legacy)        │
│   Any A2A Client ─────────────────────► POST /    (JSON-RPC 2.0)   │
└──────────────────────────┬──────────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                     AGENT SWARM (Docker Compose)                    │
│                                                                     │
│  ┌───────────────────────────┐    ┌───────────────────────────────┐ │
│  │      hello-agent :8001    │    │       pdf-agent :8002         │ │
│  │                           │    │                               │ │
│  │  Model: claude-opus-4-6   │    │  Model: claude-sonnet-4-6    │ │
│  │  Temp:  1.0               │    │  Temp:  0                    │ │
│  │  Tokens: 1024             │    │  Tokens: 8192                │ │
│  │                           │    │  Timeout: 120s               │ │
│  │  SOUL.md: friendly chat   │    │  SOUL.md: PDF→markdown       │ │
│  │                           │    │                               │ │
│  │  Delegation Rules:        │    │  No delegation (terminal)    │ │
│  │   PDF ──────────────────────────►                              │ │
│  │   (has_file_parts +       │    │                               │ │
│  │    application/pdf)       │    │                               │ │
│  └───────────────────────────┘    └───────────────────────────────┘ │
│                                                                     │
│  All agents share:  subagent.py (single runtime)                    │
│  Auth:              X-Orchestrator-Secret header                    │
│  Protocol:          JSON-RPC 2.0 / A2A v1.0                        │
└─────────────────────────────────────────────────────────────────────┘
                           │
                           ▼
┌─────────────────────────────────────────────────────────────────────┐
│                      ANTHROPIC CLAUDE API                           │
│                  https://api.anthropic.com/v1/messages               │
└─────────────────────────────────────────────────────────────────────┘
```

---

## Request Flow

### Text Message (no delegation)

```
Client
  │
  │  POST /task {"task": "Hello!"}
  │  X-Orchestrator-Secret: ***
  ▼
hello-agent :8001
  │
  ├─ _handle_legacy_task()
  │    ├─ Extract task_text, context
  │    ├─ Build A2A parts: [{"text": "Hello!"}]
  │    └─ Bridge to _handle_send_message()
  │
  ├─ _check_delegation() → None (no file parts)
  │
  ├─ _process_message()
  │    ├─ Build plain string content
  │    ├─ _call_claude("Hello!", config)
  │    │    └─ POST api.anthropic.com/v1/messages
  │    └─ Return text + usage
  │
  └─► {"output": "Hi there! 👋", "usage": {...}}
```

### PDF Delegation (hello-agent → pdf-agent)

```
Client
  │
  │  POST /task {"task": "Convert", "file_url": "https://...", "file_name": "doc.pdf"}
  ▼
hello-agent :8001
  │
  ├─ _handle_legacy_task()
  │    ├─ Extract task_text, file_url, file_name
  │    ├─ _download_file_as_base64(file_url) → base64 data
  │    ├─ Build parts: [{"text": ...}, {"file": {"bytes": ..., "mime_type": "application/pdf"}}]
  │    └─ Bridge to _handle_send_message()
  │
  ├─ _check_delegation() → "pdf-agent" (has_file_parts + application/pdf)
  │
  ├─ _delegate_to_peer("pdf-agent", message, config)
  │    │
  │    │  A2A JSON-RPC POST http://pdf-agent:8002/
  │    │  X-Orchestrator-Secret: ***
  │    │  X-A2A-Delegation-Depth: 1
  │    ▼
  │  pdf-agent :8002
  │    ├─ _handle_send_message()
  │    ├─ _check_delegation() → None (no rules)
  │    ├─ _process_message()
  │    │    ├─ Build structured content blocks (document + text)
  │    │    ├─ _call_claude(content_blocks, config)
  │    │    │    └─ POST api.anthropic.com/v1/messages (sonnet, temp=0)
  │    │    └─ Return markdown + usage
  │    └─► A2A task response {status: completed, artifacts: [...]}
  │
  ├─ Extract peer artifacts + build delegation metadata
  │    ├─ delegation_chain: ["hello-agent", "pdf-agent"]
  │    ├─ delegated_usage: {tokens, cost, model}
  │    └─ total_estimated_cost_usd
  │
  └─► {"output": "<markdown>", "usage": {delegated_to: "pdf-agent", ...}}
```

### A2A Native Flow (JSON-RPC 2.0)

```
Client
  │
  │  POST / (or /a2a)
  │  Content-Type: application/json
  │  X-Orchestrator-Secret: ***
  │
  │  {"jsonrpc": "2.0", "id": "1", "method": "sendMessage",
  │   "params": {"message": {"role": "user", "parts": [...]}}}
  ▼
Agent
  │
  ├─ _dispatch_jsonrpc()
  │    ├─ Validate jsonrpc == "2.0"
  │    ├─ Check enabled
  │    ├─ Check delegation depth ≤ 3
  │    └─ Route to method handler
  │
  ├─ _handle_send_message(params, delegation_depth)
  │    ├─ _check_delegation() → delegate or process locally
  │    └─ Return A2A task object
  │
  └─► {"jsonrpc": "2.0", "id": "1", "result": {task object}}
```

---

## Endpoints

| Endpoint | Method | Auth | Purpose |
|---|---|---|---|
| `/.well-known/agent-card.json` | GET | No | A2A agent discovery card |
| `/health` | GET | No | Health check + capabilities |
| `/` | POST | Yes | A2A JSON-RPC 2.0 |
| `/a2a` | POST | Yes | A2A JSON-RPC 2.0 (alias) |
| `/task` | POST | Yes | Legacy OpenClaw bridge |

### JSON-RPC Methods

| Method | Params | Description |
|---|---|---|
| `sendMessage` | `{message: {role, parts}}` | Process a message (text/file/data parts) |
| `getTask` | `{id, historyLength?}` | Retrieve task by ID |
| `cancelTask` | `{id}` | Cancel an in-progress task |
| `listTasks` | `{status?, contextId?, pageSize?, pageToken?}` | List tasks with pagination |

---

## Agent Directory Structure

Each agent lives in `agents/<name>/` with a standardized layout:

```
agents/
├── _template/              # Copy this to create a new agent
├── hello-agent/
│   ├── agent-config.json   # Runtime: LLM params, peers, delegation rules
│   ├── SOUL.md             # Runtime: system prompt (hot-reloaded)
│   ├── IDENTITY.md         # Metadata: name, version, emoji, skills
│   ├── AGENTS.md           # Claude Code session instructions
│   ├── TOOLS.md            # Environment notes
│   ├── BOOTSTRAP.md        # First-run checklist
│   ├── USER.md             # Operator context
│   ├── MEMORY.md           # Operational memory index
│   └── HEARTBEAT.md        # Periodic task checklist
└── pdf-agent/
    └── (same structure)
```

**Runtime files** (loaded by subagent.py):
- `agent-config.json` — model, max_tokens, temperature, peers, delegation_rules
- `SOUL.md` — system prompt (via `system_prompt_file` in config)

Both are tracked by mtime and hot-reloaded on next request.

---

## Configuration

### Environment Variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `ANTHROPIC_API_KEY` | **Yes** | — | Claude API key |
| `PORT` | No | `8001` | HTTP listen port |
| `AGENT_CONFIG` | No | `agent-config.json` | Path to config file |
| `ORCHESTRATOR_SECRET` | No | `dev-secret` | Shared auth secret |
| `AGENT_ID` | No | `hello-agent` | Agent identifier |
| `AGENT_URL` | No | `http://localhost:8001` | Public URL for self-registration |
| `OPENCLAW_URL` | No | `http://localhost:18789` | OpenClaw orchestrator URL |
| `OPENCLAW_TOKEN` | No | — | Bearer token for OpenClaw registration |

### agent-config.json Schema

```json
{
  "model": "claude-opus-4-6",
  "max_tokens": 1024,
  "temperature": 1.0,
  "top_p": null,
  "top_k": null,
  "api_timeout": 30,
  "enabled": true,
  "system_prompt_file": "SOUL.md",
  "system_prompt": "fallback if file missing",
  "peers": {
    "pdf-agent": {
      "url": "http://pdf-agent:8002",
      "description": "PDF-to-markdown converter"
    }
  },
  "delegation_rules": [
    {
      "condition": "has_file_parts",
      "mime_types": ["application/pdf"],
      "delegate_to": "pdf-agent"
    }
  ]
}
```

---

## Delegation

### How It Works

```
┌──────────────────────────────────────────────────┐
│              Delegation Decision Tree             │
│                                                   │
│  Incoming message                                 │
│       │                                           │
│       ▼                                           │
│  For each rule in delegation_rules:               │
│       │                                           │
│       ├─ condition == "has_file_parts"?            │
│       │       │                                   │
│       │       ▼                                   │
│       │  Any file part matches mime_types?         │
│       │       │                                   │
│       │   Yes ▼              No ▼                 │
│       │  delegate_to peer    next rule             │
│       │                                           │
│  No rules matched → process locally               │
└──────────────────────────────────────────────────┘
```

### Safety

- **Max delegation depth**: 3 hops (tracked via `X-A2A-Delegation-Depth` header)
- Exceeding depth returns JSON-RPC error `-32098`
- Each hop increments the counter

### Cost Rollup

Delegation responses include full cost tracking:

```json
{
  "delegated_to": "pdf-agent",
  "delegation_chain": ["hello-agent", "pdf-agent"],
  "delegated_usage": {
    "input_tokens": 1500,
    "output_tokens": 3200,
    "estimated_cost_usd": 0.052500,
    "model": "claude-sonnet-4-6"
  },
  "total_estimated_cost_usd": 0.052500
}
```

---

## File Handling

### Legacy Endpoint (POST /task)

When `file_url` is present in the request:

```
1. Download file from URL via urllib
2. Base64-encode the content
3. Detect mime type from file_name extension
4. Append file part to A2A message
5. Delegation rules route to appropriate agent
```

Supported mime detection:
- `.pdf` → `application/pdf` (default)
- `.png` → `image/png`
- `.jpg` / `.jpeg` → `image/jpg` / `image/jpeg`

### A2A File Parts

```json
{
  "file": {
    "bytes": "<base64-encoded>",
    "mime_type": "application/pdf",
    "name": "document.pdf"
  }
}
```

Internally converted to Claude API document content blocks:

```json
{
  "type": "document",
  "source": {
    "type": "base64",
    "media_type": "application/pdf",
    "data": "<base64>"
  }
}
```

---

## Cost Tracking

### Model Pricing (embedded)

| Model Prefix | Input ($/MTok) | Output ($/MTok) |
|---|---|---|
| `claude-opus-4` | $15.00 | $75.00 |
| `claude-sonnet-4` | $3.00 | $15.00 |
| `claude-haiku-3-5` | $0.80 | $4.00 |

### Estimation

```
cost = (input_tokens × input_rate + output_tokens × output_rate) / 1,000,000
```

Rounded to 6 decimal places. Returned in every task response under `status.metadata.usage`.

---

## Task Lifecycle

```
  submitted ──► working ──► completed
                   │
                   ├──► failed    (LLM error, delegation failure)
                   │
                   └──► canceled  (user-initiated via cancelTask)
```

Tasks are stored in-memory (thread-safe dict). **Not persisted** — lost on restart.

---

## Docker Deployment

```
┌─────────────────────────────────────────────┐
│           docker-compose.yml                 │
│                                              │
│  ┌────────────────────┐  ┌────────────────┐ │
│  │  hello-agent       │  │  pdf-agent     │ │
│  │  python:3.12-slim  │  │  python:3.12-slim│
│  │  :8001 → 8001      │  │  :8002 → 8002  │ │
│  │                    │  │                │ │
│  │  volumes:          │  │  volumes:      │ │
│  │   agents/hello-    │  │   agents/pdf-  │ │
│  │   agent:/app/agent │  │   agent:/app/  │ │
│  │   (read-only)      │  │   agent (ro)   │ │
│  └────────────────────┘  └────────────────┘ │
│                                              │
│  Shared: Dockerfile, subagent.py             │
│  Config: per-agent via volume mount          │
│  Hot-reload: edit SOUL.md or config → auto   │
└─────────────────────────────────────────────┘
```

### Adding a New Agent

```bash
# 1. Copy template
cp -r agents/_template agents/my-agent

# 2. Edit SOUL.md (system prompt) and agent-config.json (LLM params)

# 3. Add service to docker-compose.yml:
#    my-agent:
#      build: .
#      ports: ["8003:8003"]
#      environment:
#        PORT: "8003"
#        AGENT_ID: "my-agent"
#        AGENT_CONFIG: "/app/agent/agent-config.json"
#        ...
#      volumes:
#        - ./agents/my-agent:/app/agent:ro

# 4. Optionally add as peer in other agents' configs

# 5. Build and start
docker compose up --build -d
```

---

## Authentication

All authenticated endpoints require:

```
X-Orchestrator-Secret: <shared-secret>
```

Mismatch returns HTTP 401. Default: `dev-secret`. Override via `ORCHESTRATOR_SECRET` env var.

Agent-to-agent calls automatically include this header.

---

## Testing

```bash
# Load environment
set -a && source .env && set +a

# Run all tests
./tests/hello-agent.sh     # Text, legacy, auth
./tests/pdf-agent.sh       # PDF processing, file parts
./tests/delegation.sh      # Cross-agent delegation + cost rollup
```

---

## Key Design Decisions

| Decision | Rationale |
|---|---|
| Python stdlib only | Zero dependencies, single-file deploy, no pip |
| Synchronous processing | Simple mental model, adequate for current scale |
| In-memory task store | No persistence needed yet; agents are stateless workers |
| mtime-based hot-reload | Edit SOUL.md or config without restart |
| Shared secret auth | Simple, sufficient for internal swarm communication |
| Delegation depth limit (3) | Prevents infinite loops in circular peer configs |
| Cost tracking in every response | Operational visibility from day one |
| Single `subagent.py` runtime | All agents share the same code; behavior differs via config |
