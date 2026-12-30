"""Send a repeatable, authenticated manual request without putting secrets in process args."""
import argparse
import json
import os
from pathlib import Path
from uuid import uuid4

import httpx
from dotenv import load_dotenv

from .tunnel import public_base

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", interpolate=False)

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--file", type=Path, help="Path to an Angi lead JSON file")
parser.add_argument("--new", action="store_true", help="Generate a fresh correlation ID")
parser.add_argument("--tenant", help="Override ALAccountId (e.g. 789012)")
parser.add_argument("--ngrok", action="store_true", help="Use a locally running ngrok HTTPS tunnel to port 8000")
args = parser.parse_args()
key = os.getenv("ANGI_API_KEY")
if not key:
    parser.error("Start ./run.sh first to configure an API key.")
if os.getenv("MAIL_MODE", "preview").strip().lower() != "preview" and not args.file:
    parser.error("Use --file with an approved test recipient in live mode.")

try:
    body = json.loads((args.file or ROOT / "fixtures/lead.json").read_text())
    if args.new:
        body["CorrelationId"] = str(uuid4())
    if args.tenant:
        body["ALAccountId"] = args.tenant
    base = "http://127.0.0.1:8000"
    if args.ngrok:
        base = public_base()
        if not base:
            parser.error("Expected one ngrok HTTPS tunnel to port 8000. Run ngrok http 8000 --inspect=false")
    print("POST", base + "/api/leads/angi")
    result = httpx.post(base + "/api/leads/angi", json=body, timeout=15,
                        headers={"X-API-KEY": key, "ngrok-skip-browser-warning": "1"})
except (OSError, ValueError, httpx.HTTPError) as exc:
    raise SystemExit(f"Request failed. Check the JSON, server and tunnel. {exc}") from None
print("HTTP", result.status_code)
print(result.text[:500])
if result.headers.get("X-Lead-Duplicate") == "true":
    print("Same submission received again. No new lead or email.")
elif result.headers.get("X-Lead-Repeat") == "true":
    print("New submission from a recent contact. See Credit review. No second email.")
elif result.headers.get("X-Credit-Review") == "true":
    print("Lead saved and introduction queued. Check the service area in Credit review.")
elif result.status_code == 200 and result.headers.get("X-Lead-Id"):
    print("Lead saved. Check the dashboard for email status.")
else:
    raise SystemExit(1)
