# hello-agent — Environment & Tools

## APIs

- **Anthropic Messages API** — used for LLM responses (configured in `agent-config.json`)
- **A2A JSON-RPC** — agent-to-agent protocol endpoint at `POST /`
- **OpenClaw Registration** — self-registers with orchestrator on startup (if `OPENCLAW_TOKEN` set)

## Deployment

- Runs as a Docker container via `docker-compose.yml`
- Config mounted read-only from `agents/hello-agent/`
- Environment variables set in `.env` and `docker-compose.yml`
- Port: 8001

## Known Quirks

- First request after startup may be slow (cold LLM call)
- SOUL.md changes are picked up on next request (hot-reload via mtime check)
