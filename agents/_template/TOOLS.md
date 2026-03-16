# {{AGENT_NAME}} — Environment & Tools

## APIs

- **Anthropic Messages API** — used for LLM responses (configured in `agent-config.json`)
- **A2A JSON-RPC** — agent-to-agent protocol endpoint at `POST /`

## Deployment

- Runs as a Docker container via `docker-compose.yml`
- Config mounted read-only from `agents/{{AGENT_NAME}}/`
- Environment variables set in `.env` and `docker-compose.yml`

## Known Quirks

<!-- Document any environment-specific issues or workarounds here -->
