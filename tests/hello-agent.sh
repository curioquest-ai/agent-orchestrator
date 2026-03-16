#!/usr/bin/env bash
# Tests for hello-agent (port 8001)
# Prerequisites: docker compose up --build -d
set -euo pipefail

BASE_URL="${HELLO_AGENT_URL:-http://localhost:8001}"
SECRET="${ORCHESTRATOR_SECRET:-dev-secret}"
PASS=0
FAIL=0

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[1;33m'
NC='\033[0m'

pass() { PASS=$((PASS + 1)); echo -e "  ${GREEN}PASS${NC} $1"; }
fail() { FAIL=$((FAIL + 1)); echo -e "  ${RED}FAIL${NC} $1: $2"; }

a2a_call() {
    curl -s -X POST "$BASE_URL/" \
        -H "Content-Type: application/json" \
        -H "X-Orchestrator-Secret: $SECRET" \
        -d "$1"
}

echo -e "${YELLOW}=== hello-agent tests ===${NC}"
echo "Target: $BASE_URL"
echo ""

# --------------------------------------------------------------------------
# Test 1: Health check
# --------------------------------------------------------------------------
echo "Test 1: Health check"
RESP=$(curl -s "$BASE_URL/health")
if echo "$RESP" | jq -e '.ok == true' > /dev/null 2>&1; then
    pass "health returns ok=true"
else
    fail "health check" "$RESP"
fi

STATUS=$(echo "$RESP" | jq -r '.status // empty')
if [ "$STATUS" = "active" ]; then
    pass "health shows status=active"
else
    fail "health status" "expected 'active', got '$STATUS'"
fi

# --------------------------------------------------------------------------
# Test 2: Agent card
# --------------------------------------------------------------------------
echo "Test 2: Agent card"
RESP=$(curl -s "$BASE_URL/.well-known/agent-card.json")
NAME=$(echo "$RESP" | jq -r '.name // empty')
if [ -n "$NAME" ]; then
    pass "agent card has name: $NAME"
else
    fail "agent card" "missing name"
fi

CARD_STATUS=$(echo "$RESP" | jq -r '.status // empty')
if [ "$CARD_STATUS" = "active" ]; then
    pass "agent card status=active"
else
    fail "agent card status" "expected 'active', got '$CARD_STATUS'"
fi

# --------------------------------------------------------------------------
# Test 3: Text message (sendMessage)
# --------------------------------------------------------------------------
echo "Test 3: Text message"
RESP=$(a2a_call '{
    "jsonrpc": "2.0",
    "id": "test-text-1",
    "method": "sendMessage",
    "params": {
        "message": {
            "role": "user",
            "parts": [{"text": "Say hello in exactly 3 words."}]
        }
    }
}')

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    pass "sendMessage completed"
else
    fail "sendMessage state" "expected 'completed', got '$STATE'"
fi

# Check artifacts
ARTIFACT_TEXT=$(echo "$RESP" | jq -r '.result.artifacts[0].parts[0].text // empty')
if [ -n "$ARTIFACT_TEXT" ]; then
    pass "artifact has text response"
    echo "       Response: ${ARTIFACT_TEXT:0:80}..."
else
    fail "artifact" "missing text"
fi

# Check usage metadata
INPUT_TOK=$(echo "$RESP" | jq -r '.result.status.metadata.usage.input_tokens // empty')
if [ -n "$INPUT_TOK" ] && [ "$INPUT_TOK" != "null" ]; then
    OUTPUT_TOK=$(echo "$RESP" | jq -r '.result.status.metadata.usage.output_tokens')
    COST=$(echo "$RESP" | jq -r '.result.status.metadata.usage.estimated_cost_usd')
    MODEL=$(echo "$RESP" | jq -r '.result.status.metadata.usage.model')
    pass "usage metadata present (in=$INPUT_TOK out=$OUTPUT_TOK cost=\$$COST model=$MODEL)"
else
    fail "usage metadata" "missing input_tokens"
fi

# --------------------------------------------------------------------------
# Test 4: Legacy endpoint
# --------------------------------------------------------------------------
echo "Test 4: Legacy POST /task"
RESP=$(curl -s -X POST "$BASE_URL/task" \
    -H "Content-Type: application/json" \
    -H "X-Orchestrator-Secret: $SECRET" \
    -d '{"task": "Say hi", "context": "test"}')

LEGACY_OUTPUT=$(echo "$RESP" | jq -r '.output // empty')
if [ -n "$LEGACY_OUTPUT" ]; then
    pass "legacy endpoint returns output"
else
    fail "legacy endpoint" "$RESP"
fi

LEGACY_USAGE=$(echo "$RESP" | jq -r '.usage.input_tokens // empty')
if [ -n "$LEGACY_USAGE" ] && [ "$LEGACY_USAGE" != "null" ]; then
    pass "legacy endpoint includes usage"
else
    fail "legacy usage" "missing usage in legacy response"
fi

# --------------------------------------------------------------------------
# Test 5: Auth check
# --------------------------------------------------------------------------
echo "Test 5: Auth rejection"
RESP=$(curl -s -o /dev/null -w "%{http_code}" -X POST "$BASE_URL/" \
    -H "Content-Type: application/json" \
    -H "X-Orchestrator-Secret: wrong-secret" \
    -d '{"jsonrpc":"2.0","id":"1","method":"sendMessage","params":{"message":{"role":"user","parts":[{"text":"hi"}]}}}')

if [ "$RESP" = "401" ]; then
    pass "wrong secret returns 401"
else
    fail "auth check" "expected 401, got $RESP"
fi

# --------------------------------------------------------------------------
# Test 6: Memory persistence
# --------------------------------------------------------------------------
echo "Test 6: Memory persistence"
# Send message that should trigger memory save
RESP=$(a2a_call '{
    "jsonrpc": "2.0",
    "id": "test-memory-1",
    "method": "sendMessage",
    "params": {
        "message": {
            "role": "user",
            "parts": [{"text": "Please remember that my favorite color is blue. Save this to your memory."}]
        }
    }
}')

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    pass "memory save request completed"
else
    fail "memory save request" "expected 'completed', got '$STATE'"
fi

# Check that memory files were created on disk
sleep 1
if ls data/hello-agent/memories/* 2>/dev/null | head -1 > /dev/null; then
    MCOUNT=$(ls data/hello-agent/memories/ | wc -l)
    pass "memory file(s) created on disk ($MCOUNT file(s))"
else
    fail "memory files" "no files found in data/hello-agent/memories/"
fi

# Send follow-up to verify memory recall
RESP=$(a2a_call '{
    "jsonrpc": "2.0",
    "id": "test-memory-2",
    "method": "sendMessage",
    "params": {
        "message": {
            "role": "user",
            "parts": [{"text": "What is my favorite color? Check your memory."}]
        }
    }
}')

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    RECALL_TEXT=$(echo "$RESP" | jq -r '.result.artifacts[0].parts[0].text // empty' | tr '[:upper:]' '[:lower:]')
    if echo "$RECALL_TEXT" | grep -q "blue"; then
        pass "memory recall contains 'blue'"
    else
        fail "memory recall" "response does not mention 'blue': ${RECALL_TEXT:0:100}"
    fi
else
    fail "memory recall" "expected 'completed', got '$STATE'"
fi

# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------
echo ""
echo -e "${YELLOW}Results: ${GREEN}$PASS passed${NC}, ${RED}$FAIL failed${NC}"
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
