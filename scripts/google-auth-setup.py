#!/usr/bin/env python3
"""One-time OAuth2 setup for gworkspace-agent.

Run locally (not in Docker) to obtain a refresh token for Google Workspace APIs.
Opens a browser for OAuth2 consent, then outputs the credentials for .env.

Prerequisites:
    pip install google-auth-oauthlib

Usage:
    python scripts/google-auth-setup.py --client-secrets /path/to/client_secrets.json

To get client_secrets.json:
    1. Go to https://console.cloud.google.com/apis/credentials
    2. Create an OAuth 2.0 Client ID (Desktop application)
    3. Download the JSON file
"""

import argparse
import json
import sys

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/documents.readonly",
]


def main():
    parser = argparse.ArgumentParser(
        description="Obtain Google OAuth2 refresh token for gworkspace-agent"
    )
    parser.add_argument(
        "--client-secrets",
        required=True,
        help="Path to OAuth2 client secrets JSON file (from Google Cloud Console)",
    )
    args = parser.parse_args()

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
    except ImportError:
        print("Error: google-auth-oauthlib is required.")
        print("Install it with: pip install google-auth-oauthlib")
        sys.exit(1)

    # Load client secrets to extract client_id and client_secret
    with open(args.client_secrets) as f:
        secrets = json.load(f)

    # Handle both "installed" and "web" application types
    app_type = "installed" if "installed" in secrets else "web"
    client_id = secrets[app_type]["client_id"]
    client_secret = secrets[app_type]["client_secret"]

    # Run OAuth2 flow
    flow = InstalledAppFlow.from_client_secrets_file(args.client_secrets, SCOPES)
    creds = flow.run_local_server(port=0)

    print("\n" + "=" * 60)
    print("OAuth2 setup complete! Add these to your .env file:")
    print("=" * 60)
    print(f"GOOGLE_CLIENT_ID={client_id}")
    print(f"GOOGLE_CLIENT_SECRET={client_secret}")
    print(f"GOOGLE_REFRESH_TOKEN={creds.refresh_token}")
    print("=" * 60)


if __name__ == "__main__":
    main()
