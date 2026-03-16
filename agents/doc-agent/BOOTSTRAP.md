# First-Run Verification

Complete these checks after initial deployment, then clear this file.

- [ ] `ANTHROPIC_API_KEY` is set and valid
- [ ] `curl http://localhost:8002/health` returns `{"ok": true, "id": "doc-agent"}`
- [ ] `curl http://localhost:8002/.well-known/agent-card.json` returns agent card
- [ ] Send a test PDF via A2A JSON-RPC and receive markdown output
- [ ] Send a test CSV via A2A JSON-RPC and receive markdown table output
- [ ] Test text-only message (no file) — should respond normally
- [ ] Test file-only message (no text) — should use default "Process this document." instruction
- [ ] Verify orchestrator registration (if `OPENCLAW_TOKEN` is set)
