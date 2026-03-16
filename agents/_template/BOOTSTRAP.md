# First-Run Verification

Complete these checks after initial deployment, then clear this file.

- [ ] `ANTHROPIC_API_KEY` is set and valid
- [ ] `curl http://localhost:<PORT>/health` returns `{"ok": true}`
- [ ] `curl http://localhost:<PORT>/.well-known/agent-card.json` returns agent card
- [ ] Send a test message via A2A JSON-RPC and receive a response
- [ ] Verify orchestrator registration (if `OPENCLAW_TOKEN` is set)
