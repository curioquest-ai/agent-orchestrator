# Hello World Sub-Agent

LLM-powered A2A-compliant (Agent-to-Agent protocol) sub-agent for OpenClaw orchestrator.
Uses the Anthropic Messages API (Claude) for responses. Stdlib-only Python — no dependencies.

## Agent Directory Structure

Each agent lives in `agents/<name>/` with a standardized set of files:

| File | Runtime? | Purpose |
|---|---|---|
| `SOUL.md` | **Yes** — loaded as system prompt | Agent persona, boundaries, communication style |
| `agent-config.json` | **Yes** — LLM params | Model, max_tokens, temperature, `system_prompt_file` pointer |
| `IDENTITY.md` | No | Metadata: name, description, version, emoji, A2A skill tags |
| `AGENTS.md` | No | Operating instructions for Claude Code sessions working on this agent |
| `USER.md` | No | User/operator context (name, timezone, preferences) |
| `TOOLS.md` | No | Environment notes: APIs, deployment quirks, local setup |
| `HEARTBEAT.md` | No | Periodic task checklist (empty = no heartbeat work) |
| `BOOTSTRAP.md` | No | First-run verification checklist |
| `MEMORY.md` | No | Curated operational memory index |

### SOUL.md as System Prompt

`SOUL.md` is the agent's personality file. At runtime, `subagent.py` reads the `system_prompt_file` field from `agent-config.json`, loads the referenced file (typically `SOUL.md`), and uses its content as the `system` parameter in Anthropic API calls. If the file can't be read, it falls back to the inline `system_prompt` string.

Both `agent-config.json` and `SOUL.md` support hot-reload — edits are picked up on the next request (mtime-based).

## Creating a New Agent

1. Copy the template directory:
   ```bash
   cp -r agents/_template agents/my-agent
   ```

2. Fill in the files — at minimum:
   - `SOUL.md` — define personality and boundaries
   - `agent-config.json` — set model and `system_prompt` fallback
   - `IDENTITY.md` — set name, description, skills

3. Add a service to `docker-compose.yml`:
   ```yaml
   my-agent:
     build: .
     ports:
       - "8002:8002"
     environment:
       PORT: "8002"
       AGENT_CONFIG: "/app/agent/agent-config.json"
       AGENT_ID: "my-agent"
       # ... other env vars
     volumes:
       - ./agents/my-agent:/app/agent:ro
   ```

4. Start it:
   ```bash
   docker compose up --build my-agent
   ```

## Configuration

### Environment Variables

| Variable | Required | Description |
|---|---|---|
| `ANTHROPIC_API_KEY` | **Yes** | Anthropic API key for Claude |
| `AGENT_CONFIG` | No | Path to config file (default: `agent-config.json`) |
| `ORCHESTRATOR_SECRET` | No | Shared secret for auth (default: `dev-secret`) |
| `OPENCLAW_URL` | No | OpenClaw orchestrator URL |
| `OPENCLAW_TOKEN` | No | Token for orchestrator registration |
| `AGENT_ID` | No | Agent identifier (default: `hello-agent`) |
| `AGENT_URL` | No | Public URL of this agent |

### `agent-config.json`

Controls LLM behavior. Edits are picked up automatically on the next request.

```json
{
  "model": "claude-opus-4-6",
  "max_tokens": 1024,
  "temperature": 1.0,
  "system_prompt_file": "SOUL.md",
  "system_prompt": "Fallback prompt if SOUL.md cannot be loaded."
}
```

| Field | Type | Description |
|---|---|---|
| `model` | string | Anthropic model ID |
| `max_tokens` | int | Max tokens in response |
| `temperature` | float\|null | Sampling temperature (omitted from API call if null) |
| `top_p` | float\|null | Nucleus sampling (omitted if null) |
| `top_k` | int\|null | Top-k sampling (omitted if null) |
| `system_prompt_file` | string | Path to system prompt file, relative to config dir |
| `system_prompt` | string | Inline fallback system prompt |

## Protocol

This agent implements the [A2A protocol](https://github.com/a2aproject/A2A) (JSON-RPC 2.0 over HTTP).

| Endpoint | Description |
|---|---|
| `GET /.well-known/agent-card.json` | Agent card discovery |
| `POST /` | A2A JSON-RPC 2.0 endpoint |
| `POST /task` | Legacy endpoint (bridges to A2A internally) |
| `GET /health` | Health check |

### Supported A2A Methods

- `sendMessage` — send a task message, get a Claude-generated response back
- `getTask` — retrieve a task by ID
- `cancelTask` — cancel a running task
- `listTasks` — list tasks with filtering and pagination

## Run Locally

```bash
ANTHROPIC_API_KEY=your-key AGENT_CONFIG=agents/hello-agent/agent-config.json python3 subagent.py
```

With registration enabled:

```bash
ANTHROPIC_API_KEY=your-key AGENT_CONFIG=agents/hello-agent/agent-config.json \
  OPENCLAW_URL=http://localhost:18789 OPENCLAW_TOKEN=my-token python3 subagent.py
```

## Run with Docker

```bash
# Add your ANTHROPIC_API_KEY to .env first
docker compose up --build
```

Agent config and SOUL.md are mounted read-only from `agents/hello-agent/` — edit them on the host and changes are picked up on the next request.

## Test

Agent card discovery:

```bash
curl http://localhost:8001/.well-known/agent-card.json
```

Send a message (A2A JSON-RPC):

```bash
curl -X POST http://localhost:8001/ \
  -H "Content-Type: application/json" \
  -H "X-Orchestrator-Secret: dev-secret" \
  -d '{
    "jsonrpc": "2.0",
    "id": "1",
    "method": "sendMessage",
    "params": {
      "message": {
        "role": "user",
        "parts": [{"text": "say hello"}]
      }
    }
  }'
```

Get a task by ID:

```bash
curl -X POST http://localhost:8001/ \
  -H "Content-Type: application/json" \
  -H "X-Orchestrator-Secret: dev-secret" \
  -d '{
    "jsonrpc": "2.0",
    "id": "2",
    "method": "getTask",
    "params": {"id": "<task-id-from-sendMessage>"}
  }'
```

Legacy endpoint (still works):

```bash
curl -X POST http://localhost:8001/task \
  -H "Content-Type: application/json" \
  -H "X-Orchestrator-Secret: dev-secret" \
  -d '{"task": "say hello", "context": "testing"}'
```
