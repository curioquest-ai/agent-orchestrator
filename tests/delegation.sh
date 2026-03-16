#!/usr/bin/env bash
# Tests for agent-to-agent delegation: hello-agent → pdf-agent
# Prerequisites: docker compose up --build -d (both agents running)
set -euo pipefail

HELLO_URL="${HELLO_AGENT_URL:-http://localhost:8001}"
PDF_URL="${PDF_AGENT_URL:-http://localhost:8002}"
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
    local url=$1
    local payload=$2
    curl -s -X POST "$url/" \
        -H "Content-Type: application/json" \
        -H "X-Orchestrator-Secret: $SECRET" \
        -d "$payload"
}

# Generate a minimal valid PDF with "Hello World" text
create_test_pdf() {
    cat > /tmp/test-delegation.pdf << 'PDFEOF'
%PDF-1.0
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Contents 4 0 R/Resources<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>endobj
4 0 obj<</Length 44>>stream
BT /F1 24 Tf 100 700 Td (Hello World) Tj ET
endstream
endobj
xref
0 5
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
0000000309 00000 n
trailer<</Size 5/Root 1 0 R>>
startxref
406
%%EOF
PDFEOF
}

echo -e "${YELLOW}=== delegation tests (hello-agent → pdf-agent) ===${NC}"
echo "Hello-agent: $HELLO_URL"
echo "PDF-agent:   $PDF_URL"
echo ""

# Verify both agents are up
echo "Pre-check: Both agents healthy"
H1=$(curl -s "$HELLO_URL/health" | jq -r '.ok // empty')
H2=$(curl -s "$PDF_URL/health" | jq -r '.ok // empty')
if [ "$H1" = "true" ] && [ "$H2" = "true" ]; then
    pass "both agents healthy"
else
    fail "pre-check" "hello=$H1 pdf=$H2"
    echo "  Cannot run delegation tests without both agents. Exiting."
    exit 1
fi

# Create test PDF and encode
create_test_pdf
PDF_B64=$(base64 -w0 /tmp/test-delegation.pdf 2>/dev/null || base64 /tmp/test-delegation.pdf | tr -d '\n')

# --------------------------------------------------------------------------
# Test 1: PDF sent to hello-agent gets delegated to pdf-agent
# --------------------------------------------------------------------------
echo "Test 1: PDF delegation (hello-agent → pdf-agent)"
RESP=$(a2a_call "$HELLO_URL" "{
    \"jsonrpc\": \"2.0\",
    \"id\": \"deleg-test-1\",
    \"method\": \"sendMessage\",
    \"params\": {
        \"message\": {
            \"role\": \"user\",
            \"parts\": [
                {\"text\": \"Convert this PDF to markdown.\"},
                {\"file\": {\"bytes\": \"$PDF_B64\", \"mime_type\": \"application/pdf\"}}
            ]
        }
    }
}")

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    pass "delegation completed successfully"
else
    fail "delegation" "state=$STATE, error=$(echo "$RESP" | jq -r '.result.status.message.parts[0].text // .error.message // "unknown"')"
    echo "  Full response: $RESP"
fi

# Check delegation chain
CHAIN=$(echo "$RESP" | jq -r '.result.status.metadata.usage.delegation_chain // empty')
if echo "$CHAIN" | jq -e '.[0] == "hello-agent" and .[1] == "pdf-agent"' > /dev/null 2>&1; then
    pass "delegation_chain: [hello-agent, pdf-agent]"
else
    fail "delegation_chain" "got: $CHAIN"
fi

# Check delegated_to
DELEGATED=$(echo "$RESP" | jq -r '.result.status.metadata.usage.delegated_to // empty')
if [ "$DELEGATED" = "pdf-agent" ]; then
    pass "delegated_to=pdf-agent"
else
    fail "delegated_to" "expected 'pdf-agent', got '$DELEGATED'"
fi

# Check total cost rollup
TOTAL_COST=$(echo "$RESP" | jq -r '.result.status.metadata.usage.total_estimated_cost_usd // empty')
if [ -n "$TOTAL_COST" ] && [ "$TOTAL_COST" != "null" ]; then
    pass "total_estimated_cost_usd=$TOTAL_COST"
else
    fail "cost rollup" "missing total_estimated_cost_usd"
fi

# Check delegated_usage has token counts
DELEG_INPUT=$(echo "$RESP" | jq -r '.result.status.metadata.usage.delegated_usage.input_tokens // empty')
if [ -n "$DELEG_INPUT" ] && [ "$DELEG_INPUT" != "null" ]; then
    DELEG_OUTPUT=$(echo "$RESP" | jq -r '.result.status.metadata.usage.delegated_usage.output_tokens')
    pass "delegated_usage: in=$DELEG_INPUT out=$DELEG_OUTPUT"
else
    fail "delegated_usage" "missing token counts"
fi

# Check markdown output in artifacts
ARTIFACT_TEXT=$(echo "$RESP" | jq -r '.result.artifacts[0].parts[0].text // empty')
if [ -n "$ARTIFACT_TEXT" ]; then
    pass "markdown output in artifacts"
    echo "       Preview: ${ARTIFACT_TEXT:0:200}..."
else
    fail "artifacts" "missing markdown output"
fi

# --------------------------------------------------------------------------
# Test 2: Text-only to hello-agent (no delegation)
# --------------------------------------------------------------------------
echo "Test 2: Text-only to hello-agent (should NOT delegate)"
RESP=$(a2a_call "$HELLO_URL" '{
    "jsonrpc": "2.0",
    "id": "deleg-test-2",
    "method": "sendMessage",
    "params": {
        "message": {
            "role": "user",
            "parts": [{"text": "Say hello."}]
        }
    }
}')

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    pass "text-only completes without delegation"
fi

# Should have direct usage, not delegation metadata
DELEGATED=$(echo "$RESP" | jq -r '.result.status.metadata.usage.delegated_to // empty')
if [ -z "$DELEGATED" ]; then
    pass "no delegation for text-only messages"
else
    fail "delegation leak" "text-only message was delegated to $DELEGATED"
fi

MODEL=$(echo "$RESP" | jq -r '.result.status.metadata.usage.model // empty')
if [ -n "$MODEL" ]; then
    pass "direct usage metadata present (model=$MODEL)"
else
    fail "direct usage" "missing model in usage metadata"
fi

# --------------------------------------------------------------------------
# Test 3: On/off toggle — disable pdf-agent, delegation should fail gracefully
# --------------------------------------------------------------------------
echo "Test 3: Delegation with disabled pdf-agent"

# Find the pdf-agent config path (works for both Docker and local)
PDF_CONFIG="${PDF_AGENT_CONFIG:-agents/pdf-agent/agent-config.json}"
if [ -f "$PDF_CONFIG" ]; then
    # Save original and disable
    cp "$PDF_CONFIG" /tmp/pdf-agent-config-backup.json
    jq '. + {"enabled": false}' /tmp/pdf-agent-config-backup.json > "$PDF_CONFIG"

    # Wait a moment for config hot-reload
    sleep 1

    # Verify pdf-agent reports disabled
    PDF_STATUS=$(curl -s "$PDF_URL/health" | jq -r '.status // empty')
    if [ "$PDF_STATUS" = "disabled" ]; then
        pass "pdf-agent health reports disabled"
    else
        fail "disable toggle" "health status=$PDF_STATUS"
    fi

    # Send PDF to hello-agent — delegation should fail gracefully
    RESP=$(a2a_call "$HELLO_URL" "{
        \"jsonrpc\": \"2.0\",
        \"id\": \"deleg-test-3\",
        \"method\": \"sendMessage\",
        \"params\": {
            \"message\": {
                \"role\": \"user\",
                \"parts\": [
                    {\"file\": {\"bytes\": \"$PDF_B64\", \"mime_type\": \"application/pdf\"}}
                ]
            }
        }
    }")

    STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
    if [ "$STATE" = "failed" ]; then
        pass "delegation fails gracefully when peer is disabled"
    else
        fail "disabled delegation" "expected 'failed', got '$STATE'"
    fi

    # Restore config
    cp /tmp/pdf-agent-config-backup.json "$PDF_CONFIG"
    rm -f /tmp/pdf-agent-config-backup.json
    sleep 1

    # Verify restored
    PDF_STATUS=$(curl -s "$PDF_URL/health" | jq -r '.status // empty')
    if [ "$PDF_STATUS" = "active" ]; then
        pass "pdf-agent re-enabled successfully"
    else
        fail "re-enable" "status=$PDF_STATUS"
    fi
else
    echo -e "  ${YELLOW}SKIP${NC} on/off test (config file not found at $PDF_CONFIG)"
fi

# --------------------------------------------------------------------------
# Cleanup
# --------------------------------------------------------------------------
rm -f /tmp/test-delegation.pdf

# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------
echo ""
echo -e "${YELLOW}Results: ${GREEN}$PASS passed${NC}, ${RED}$FAIL failed${NC}"
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
