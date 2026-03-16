# First-Run Verification

Complete these checks after initial deployment, then clear this file.

- [ ] `ANTHROPIC_API_KEY` is set and valid
- [ ] Google credentials configured (one of: service account, OAuth2 refresh token, token file)
- [ ] `curl http://localhost:8003/health` returns `{"ok": true}`
- [ ] `curl http://localhost:8003/.well-known/agent-card.json` returns agent card
- [ ] Send a test message via A2A JSON-RPC and receive a response
- [ ] Test Gmail search (requires valid Google credentials)
- [ ] Test Drive search (requires valid Google credentials)
- [ ] Verify orchestrator registration (if `OPENCLAW_TOKEN` is set)
