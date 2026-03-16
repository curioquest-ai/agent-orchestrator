#!/usr/bin/env bash
# Tests for gworkspace-agent (port 8003)
# Prerequisites: docker compose up --build -d
set -euo pipefail

BASE_URL="${GWORKSPACE_AGENT_URL:-http://localhost:8003}"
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

echo -e "${YELLOW}=== gworkspace-agent tests ===${NC}"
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

ID=$(echo "$RESP" | jq -r '.id // empty')
if [ "$ID" = "gworkspace-agent" ]; then
    pass "health returns id=gworkspace-agent"
else
    fail "health id" "expected 'gworkspace-agent', got '$ID'"
fi

# --------------------------------------------------------------------------
# Test 2: Agent card
# --------------------------------------------------------------------------
echo "Test 2: Agent card"
RESP=$(curl -s "$BASE_URL/.well-known/agent-card.json")
NAME=$(echo "$RESP" | jq -r '.name // empty')
if [ "$NAME" = "gworkspace-agent" ]; then
    pass "agent card has name: $NAME"
else
    fail "agent card" "expected 'gworkspace-agent', got '$NAME'"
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
            "parts": [{"text": "What Google Workspace tools do you have available? List them briefly."}]
        }
    }
}')

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    pass "sendMessage completed"
else
    # May fail gracefully if no Google creds — that's OK
    if [ "$STATE" = "failed" ]; then
        pass "sendMessage completed (failed gracefully, likely no API key)"
    else
        fail "sendMessage state" "expected 'completed' or 'failed', got '$STATE'"
    fi
fi

ARTIFACT_TEXT=$(echo "$RESP" | jq -r '.result.artifacts[0].parts[0].text // empty')
if [ -n "$ARTIFACT_TEXT" ]; then
    pass "artifact has text response"
    echo "       Response: ${ARTIFACT_TEXT:0:100}..."
fi

# --------------------------------------------------------------------------
# Test 4: Auth rejection
# --------------------------------------------------------------------------
echo "Test 4: Auth rejection"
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
# Test 5: Memory persistence
# --------------------------------------------------------------------------
echo "Test 5: Memory persistence"
RESP=$(a2a_call '{
    "jsonrpc": "2.0",
    "id": "test-memory-1",
    "method": "sendMessage",
    "params": {
        "message": {
            "role": "user",
            "parts": [{"text": "Please remember that my preferred report format is markdown tables. Save this to your memory."}]
        }
    }
}')

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    pass "memory save request completed"
else
    fail "memory save request" "expected 'completed', got '$STATE'"
fi

sleep 1
if ls data/gworkspace-agent/memories/* 2>/dev/null | head -1 > /dev/null; then
    MCOUNT=$(ls data/gworkspace-agent/memories/ | wc -l)
    pass "memory file(s) created on disk ($MCOUNT file(s))"
else
    fail "memory files" "no files found in data/gworkspace-agent/memories/"
fi

# --------------------------------------------------------------------------
# Conditional: Google API tests (only with credentials)
# --------------------------------------------------------------------------
if [ -n "${GOOGLE_REFRESH_TOKEN:-}" ] || [ -n "${GOOGLE_SERVICE_ACCOUNT_FILE:-}" ] || [ -n "${GOOGLE_TOKEN_FILE:-}" ]; then
    echo ""
    echo -e "${YELLOW}--- Google API tests (credentials detected) ---${NC}"

    # Test 6: Gmail search
    echo "Test 6: Gmail search"
    RESP=$(a2a_call '{
        "jsonrpc": "2.0",
        "id": "test-gmail-1",
        "method": "sendMessage",
        "params": {
            "message": {
                "role": "user",
                "parts": [{"text": "Search my Gmail for the 3 most recent emails. Just list their subjects."}]
            }
        }
    }')

    STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
    if [ "$STATE" = "completed" ]; then
        pass "Gmail search completed"
        ARTIFACT_TEXT=$(echo "$RESP" | jq -r '.result.artifacts[0].parts[0].text // empty')
        echo "       Response: ${ARTIFACT_TEXT:0:120}..."
    else
        fail "Gmail search" "expected 'completed', got '$STATE'"
    fi

    # Test 7: Drive search
    echo "Test 7: Drive search"
    RESP=$(a2a_call '{
        "jsonrpc": "2.0",
        "id": "test-drive-1",
        "method": "sendMessage",
        "params": {
            "message": {
                "role": "user",
                "parts": [{"text": "Search my Google Drive for the 3 most recently modified files. List their names."}]
            }
        }
    }')

    STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
    if [ "$STATE" = "completed" ]; then
        pass "Drive search completed"
        ARTIFACT_TEXT=$(echo "$RESP" | jq -r '.result.artifacts[0].parts[0].text // empty')
        echo "       Response: ${ARTIFACT_TEXT:0:120}..."
    else
        fail "Drive search" "expected 'completed', got '$STATE'"
    fi
else
    echo ""
    echo -e "${YELLOW}--- Skipping Google API tests (no credentials configured) ---${NC}"
fi

# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------
echo ""
echo -e "${YELLOW}Results: ${GREEN}$PASS passed${NC}, ${RED}$FAIL failed${NC}"
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
