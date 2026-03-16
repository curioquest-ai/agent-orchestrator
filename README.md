# Hello World Sub-Agent

Minimal sub-agent that integrates with an OpenClaw orchestrator plugin.
Stdlib-only Python — no dependencies.

## Run locally

```bash
python3 subagent.py
```

With registration enabled:

```bash
OPENCLAW_URL=http://localhost:18789 OPENCLAW_TOKEN=my-token python3 subagent.py
```

## Run with Docker

```bash
docker compose up --build
```

## Test

Health check:

```bash
curl http://localhost:8001/health
```

Send a task:

```bash
curl -X POST http://localhost:8001/task \
  -H "Content-Type: application/json" \
  -H "X-Orchestrator-Secret: dev-secret" \
  -d '{"task": "say hello", "context": "testing"}'
```
