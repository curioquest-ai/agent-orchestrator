# doc-agent — Environment & Tools

## APIs

- **Anthropic Messages API** — used for LLM responses (configured in `agent-config.json`)
- **A2A JSON-RPC** — agent-to-agent protocol endpoint at `POST /`
- **Claude Agent SDK** — skills-based document processing (XLSX skill, PDF skill)

## PDF Support

- Claude's Messages API supports PDFs natively via base64 `document` content blocks
- Both scanned (OCR) and text-based PDFs are handled by the model directly
- No external OCR libraries needed
- API timeout is set to 120s (`api_timeout` in config) since scanned PDF OCR can take longer

## Deployment

- Runs as a Docker container via `docker-compose.yml` using `Dockerfile.sdk`
- Config mounted read-only from `agents/doc-agent/`
- Environment variables set in `.env` and `docker-compose.yml`
- Node.js available in container (required by Agent SDK)

## Known Quirks

- Very large PDFs (100+ pages) may exceed token limits — consider splitting
- Scanned documents with poor image quality may produce `[illegible]` markers
