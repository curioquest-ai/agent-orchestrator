#!/usr/bin/env bash
# Tests for pdf-agent (port 8002)
# Prerequisites: docker compose up --build -d
set -euo pipefail

BASE_URL="${PDF_AGENT_URL:-http://localhost:8002}"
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

# Generate a minimal valid PDF with "Hello World" text
create_test_pdf() {
    cat > /tmp/test-agent.pdf << 'PDFEOF'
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

echo -e "${YELLOW}=== pdf-agent tests ===${NC}"
echo "Target: $BASE_URL"
echo ""

# Create test PDF and encode
create_test_pdf
PDF_B64=$(base64 -w0 /tmp/test-agent.pdf 2>/dev/null || base64 /tmp/test-agent.pdf | tr -d '\n')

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
if [ "$ID" = "pdf-agent" ]; then
    pass "health shows id=pdf-agent"
else
    fail "health id" "expected 'pdf-agent', got '$ID'"
fi

# --------------------------------------------------------------------------
# Test 2: Agent card
# --------------------------------------------------------------------------
echo "Test 2: Agent card"
RESP=$(curl -s "$BASE_URL/.well-known/agent-card.json")
NAME=$(echo "$RESP" | jq -r '.name // empty')
if [ "$NAME" = "pdf-agent" ]; then
    pass "agent card name=pdf-agent"
else
    fail "agent card" "expected name 'pdf-agent', got '$NAME'"
fi

# --------------------------------------------------------------------------
# Test 3: PDF with text instruction
# --------------------------------------------------------------------------
echo "Test 3: PDF with text instruction"
RESP=$(a2a_call "{
    \"jsonrpc\": \"2.0\",
    \"id\": \"pdf-test-1\",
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
    pass "PDF conversion completed"
else
    fail "PDF conversion" "state=$STATE, error=$(echo "$RESP" | jq -r '.result.status.message.parts[0].text // .error.message // "unknown"')"
fi

ARTIFACT_TEXT=$(echo "$RESP" | jq -r '.result.artifacts[0].parts[0].text // empty')
if [ -n "$ARTIFACT_TEXT" ]; then
    pass "artifact has markdown output"
    # Show first 200 chars of markdown
    echo "       Output preview: ${ARTIFACT_TEXT:0:200}..."
else
    fail "artifact" "missing text output"
fi

# Check usage metadata
INPUT_TOK=$(echo "$RESP" | jq -r '.result.status.metadata.usage.input_tokens // empty')
if [ -n "$INPUT_TOK" ] && [ "$INPUT_TOK" != "null" ]; then
    OUTPUT_TOK=$(echo "$RESP" | jq -r '.result.status.metadata.usage.output_tokens')
    COST=$(echo "$RESP" | jq -r '.result.status.metadata.usage.estimated_cost_usd')
    MODEL=$(echo "$RESP" | jq -r '.result.status.metadata.usage.model')
    pass "usage: in=$INPUT_TOK out=$OUTPUT_TOK cost=\$$COST model=$MODEL"
else
    fail "usage metadata" "missing"
fi

# --------------------------------------------------------------------------
# Test 4: PDF file-only (no text part)
# --------------------------------------------------------------------------
echo "Test 4: PDF file-only (no text part)"
RESP=$(a2a_call "{
    \"jsonrpc\": \"2.0\",
    \"id\": \"pdf-test-2\",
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
if [ "$STATE" = "completed" ]; then
    pass "file-only PDF conversion completed (default prompt used)"
else
    fail "file-only" "state=$STATE"
fi

# --------------------------------------------------------------------------
# Test 5: Text-only message (no PDF)
# --------------------------------------------------------------------------
echo "Test 5: Text-only message"
RESP=$(a2a_call '{
    "jsonrpc": "2.0",
    "id": "pdf-test-3",
    "method": "sendMessage",
    "params": {
        "message": {
            "role": "user",
            "parts": [{"text": "What file formats can you convert?"}]
        }
    }
}')

STATE=$(echo "$RESP" | jq -r '.result.status.state // empty')
if [ "$STATE" = "completed" ]; then
    pass "text-only message handled"
else
    fail "text-only" "state=$STATE"
fi

# --------------------------------------------------------------------------
# Test 6: getTask retrieval
# --------------------------------------------------------------------------
echo "Test 6: getTask retrieval"
TASK_ID=$(echo "$RESP" | jq -r '.result.id // empty')
if [ -n "$TASK_ID" ]; then
    RESP2=$(a2a_call "{
        \"jsonrpc\": \"2.0\",
        \"id\": \"get-task-1\",
        \"method\": \"getTask\",
        \"params\": {\"id\": \"$TASK_ID\"}
    }")
    RETRIEVED_STATE=$(echo "$RESP2" | jq -r '.result.status.state // empty')
    if [ "$RETRIEVED_STATE" = "completed" ]; then
        pass "getTask returns stored task"
    else
        fail "getTask" "state=$RETRIEVED_STATE"
    fi
else
    fail "getTask" "no task_id from previous test"
fi

# --------------------------------------------------------------------------
# Cleanup
# --------------------------------------------------------------------------
rm -f /tmp/test-agent.pdf

# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------
echo ""
echo -e "${YELLOW}Results: ${GREEN}$PASS passed${NC}, ${RED}$FAIL failed${NC}"
[ "$FAIL" -eq 0 ] && exit 0 || exit 1
