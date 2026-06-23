"""
Stage 1: Authenticate with the Sierra REST API.

Obtains an OAuth bearer token and saves it to data/stage1_token.json
for inspection. This validates that our credentials work before we
make any data requests.
"""

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from sierra_client import SierraClient

load_dotenv()

DATA_DIR = Path("data")
DATA_DIR.mkdir(exist_ok=True)
TOKEN_FILE = DATA_DIR / "stage1_token.json"
LOG_FILE = DATA_DIR / "stage1_log.txt"


def main():
    print("=== Stage 1: Sierra API Authentication ===\n")

    # Check credentials
    client_id = os.getenv("SIERRA_CLIENT_ID")
    client_secret = os.getenv("SIERRA_CLIENT_SECRET")
    if not client_id or not client_secret:
        sys.exit(
            "ERROR: Set SIERRA_CLIENT_ID and SIERRA_CLIENT_SECRET "
            "in environment or .env file."
        )

    host = os.getenv("SIERRA_HOST", "unknown")
    print(f"Host: {host}")
    print(f"Client ID: {client_id[:8]}...")
    print("Requesting OAuth token...")

    client = SierraClient()

    try:
        token = client.authenticate()
    except Exception as e:
        sys.exit(f"AUTH FAILED: {e}")

    # Write token to disk for inspection
    with open(TOKEN_FILE, "w") as f:
        json.dump(token, f, indent=2)

    expires_in = token.get("expires_in", "unknown")
    now = datetime.now(timezone.utc).isoformat()

    print(f"\nAuthenticated successfully.")
    print(f"Token type: {token.get('token_type', 'unknown')}")
    print(f"Expires in: {expires_in} seconds")
    print(f"Token saved to: {TOKEN_FILE}")

    # Write chain-of-custody log
    with open(LOG_FILE, "w") as f:
        f.write(f"=== STAGE 1 LOG — {now} ===\n")
        f.write(f"\n")
        f.write(f"HOST:       {host}\n")
        f.write(f"CLIENT ID:  {client_id[:8]}...\n")
        f.write(f"STATUS:     Authenticated\n")
        f.write(f"TOKEN TYPE: {token.get('token_type', 'unknown')}\n")
        f.write(f"EXPIRES IN: {expires_in} seconds\n")
        f.write(f"TOKEN FILE: {TOKEN_FILE}\n")
        f.write(f"\n--- END LOG ---\n")

    print(f"Log saved to: {LOG_FILE}")


if __name__ == "__main__":
    main()
