"""Manual smoke-test script for verifying a running TNSTC AI server and live Gemini API.

Run AFTER starting the Flask server (`python app.py`) and pasting your real GEMINI_API_KEY in `.env`:
    python scripts/smoke_test.py
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE_URL = "http://127.0.0.1:5000"


def request_json(path: str, method: str = "GET", payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(f"{BASE_URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8")
        return err.code, json.loads(body)


def main() -> int:
    print("1. Checking /api/health...")
    code, health = request_json("/api/health")
    print(f"   Status {code}: {health}")

    print("2. Checking /api/config...")
    code, cfg = request_json("/api/config")
    print(f"   Status {code}: {cfg}")

    print("3. Checking route search (Chennai -> Madurai)...")
    code, routes = request_json("/api/routes/search?from=Chennai&to=Madurai")
    print(f"   Status {code}: found {routes.get('count')} route(s)")

    print("4. Checking live Gemini chat in English...")
    code, chat_en = request_json(
        "/api/chat",
        method="POST",
        payload={
            "message": "What buses run from Chennai to Madurai?",
            "language": "en",
            "session_id": "smoke-test-en",
        },
    )
    print(f"   Status {code}: {chat_en}")

    print("5. Checking live Gemini chat in Tamil...")
    code, chat_ta = request_json(
        "/api/chat",
        method="POST",
        payload={
            "message": "சென்னையிலிருந்து திருச்சிக்கு பேருந்து கட்டணம் எவ்வளவு?",
            "language": "ta",
            "session_id": "smoke-test-ta",
        },
    )
    print(f"   Status {code}: {chat_ta}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
