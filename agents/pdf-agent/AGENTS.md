# pdf-agent — Claude Code Operating Instructions

## Session Startup

1. Read `SOUL.md` — understand the agent's conversion rules and boundaries
2. Read `IDENTITY.md` — know the agent's metadata and capabilities
3. Read `MEMORY.md` — check for operational notes from prior sessions
4. Read `agent-config.json` — understand current LLM settings

## File Reading Order

When making changes to this agent, always read files in this order:

1. `SOUL.md` (system prompt — most important)
2. `agent-config.json` (runtime config)
3. `IDENTITY.md` (metadata)
4. `TOOLS.md` (environment notes)
5. `MEMORY.md` (operational memory)

## Testing

Send a PDF via A2A JSON-RPC:

```bash
PDF_B64=$(base64 -w0 test.pdf)
curl -X POST http://localhost:8002/ \
  -H "Content-Type: application/json" \
  -H "X-Orchestrator-Secret: dev-secret" \
  -d "{\"jsonrpc\":\"2.0\",\"id\":\"1\",\"method\":\"sendMessage\",\"params\":{\"message\":{\"role\":\"user\",\"parts\":[{\"file\":{\"bytes\":\"$PDF_B64\",\"mime_type\":\"application/pdf\"}},{\"text\":\"Convert this PDF to markdown.\"}]}}}"
```

## Making Changes

- Always test after modifying `SOUL.md` or `agent-config.json` — these affect runtime behavior
- Keep `SOUL.md` focused and concise — it becomes the system prompt
- Update `MEMORY.md` with any operational learnings
- Update `IDENTITY.md` if skills or metadata change

## Red Lines

- Do not remove or empty `SOUL.md` without a fallback in `agent-config.json`
- Do not change the agent's model without testing
- Do not commit secrets to any file in this directory
