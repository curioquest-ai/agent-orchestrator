# Agent Orchestrator — Architecture

> Multi-agent swarm architecture built on the A2A (Agent-to-Agent) protocol.
> Core runtime is Python stdlib only. SDK-enabled agents use Claude Agent SDK for skills.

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
│  ┌──────────────────────┐  ┌──────────────────────────────────────┐ │
│  │  hello-agent :8001   │  │  doc-agent :8002                    │ │
│  │                      │  │                                      │ │
│  │  claude-opus-4-6     │  │  claude-sonnet-4-6                  │ │
│  │  Temp: 1.0           │  │  Temp: 0                            │ │
│  │  Tokens: 1024        │  │  Tokens: 8192                      │ │
│  │  Dockerfile (base)   │  │  Dockerfile.sdk                    │ │
│  │                      │  │  (PDF + XLSX skills)               │ │
│  │  SOUL: friendly chat │  │  SOUL: document→markdown           │ │
│  │                      │  │                                      │ │
│  │  Delegation Rules:   │  │  Terminal (no peers)                │ │
│  │   PDF ─────────────────►│                                      │ │
│  │   CSV/XLS/XLSX/XLSB ──►│                                      │ │
│  └──────────────────────┘  └──────────────────────────────────────┘ │
│                                                                     │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │  gworkspace-agent :8003                                      │   │
│  │                                                              │   │
│  │  claude-sonnet-4-6    Temp: 0.5    Tokens: 4096              │   │
│  │  Dockerfile.google (python + google-api-python-client)       │   │
│  │  SOUL: Google Workspace research assistant                   │   │
│  │  Tools: gmail_search, gmail_read, drive_search, drive_read,  │   │
│  │         sheets_read, docs_read                               │   │
│  │  Terminal (no peers)                                         │   │
│  └──────────────────────────────────────────────────────────────┘   │
│                                                                     │
│  All agents share:  subagent.py (single runtime)                    │
│  Auth:              X-Orchestrator-Secret header                    │
│  Protocol:          JSON-RPC 2.0 / A2A v1.0                        │
│  SDK agents:        Claude Agent SDK + project skills (.claude/skills/) │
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
  └─► {"output": "Hi there!", "usage": {...}}
```

### PDF Delegation (hello-agent → doc-agent)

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
  ├─ _check_delegation() → "doc-agent" (has_file_parts + application/pdf)
  │
  ├─ _delegate_to_peer("doc-agent", message, config)
  │    │
  │    │  A2A JSON-RPC POST http://doc-agent:8002/
  │    │  X-Orchestrator-Secret: ***
  │    │  X-A2A-Delegation-Depth: 1
  │    ▼
  │  doc-agent :8002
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
  │    ├─ delegation_chain: ["hello-agent", "doc-agent"]
  │    ├─ delegated_usage: {tokens, cost, model}
  │    └─ total_estimated_cost_usd
  │
  └─► {"output": "<markdown>", "usage": {delegated_to: "doc-agent", ...}}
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
├── doc-agent/
│   └── (same structure)
└── gworkspace-agent/
    └── (same structure — Google Workspace research assistant)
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
| `MEMORY_DIR` | No | `/app/data/memories` | Directory for persistent memory files |
| `GOOGLE_CLIENT_ID` | No | — | Google OAuth2 client ID (for gworkspace-agent) |
| `GOOGLE_CLIENT_SECRET` | No | — | Google OAuth2 client secret (for gworkspace-agent) |
| `GOOGLE_REFRESH_TOKEN` | No | — | Google OAuth2 refresh token (for gworkspace-agent) |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | No | — | Path to Google service account JSON (alternative auth) |
| `GOOGLE_TOKEN_FILE` | No | — | Path to Google token JSON file (alternative auth) |
| `GOOGLE_APPLICATION_CREDENTIALS` | No | — | Path to WIF credential config JSON (for WIF auth) |
| `GOOGLE_OAUTH_CLIENT_ID` | No | — | OAuth Client ID for WIF OIDC token refresh |
| `GOOGLE_OAUTH_CLIENT_SECRET` | No | — | OAuth Client Secret for WIF OIDC token refresh |
| `GOOGLE_OAUTH_REFRESH_TOKEN` | No | — | OAuth Refresh Token for WIF OIDC token refresh |
| `GOOGLE_WIF_TOKEN_PATH` | No | `/var/run/gworkspace/oidc-token` | Path to write OIDC id_token for WIF |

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
    "doc-agent": {
      "url": "http://doc-agent:8002",
      "description": "Document-to-markdown converter (PDF, CSV, XLS, XLSX, XLSB)"
    }
  },
  "delegation_rules": [
    {
      "condition": "has_file_parts",
      "mime_types": ["application/pdf"],
      "delegate_to": "doc-agent"
    },
    {
      "condition": "has_file_parts",
      "mime_types": [
        "text/csv",
        "application/vnd.ms-excel",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "application/vnd.ms-excel.sheet.binary.macroEnabled.12"
      ],
      "delegate_to": "doc-agent"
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
  "delegated_to": "doc-agent",
  "delegation_chain": ["hello-agent", "doc-agent"],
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
- `.csv` → `text/csv`
- `.xls` → `application/vnd.ms-excel`
- `.xlsx` → `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- `.xlsb` → `application/vnd.ms-excel.sheet.binary.macroEnabled.12`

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
┌─────────────────────────────────────────────────────┐
│           docker-compose.yml                         │
│                                                      │
│  ┌────────────────────┐  ┌────────────────────────┐  │
│  │  hello-agent       │  │  doc-agent             │  │
│  │  Dockerfile (base) │  │  Dockerfile.sdk        │  │
│  │  :8001 → 8001      │  │  :8002 → 8002          │  │
│  │                    │  │                        │  │
│  │  volumes:          │  │  volumes:              │  │
│  │   agents/hello-    │  │   agents/doc-          │  │
│  │   agent:/app/agent │  │   agent:/app/agent     │  │
│  │   (read-only)      │  │   (read-only)          │  │
│  │   data/hello-agent │  │   data/doc-agent       │  │
│  │   :/app/data (rw)  │  │   :/app/data (rw)      │  │
│  └────────────────────┘  └────────────────────────┘  │
│                                                      │
│  ┌────────────────────────┐                          │
│  │  gworkspace-agent      │                          │
│  │  Dockerfile.google     │                          │
│  │  :8003 → 8003          │                          │
│  │                        │                          │
│  │  volumes:              │                          │
│  │   agents/gworkspace-   │                          │
│  │   agent:/app/agent     │                          │
│  │   (read-only)          │                          │
│  │   data/gworkspace-     │                          │
│  │   agent:/app/data (rw) │                          │
│  └────────────────────────┘                          │
│                                                      │
│  Dockerfiles:                                        │
│   Dockerfile        — base (python:3.12-slim, no deps) │
│   Dockerfile.sdk    — SDK-enabled (+ Node.js, claude-agent-sdk) │
│   Dockerfile.google — Google-enabled (+ google-api-python-client) │
│  Shared: subagent.py + google_tools.py (conditional)  │
│  Config: per-agent via volume mount                  │
│  Hot-reload: edit SOUL.md or config → auto           │
└──────────────────────────────────────────────────────┘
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

## Claude Agent SDK Integration

The doc-agent uses `Dockerfile.sdk` which includes the Claude Agent SDK. The SDK provides access to project-level skills stored in `.claude/skills/`.

### How It Works

```
subagent.py startup
       │
       ├─ try: import claude_agent_sdk → _HAS_SDK = True
       └─ except ImportError         → _HAS_SDK = False (base Dockerfile)

Incoming file request
       │
       ├─ _HAS_SDK == True AND has_file?
       │       │
       │   Yes ▼
       │   _build_file_prompt()     → write file to /tmp, build text prompt
       │   _call_claude_sdk()       → Agent SDK query() with skills
       │       └─ SDK discovers .claude/skills/ (XLSX, PDF)
       │       └─ Claude autonomously invokes relevant skill
       │
       └─ No → _call_claude()       → raw Anthropic API (existing path)
```

### Skills Directory

```
.claude/skills/
├── xlsx/
│   ├── SKILL.md          # Spreadsheet conversion instructions
│   ├── scripts/          # recalc.py (pandas + openpyxl)
│   └── references/
└── pdf/
    ├── SKILL.md          # PDF extraction instructions
    ├── scripts/          # extract.py (pypdf + pdfplumber)
    └── references/
```

Skills are discovered automatically via `setting_sources=["project"]` in the SDK options.

---

## Memory

### Cross-Conversation Memory via Claude Memory Tool

Agents have persistent memory across conversations, managed autonomously by Claude via the [Memory Tool](https://docs.anthropic.com/en/docs/agents-and-tools/tool-use/memory-tool) (beta). The LLM decides what to remember — no custom extraction logic.

### How It Works

```
Request arrives at _call_claude()
       │
       ├─ Include memory tool in tools: [{"type": "memory_20250818", "name": "memory"}]
       ├─ Add beta header: anthropic-beta: context-management-2025-06-27
       │
       ▼
  ┌─ API call loop ──────────────────────────────────┐
  │                                                   │
  │  Claude responds with stop_reason                 │
  │       │                                           │
  │   "end_turn" → extract text, return               │
  │       │                                           │
  │   "tool_use" → for each tool_use block:           │
  │       │    _handle_memory_tool(input, memories_dir)│
  │       │    (view/create/str_replace/insert/        │
  │       │     delete/rename)                         │
  │       │                                           │
  │       ├─ Append assistant message + tool_results   │
  │       └─ Loop back to API call                     │
  └───────────────────────────────────────────────────┘
```

### Storage

Memory files are stored on disk at `data/<agent>/memories/` (mounted as writable Docker volumes):

```
data/
├── hello-agent/
│   └── memories/
│       ├── user_preferences.md
│       └── ...
└── doc-agent/
    └── memories/
        └── ...
```

### SDK Path (doc-agent)

The Claude Agent SDK doesn't support the memory tool directly. For SDK-based agents:
- Before calling `_call_claude_sdk()`, memory files are read from disk and injected into the system prompt as `<memories>` context
- This gives read access to memories during file processing
- Write access works via text-only requests (which use `_call_claude()` with the full tool loop)

### Path Security

All file paths are validated to stay within `memories_dir`:
- `../`, `..\`, and URL-encoded traversal patterns are rejected
- Paths are resolved via `os.path.normpath()` and prefix-checked

---

## Authentication

All authenticated endpoints require:

```
X-Orchestrator-Secret: <shared-secret>
```

Mismatch returns HTTP 401. Default: `dev-secret`. Override via `ORCHESTRATOR_SECRET` env var.

Agent-to-agent calls automatically include this header.

---

## Google Workspace Integration

The gworkspace-agent uses `Dockerfile.google` which includes `google-api-python-client`. Google tools are defined in `google_tools.py` and conditionally imported by `subagent.py`.

### How It Works

```
subagent.py startup
       │
       ├─ try: import google_tools → _HAS_GOOGLE = google_tools_available()
       └─ except ImportError       → _HAS_GOOGLE = False (base/SDK Dockerfile)

_call_claude() tool loop
       │
       ├─ tools = [memory_tool] + (GOOGLE_TOOLS if _HAS_GOOGLE)
       │
       └─ tool_use block dispatch:
              ├─ name == "memory"           → _handle_memory_tool()
              ├─ name in GOOGLE_TOOL_NAMES  → handle_google_tool()
              └─ else                       → error
```

### Google Tools

| Tool | API | Description |
|---|---|---|
| `gmail_search` | Gmail v1 | Search emails by query syntax |
| `gmail_read` | Gmail v1 | Read full email by message ID |
| `drive_search` | Drive v3 | Search files by name/content/type |
| `drive_read` | Drive v3 | Read file text (exports Google Docs as text) |
| `sheets_read` | Sheets v4 | Read spreadsheet data as markdown table |
| `docs_read` | Drive v3 | Read Google Doc full text (via export) |

### Auth Flow

Four auth paths (priority order):
1. **Service account** — `GOOGLE_SERVICE_ACCOUNT_FILE` → `service_account.Credentials`
2. **OAuth2 refresh token** — `GOOGLE_CLIENT_ID` + `GOOGLE_CLIENT_SECRET` + `GOOGLE_REFRESH_TOKEN` → `Credentials(refresh_token=...)`
3. **Token JSON file** — `GOOGLE_TOKEN_FILE` → `Credentials.from_authorized_user_file()`
4. **Workload Identity Federation** — `GOOGLE_APPLICATION_CREDENTIALS` → ADC with OIDC token refresh

WIF flow: before each API call, `_refresh_oidc_token()` POSTs to Google's token endpoint using `GOOGLE_OAUTH_*` credentials to obtain a fresh `id_token`, writes it to `GOOGLE_WIF_TOKEN_PATH` (default `/var/run/gworkspace/oidc-token` on tmpfs), then `google.auth.default()` reads the WIF credential config which references that token file.

Setup: see `docs/GOOGLE_SETUP.md` for full guide (Option A: OAuth2, Option B: WIF).

All scopes are read-only: `gmail.readonly`, `drive.readonly`, `spreadsheets.readonly`, `documents.readonly`.

---

## Testing

```bash
# Load environment
set -a && source .env && set +a

# Run all tests
./tests/hello-agent.sh     # Text, legacy, auth
./tests/doc-agent.sh        # Document processing (PDF + CSV)
./tests/delegation.sh       # Cross-agent delegation + cost rollup
./tests/gworkspace-agent.sh # Google Workspace (+ conditional API tests)
```

---

## Key Design Decisions

| Decision | Rationale |
|---|---|
| Python stdlib only (core) | Zero dependencies for base agents, single-file deploy |
| Claude Agent SDK (optional) | Official skills handle XLSX/PDF natively; conditional import with fallback |
| Three Dockerfiles | `Dockerfile` (base, no deps); `Dockerfile.sdk` (Node.js + SDK); `Dockerfile.google` (google-api-python-client) |
| Synchronous processing | Simple mental model, adequate for current scale |
| In-memory task store | No persistence needed yet; agents are stateless workers |
| mtime-based hot-reload | Edit SOUL.md or config without restart |
| Shared secret auth | Simple, sufficient for internal swarm communication |
| Delegation depth limit (3) | Prevents infinite loops in circular peer configs |
| Cost tracking in every response | Operational visibility from day one |
| Claude Memory Tool (beta) | LLM manages its own memory files autonomously — no custom extraction logic |
| File-based memory storage | Simple, inspectable, survives restarts via Docker volume mounts |
| Single `subagent.py` runtime | All agents share the same code; behavior differs via config |
| Google tools as Claude tools | Claude decides what to fetch based on queries — no custom routing logic |
| Read-only Google scopes | Safety: agent can search and read but never modify Workspace data |
