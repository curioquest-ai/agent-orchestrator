# pdf-agent — Environment & Tools

## APIs

- **Anthropic Messages API** — used for LLM responses (configured in `agent-config.json`)
- **A2A JSON-RPC** — agent-to-agent protocol endpoint at `POST /`

## PDF Support

- Claude's Messages API supports PDFs natively via base64 `document` content blocks
- Both scanned (OCR) and text-based PDFs are handled by the model directly
- No external OCR libraries needed — stays stdlib-only
- API timeout is set to 120s (`api_timeout` in config) since scanned PDF OCR can take longer

## Deployment

- Runs as a Docker container via `docker-compose.yml` on port 8002
- Config mounted read-only from `agents/pdf-agent/`
- Environment variables set in `.env` and `docker-compose.yml`

## Known Quirks

- Very large PDFs (100+ pages) may exceed token limits — consider splitting
- Scanned documents with poor image quality may produce `[illegible]` markers
