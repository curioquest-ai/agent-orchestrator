# gworkspace-agent — Environment & Tools

## APIs

- **Anthropic Messages API** — used for LLM responses (configured in `agent-config.json`)
- **A2A JSON-RPC** — agent-to-agent protocol endpoint at `POST /`
- **Google Gmail API** — read-only access to search and read emails
- **Google Drive API** — read-only access to search and read files
- **Google Sheets API** — read-only access to spreadsheet data
- **Google Docs API** — read-only access to document content (via Drive export)

## Authentication

Google API access requires one of:
1. Service account JSON file (`GOOGLE_SERVICE_ACCOUNT_FILE`)
2. OAuth2 refresh token (`GOOGLE_CLIENT_ID` + `GOOGLE_CLIENT_SECRET` + `GOOGLE_REFRESH_TOKEN`)
3. Token JSON file (`GOOGLE_TOKEN_FILE`)

Setup: `python scripts/google-auth-setup.py --client-secrets /path/to/client_secrets.json`

## Deployment

- Runs as a Docker container via `docker-compose.yml`
- Config mounted read-only from `agents/gworkspace-agent/`
- Environment variables set in `.env` and `docker-compose.yml`
- Uses `Dockerfile.google` (python:3.12-slim + google-api-python-client)

## Known Quirks

- Google API calls add latency (api_timeout set to 60s)
- Large responses are truncated at ~30K characters
- Rate limits from Google API return friendly error messages
