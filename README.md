# TNSTC AI – Intelligent Bus Information and Passenger Assistance Chatbot

> **Disclaimer:** Student project prototype. Not an official TNSTC service. Sample data is for demonstration only (`is_verified = 0`). Do not rely on demonstration records for actual travel without verifying on official Tamil Nadu State Transport Corporation channels.

TNSTC AI is a bilingual (English & Tamil) college final-year web application built with **Python, Flask, SQLite, vanilla HTML/CSS/JavaScript, and the Google GenAI SDK (`google-genai`)**. It pairs structured SQLite bus data with grounded Retrieval-Augmented Generation (RAG) so the AI assistant answers strictly from verified/seeded database records and never fabricates timings, fares, service numbers, availability, or live tracking.

---

## Features

- **Zero Hardcoding Architecture:** All secrets, model identifiers, limits, and URLs come from `.env` via `config.py`; all transport data lives in SQLite seeded from `database/seed/*.json`; all UI text lives in `static/i18n/en.json` and `static/i18n/ta.json`.
- **Full Bilingual UI (`English` / `தமிழ்`):** Instant client-side language switching without page reload, persisted in `localStorage`, with `Noto Sans Tamil` typography.
- **English, Tamil & Alias Place Matching:** Case-insensitive and Unicode Tamil matching across canonical names and aliases (e.g., `Trichy` / `Tiruchirappalli` / `திருச்சி`, `Kovai` / `Coimbatore` / `கோயம்புத்தூர்`, `Nellai` / `Tirunelveli` / `நெல்லை`).
- **Grounded Gemini Chatbot (`services/chat_service.py`):**
  - Extracts passenger intent and entities (`origin`, `destination`, `date`, `bus_type`) with a deterministic fallback if structured JSON parsing fails.
  - Queries SQLite first and supplies **only** retrieved records to Gemini.
  - Enforces external prompt rules (`prompts/system_instruction.txt`) prohibiting invented timings, fares, availability, booking confirmations, or live tracking.
  - Maintains multi-turn conversation history per session (`CHAT_HISTORY_TURNS` in SQLite).
  - Handles missing API keys, timeouts, quotas, network errors, and blocked responses gracefully with localized messages (`503`/`502`), never stack traces.
- **Interactive Bus Explorer:** Route Search, Bus Timings (desktop table + mobile cards), Fare Information (with explicit `Fare not verified` badges when unavailable), Bus Stops Directory, API-populated `<datalist>` autocomplete, Ticket Booking Guidance, and SQLite-backed Contact Form.
- **Automated Test Suite:** Mocked-Gemini `unittest`/`pytest` integration suite covering routes, Tamil queries, SQL-injection resilience, validation, rate limiting, and prompt grounding.

---

## Architecture & Folder Structure

```text
tnstc-ai-chatbot/
├── .env.example                 # Environment variable template (placeholders only)
├── .gitignore                   # Ignores .env, venv/, __pycache__/, *.db, .vscode/
├── README.md                    # Project documentation & Windows/VS Code setup guide
├── requirements.txt             # Pinned Python dependencies
├── config.py                    # Single source of truth for environment settings
├── app.py                       # Flask app factory, CORS, DB hooks, error handlers
├── database/
│   ├── __init__.py
│   ├── db.py                    # SQLite connection helper, schema init, health check
│   ├── schema.sql               # Normalized SQLite schema with FKs, indexes & provenance
│   ├── seed_data.py             # Idempotent CLI seed loader (GTFS + JSON fallback)
│   └── seed/
│       ├── gtfs/                # Uploaded TNSTC/SETC GTFS feed (171 stops, 940 routes, 3,424 trips)
│       ├── tamil_aliases.json   # Tamil names & English/Tamil aliases for GTFS stops
│       ├── stops.json           # Fallback demo stops (used if gtfs/ is removed)
│       ├── routes.json          # Fallback demo routes
│       ├── schedules.json       # Fallback demo schedules
│       ├── fares.json           # Fallback demo fares
│       └── faqs.json            # 18 bilingual passenger FAQs
├── Procfile                     # Gunicorn start command for Render / Heroku-compatible PaaS
├── render.yaml                  # Render Blueprint (build, start, healthcheck, env vars)
├── railway.toml                 # Railway deployment configuration
├── prompts/
│   ├── intent_extraction.txt    # Structured JSON entity/intent extraction instructions
│   └── system_instruction.txt   # Strict database-grounding & bilingual rules
├── routes/
│   ├── __init__.py
│   ├── api_routes.py            # /api/* JSON endpoints with validation & rate limiting
│   └── web_routes.py            # /, /about, /services template routes
├── services/
│   ├── __init__.py
│   ├── bus_service.py           # Parameterized SQLite queries for transport & FAQs
│   ├── chat_service.py          # RAG pipeline, fallback intent, session memory
│   ├── gemini_client.py         # google-genai SDK wrapper with timeout & 1 retry
│   └── rate_limiter.py          # Sliding-window per-IP rate limiter
├── static/
│   ├── css/style.css            # Responsive mobile-first CSS + dark mode
│   ├── i18n/
│   │   ├── en.json              # English UI dictionary & 7 suggested questions
│   │   └── ta.json              # Tamil UI dictionary & 7 suggested questions
│   └── js/
│       ├── i18n.js              # Reload-free language switcher
│       ├── app.js               # Bus explorer, datalist, booking steps, contact form
│       └── chat.js              # Accessible chat UI & XSS-safe markdown renderer
├── templates/
│   ├── base.html                # Sticky navbar, disclaimer banner, footer
│   ├── index.html               # Landing, hero, explorer, chatbot, booking, contact
│   ├── about.html               # Project architecture & limitations
│   └── services.html            # Passenger assistance overview
├── scripts/
│   └── smoke_test.py            # Manual live-server & Gemini API smoke test
└── tests/
    ├── __init__.py
    └── test_app.py              # Automated pytest / unittest integration suite
```

---

## Configuration (`.env` Variables)

Copy `.env.example` to `.env`. Never commit `.env` or paste real keys into source files.

| Variable | Default (`.env.example`) | Description |
|---|---|---|
| `GEMINI_API_KEY` | `your_gemini_api_key_here` | Your Google AI Studio Gemini API key |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Supported Gemini model ID (per `ai.google.dev`) |
| `FLASK_SECRET_KEY` | `change-this-to-a-random-secret-key` | Flask secret key for cryptographic signing |
| `FLASK_DEBUG` | `false` | Enables Flask debug mode (`true` / `false`) |
| `DATABASE_PATH` | `database/tnstc_ai.db` | SQLite database file path |
| `BOOKING_URL` | *(empty)* | Official booking portal URL; hidden in UI if empty |
| `CHAT_HISTORY_TURNS` | `6` | Number of recent conversation turns kept per session |
| `MAX_MESSAGE_LENGTH` | `500` | Maximum characters allowed per chat message |
| `GEMINI_TIMEOUT_SECONDS` | `20` | Request timeout (seconds) for Gemini SDK calls |
| `RATE_LIMIT` | `30/minute` | Per-IP rate limit for `/api/chat` and `/api/contact` |
| `CORS_ORIGINS` | `http://127.0.0.1:5000,http://localhost:5000` | Allowed CORS origins for `/api/*` |
| `DEFAULT_LANGUAGE` | `en` | Initial UI language (`en` or `ta`) |
| `SUPPORTED_LANGUAGES` | `en,ta` | Comma-separated supported language codes |

---

## REST API Reference

All API errors follow a consistent JSON schema:

```json
{
  "error": {
    "code": "ERROR_CODE",
    "message": "Human-readable explanation"
  }
}
```

| Method | Endpoint | Description & Status Codes |
|---|---|---|
| `GET` | `/api/health` | App, SQLite connection, row counts, and Gemini configuration status (`200`, `503`). Never exposes keys. |
| `GET` | `/api/config` | Non-secret public settings (`booking_url`, `supported_languages`, `max_message_length`, etc.) (`200`). |
| `GET` | `/api/routes` | List all routes with schedules, fares, stops, and provenance (`200`). |
| `GET` | `/api/routes/search?from=&to=&date=` | Search routes by origin/destination (English, Tamil, or alias) and optional `YYYY-MM-DD` date (`200`, `400`, `422`). |
| `GET` | `/api/schedules?from=&to=&date=&bus_type=` | Filter schedules by corridor, date operating day, and bus type (`200`, `422`). |
| `GET` | `/api/fares?from=&to=&bus_type=` | Query fares with `fare_available` and `fare_verified` flags (`200`). |
| `GET` | `/api/stops?q=` | Search bus stands by name, district, or alias; returns all stops if `q` is omitted (`200`). |
| `GET` | `/api/faqs?q=&category=` | Search bilingual passenger FAQs (`200`). |
| `POST` | `/api/chat` | Send `{ "message", "language", "session_id" }` for grounded Gemini assistance (`200`, `400`, `422`, `429`, `502`, `503`). |
| `POST` | `/api/chat/clear` | Clear stored session messages `{ "session_id" }` (`200`, `400`). |
| `POST` | `/api/contact` | Save validated contact form `{ "name", "email", "subject", "message", "language" }` (`201`, `400`, `422`, `429`). |

---

## Beginner-Friendly Setup on Windows (PowerShell & VS Code)

1. **Install Python 3.10+:**
   Download from [python.org/downloads](https://www.python.org/downloads/) and check **"Add Python to PATH"** during installation.
2. **Open the Project in VS Code:**
   Open VS Code -> **File -> Open Folder...** -> select the `tnstc-ai-chatbot` folder, then open the integrated PowerShell terminal (**Terminal -> New Terminal**).
3. **Create a Virtual Environment:**
   ```powershell
   python -m venv venv
   ```
4. **Activate the Virtual Environment:**
   ```powershell
   venv\Scripts\Activate.ps1
   ```
   If PowerShell shows a script execution policy error (`running scripts is disabled on this system`), run this for the current terminal session and retry activation:
   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
   venv\Scripts\Activate.ps1
   ```
5. **Install Dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```
6. **Configure Environment Variables:**
   ```powershell
   Copy-Item .env.example .env
   ```
   Open `.env` in VS Code and replace `your_gemini_api_key_here` with your own Gemini API key from [Google AI Studio](https://aistudio.google.com/).
7. **Initialize and Seed the SQLite Database:**
   ```powershell
   python -m database.seed_data
   ```
8. **Run the Flask Server:**
   ```powershell
   python app.py
   ```
9. **Open & Test in Browser:**
   Visit `http://127.0.0.1:5000`, explore Route Search / Timings / Fares / Bus Stops, toggle between **English** and **தமிழ்**, and test the AI chatbot.

---

## Running Tests & Verification

### Automated Suite (No API Key Required)
Run using `pytest` or Python's built-in `unittest`:
```powershell
pytest -v
```
or:
```powershell
python -m unittest discover -s tests -v
```

### Manual Smoke-Test Checklist (After Adding Your `.env` Key)
1. Start the server (`python app.py`) and run:
   ```powershell
   python scripts/smoke_test.py
   ```
2. Verify `/api/health` shows `"connected": true` and `"configured": true`.
3. Test English & Tamil UI switching in browser DevTools and reload the page to confirm `localStorage` persistence.
4. Test responsive layouts in browser DevTools device toolbar at **360px** (mobile cards), **768px** (tablet), and **1280px** (desktop table).

---

## How to Replace Demo Data with Verified Data

Every transport table (`bus_stops`, `place_aliases`, `routes`, `route_stops`, `bus_schedules`, `bus_fares`, `faqs`) tracks `source`, `is_verified` (`0` = demo/unverified, `1` = verified), and `last_updated`.

1. Edit the JSON files inside `database/seed/` (`stops.json`, `routes.json`, `schedules.json`, `fares.json`, `faqs.json`) with verified official schedules and tariffs.
2. For each verified entry, set:
   - `"is_verified": 1`
   - `"source": "<Official source name / circular / portal URL>"`
   - `"last_updated": "YYYY-MM-DD"`
3. Re-run the idempotent seeder:
   ```powershell
   python -m database.seed_data
   ```
4. The UI badges (`Demo Data` -> `Verified`) and the Gemini chatbot context automatically reflect the updated verification status.

---

## Known Limitations

- Shipped seed records (`is_verified = 0`) are **demonstration data** for academic evaluation and are not official TNSTC timetables or tariffs.
- Does not connect to live TNSTC reservation servers, live seat availability, or GPS bus tracking.
- Does not process ticket bookings, payments, cancellations, or issue PNRs.
- AI chatbot replies require network access and a valid `GEMINI_API_KEY` in `.env` (direct database search tabs still work offline without a key).
