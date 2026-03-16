"""Google Workspace tools for Claude sub-agents.

Exposes Gmail, Drive, Docs, and Sheets as Claude tool definitions.
Conditionally imported by subagent.py — only active when Google
credentials are configured via environment variables.
"""

import base64
import json
import os
import time
import urllib.request
import urllib.parse

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/documents.readonly",
]

_MAX_RESPONSE_CHARS = 30_000

_oidc_token_refreshed_at = 0.0
_OIDC_REFRESH_INTERVAL = 45 * 60  # 45 minutes


def _refresh_oidc_token():
    """Refresh OIDC id_token for WIF and write to token file.

    Uses GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET,
    GOOGLE_OAUTH_REFRESH_TOKEN to obtain a fresh id_token.
    Writes it to the path specified by GOOGLE_WIF_TOKEN_PATH.
    Skips refresh if the token was refreshed less than 45 minutes ago.
    """
    global _oidc_token_refreshed_at
    if time.monotonic() - _oidc_token_refreshed_at < _OIDC_REFRESH_INTERVAL:
        return  # still fresh

    client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "")
    client_secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "")
    refresh_token = os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN", "")
    token_path = os.environ.get(
        "GOOGLE_WIF_TOKEN_PATH", "/var/run/gworkspace/oidc-token"
    )

    if not (client_id and client_secret and refresh_token):
        raise RuntimeError(
            "WIF OIDC refresh requires GOOGLE_OAUTH_CLIENT_ID, "
            "GOOGLE_OAUTH_CLIENT_SECRET, and GOOGLE_OAUTH_REFRESH_TOKEN"
        )

    data = urllib.parse.urlencode({
        "grant_type": "refresh_token",
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
    }).encode()

    req = urllib.request.Request(
        "https://oauth2.googleapis.com/token",
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read())

    id_token = body.get("id_token")
    if not id_token:
        raise RuntimeError("No id_token in token response (check OAuth client type)")

    os.makedirs(os.path.dirname(token_path), exist_ok=True)
    with open(token_path, "w") as f:
        f.write(id_token)

    _oidc_token_refreshed_at = time.monotonic()


def _get_credentials():
    """Build Google credentials from environment variables.

    Priority:
    1. Service account JSON file (GOOGLE_SERVICE_ACCOUNT_FILE)
    2. OAuth2 refresh token (GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET + GOOGLE_REFRESH_TOKEN)
    3. Token JSON file (GOOGLE_TOKEN_FILE)
    4. Workload Identity Federation (GOOGLE_APPLICATION_CREDENTIALS)
    """
    from google.oauth2 import credentials as oauth2_creds
    from google.oauth2 import service_account

    # 1. Service account
    sa_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
    if sa_file and os.path.isfile(sa_file):
        return service_account.Credentials.from_service_account_file(
            sa_file, scopes=_SCOPES
        )

    # 2. OAuth2 refresh token
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "")
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "")
    refresh_token = os.environ.get("GOOGLE_REFRESH_TOKEN", "")
    if client_id and client_secret and refresh_token:
        return oauth2_creds.Credentials(
            token=None,
            refresh_token=refresh_token,
            client_id=client_id,
            client_secret=client_secret,
            token_uri="https://oauth2.googleapis.com/token",
            scopes=_SCOPES,
        )

    # 3. Token JSON file
    token_file = os.environ.get("GOOGLE_TOKEN_FILE")
    if token_file and os.path.isfile(token_file):
        return oauth2_creds.Credentials.from_authorized_user_file(
            token_file, scopes=_SCOPES
        )

    # 4. Workload Identity Federation / ADC
    adc_config = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if adc_config:
        # Refresh OIDC token only if WIF OAuth vars are configured
        if (os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
                and os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
                and os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN")):
            _refresh_oidc_token()
        import google.auth
        creds, _ = google.auth.default(scopes=_SCOPES)
        return creds

    return None


def google_tools_available() -> bool:
    """Check if Google credentials are configured (not necessarily valid)."""
    if os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE"):
        return True
    if (os.environ.get("GOOGLE_CLIENT_ID")
            and os.environ.get("GOOGLE_CLIENT_SECRET")
            and os.environ.get("GOOGLE_REFRESH_TOKEN")):
        return True
    if os.environ.get("GOOGLE_TOKEN_FILE"):
        return True
    if os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
        return True
    return False


def _build_service(api: str, version: str):
    """Build a Google API service client."""
    from googleapiclient.discovery import build

    creds = _get_credentials()
    if creds is None:
        raise RuntimeError("Google credentials not configured")
    return build(api, version, credentials=creds)


def _truncate(text: str, limit: int = _MAX_RESPONSE_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n[Truncated — {len(text)} chars total, showing first {limit}]"


# ---------------------------------------------------------------------------
# Tool definitions (Claude API format)
# ---------------------------------------------------------------------------

GOOGLE_TOOLS = [
    {
        "name": "gmail_search",
        "description": "Search Gmail emails using Gmail query syntax (e.g. 'from:alice subject:invoice after:2024/01/01'). Returns message IDs with subject, from, date headers.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Gmail search query (same syntax as Gmail search bar)",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of results to return (default 10, max 50)",
                    "default": 10,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "gmail_read",
        "description": "Read the full content of a Gmail message by its ID. Returns headers and decoded body text.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message_id": {
                    "type": "string",
                    "description": "Gmail message ID (from gmail_search results)",
                },
            },
            "required": ["message_id"],
        },
    },
    {
        "name": "drive_search",
        "description": "Search Google Drive files by name or content. Returns file ID, name, type, and last modified time.",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Drive search query (e.g. \"name contains 'budget'\" or \"mimeType='application/vnd.google-apps.spreadsheet'\")",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Maximum number of results to return (default 10, max 50)",
                    "default": 10,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "drive_read",
        "description": "Read the text content of a Google Drive file. Google Docs/Sheets/Slides are exported as plain text. Other files are downloaded and decoded as UTF-8.",
        "input_schema": {
            "type": "object",
            "properties": {
                "file_id": {
                    "type": "string",
                    "description": "Google Drive file ID (from drive_search results)",
                },
            },
            "required": ["file_id"],
        },
    },
    {
        "name": "sheets_read",
        "description": "Read data from a Google Spreadsheet. Returns the data formatted as a markdown table.",
        "input_schema": {
            "type": "object",
            "properties": {
                "spreadsheet_id": {
                    "type": "string",
                    "description": "Google Spreadsheet ID (from the URL or drive_search)",
                },
                "range": {
                    "type": "string",
                    "description": "A1 notation range (e.g. 'Sheet1!A1:D10' or 'A:Z')",
                    "default": "A:Z",
                },
            },
            "required": ["spreadsheet_id"],
        },
    },
    {
        "name": "docs_read",
        "description": "Read the full text content of a Google Doc by its document ID.",
        "input_schema": {
            "type": "object",
            "properties": {
                "document_id": {
                    "type": "string",
                    "description": "Google Doc ID (from the URL or drive_search)",
                },
            },
            "required": ["document_id"],
        },
    },
]

GOOGLE_TOOL_NAMES = {t["name"] for t in GOOGLE_TOOLS}


# ---------------------------------------------------------------------------
# Handler functions
# ---------------------------------------------------------------------------

def _handle_gmail_search(tool_input: dict) -> str:
    query = tool_input.get("query", "")
    max_results = min(tool_input.get("max_results", 10), 50)

    service = _build_service("gmail", "v1")
    resp = service.users().messages().list(
        userId="me", q=query, maxResults=max_results
    ).execute()

    messages = resp.get("messages", [])
    if not messages:
        return f"No emails found for query: {query}"

    # Batch-fetch metadata for each message
    lines = [f"Found {len(messages)} email(s) for query: {query}\n"]
    for msg in messages:
        detail = service.users().messages().get(
            userId="me", id=msg["id"], format="metadata",
            metadataHeaders=["Subject", "From", "Date"],
        ).execute()

        headers = {h["name"]: h["value"] for h in detail.get("payload", {}).get("headers", [])}
        subject = headers.get("Subject", "(no subject)")
        sender = headers.get("From", "(unknown)")
        date = headers.get("Date", "")
        snippet = detail.get("snippet", "")

        lines.append(f"- **ID**: `{msg['id']}`")
        lines.append(f"  **From**: {sender}")
        lines.append(f"  **Subject**: {subject}")
        lines.append(f"  **Date**: {date}")
        if snippet:
            lines.append(f"  **Preview**: {snippet[:150]}")
        lines.append("")

    return _truncate("\n".join(lines))


def _handle_gmail_read(tool_input: dict) -> str:
    message_id = tool_input.get("message_id", "")
    if not message_id:
        return "Error: message_id is required"

    service = _build_service("gmail", "v1")
    msg = service.users().messages().get(
        userId="me", id=message_id, format="full"
    ).execute()

    headers = {h["name"]: h["value"] for h in msg.get("payload", {}).get("headers", [])}
    subject = headers.get("Subject", "(no subject)")
    sender = headers.get("From", "(unknown)")
    to = headers.get("To", "")
    date = headers.get("Date", "")

    # Decode body
    body_text = _extract_email_body(msg.get("payload", {}))

    lines = [
        f"**From**: {sender}",
        f"**To**: {to}",
        f"**Date**: {date}",
        f"**Subject**: {subject}",
        "",
        "---",
        "",
        body_text or "(empty body)",
    ]
    return _truncate("\n".join(lines))


def _decode_part(part: dict) -> str | None:
    """Decode a MIME part's base64 body data, or None if empty."""
    data = part.get("body", {}).get("data", "")
    if data:
        return base64.urlsafe_b64decode(data).decode("utf-8", errors="replace")
    return None


def _extract_email_body(payload: dict) -> str:
    """Recursively extract plain text body from Gmail message payload."""
    if payload.get("mimeType") == "text/plain":
        return _decode_part(payload) or ""

    parts = payload.get("parts", [])

    for mime in ("text/plain", "text/html"):
        for part in parts:
            if part.get("mimeType") == mime:
                text = _decode_part(part)
                if text:
                    return text

    for part in parts:
        result = _extract_email_body(part)
        if result:
            return result

    return ""


def _handle_drive_search(tool_input: dict) -> str:
    query = tool_input.get("query", "")
    max_results = min(tool_input.get("max_results", 10), 50)

    service = _build_service("drive", "v3")
    resp = service.files().list(
        q=query,
        pageSize=max_results,
        fields="files(id, name, mimeType, modifiedTime, size)",
        orderBy="modifiedTime desc",
    ).execute()

    files = resp.get("files", [])
    if not files:
        return f"No files found for query: {query}"

    lines = [f"Found {len(files)} file(s):\n"]
    for f in files:
        lines.append(f"- **ID**: `{f['id']}`")
        lines.append(f"  **Name**: {f['name']}")
        lines.append(f"  **Type**: {f['mimeType']}")
        lines.append(f"  **Modified**: {f.get('modifiedTime', 'unknown')}")
        if f.get("size"):
            lines.append(f"  **Size**: {f['size']} bytes")
        lines.append("")

    return _truncate("\n".join(lines))


def _handle_drive_read(tool_input: dict) -> str:
    file_id = tool_input.get("file_id", "")
    if not file_id:
        return "Error: file_id is required"

    service = _build_service("drive", "v3")

    # Get file metadata to determine type
    meta = service.files().get(fileId=file_id, fields="mimeType, name").execute()
    mime = meta.get("mimeType", "")
    name = meta.get("name", "unknown")

    # Google Workspace types — export as plain text
    export_types = {
        "application/vnd.google-apps.document",
        "application/vnd.google-apps.spreadsheet",
        "application/vnd.google-apps.presentation",
    }

    if mime in export_types:
        content = service.files().export(
            fileId=file_id, mimeType="text/plain"
        ).execute()
        if isinstance(content, bytes):
            content = content.decode("utf-8", errors="replace")
        return _truncate(f"**{name}** ({mime})\n\n{content}")

    # Other files — download raw content
    content = service.files().get_media(fileId=file_id).execute()
    if isinstance(content, bytes):
        content = content.decode("utf-8", errors="replace")
    return _truncate(f"**{name}** ({mime})\n\n{content}")


def _handle_sheets_read(tool_input: dict) -> str:
    spreadsheet_id = tool_input.get("spreadsheet_id", "")
    if not spreadsheet_id:
        return "Error: spreadsheet_id is required"
    range_notation = tool_input.get("range", "A:Z")

    service = _build_service("sheets", "v4")
    resp = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range=range_notation,
    ).execute()

    values = resp.get("values", [])
    if not values:
        return f"No data found in range {range_notation}"

    # Format as markdown table
    lines = []
    # Header row
    header = values[0]
    lines.append("| " + " | ".join(str(c) for c in header) + " |")
    lines.append("| " + " | ".join("---" for _ in header) + " |")

    # Data rows
    col_count = len(header)
    for row in values[1:]:
        # Pad short rows
        padded = list(row) + [""] * (col_count - len(row))
        lines.append("| " + " | ".join(str(c) for c in padded[:col_count]) + " |")

    return _truncate("\n".join(lines))


def _handle_docs_read(tool_input: dict) -> str:
    document_id = tool_input.get("document_id", "")
    if not document_id:
        return "Error: document_id is required"

    # Use Drive export — simpler than walking Docs API body.content
    service = _build_service("drive", "v3")
    content = service.files().export(
        fileId=document_id, mimeType="text/plain"
    ).execute()

    if isinstance(content, bytes):
        content = content.decode("utf-8", errors="replace")

    return _truncate(content)


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

_HANDLERS = {
    "gmail_search": _handle_gmail_search,
    "gmail_read": _handle_gmail_read,
    "drive_search": _handle_drive_search,
    "drive_read": _handle_drive_read,
    "sheets_read": _handle_sheets_read,
    "docs_read": _handle_docs_read,
}


def handle_google_tool(tool_name: str, tool_input: dict) -> str:
    """Dispatch a Google tool call. Returns the tool output string."""
    handler = _HANDLERS.get(tool_name)
    if not handler:
        return f"Error: unknown Google tool '{tool_name}'"

    try:
        return handler(tool_input)
    except Exception as exc:
        exc_str = str(exc)
        if "429" in exc_str or "rate" in exc_str.lower():
            return f"Rate limited by Google API. Please wait a moment and try again. Details: {exc_str}"
        return f"Google API error: {exc_str}"
