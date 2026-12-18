"""Grounded Gemini chatbot orchestration service for TNSTC AI."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from config import Config
from database.db import get_db
from services import bus_service
from services.gemini_client import (
    GeminiClientWrapper,
    GeminiNotConfiguredError,
    GeminiServiceError,
)

logger = logging.getLogger(__name__)

_TAMIL_CHAR_RE = re.compile(r"[\u0B80-\u0BFF]")
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")

_BUS_TYPE_PATTERNS: list[tuple[str, str]] = [
    ("ac sleeper", "AC Sleeper"),
    ("a/c sleeper", "AC Sleeper"),
    ("sleeper", "Sleeper"),
    ("ac seater", "AC Lower Berth Seater"),
    ("a/c seater", "AC Lower Berth Seater"),
    ("ac 3x2", "AC 3x2"),
    ("deluxe 3x2", "Deluxe 3x2"),
    ("air conditioned", "Air Conditioned"),
    ("ultra deluxe", "Ultra Deluxe"),
    ("super deluxe", "Super Deluxe"),
    ("point to point", "Point to Point"),
    ("deluxe", "Deluxe"),
    ("express", "Express"),
    ("ordinary", "Ordinary"),
]


def detect_message_language(message: str, preferred_language: str = "en") -> str:
    """Detect Tamil vs English from passenger message script, falling back to UI preference."""
    if _TAMIL_CHAR_RE.search(message):
        return "ta"
    lowered = message.lower()
    if "in tamil" in lowered or "தமிழில்" in lowered:
        return "ta"
    if preferred_language == "ta" and not re.search(r"[A-Za-z]{3,}", message):
        return "ta"
    return "en"


def load_prompt_file(prompts_dir: Path, filename: str) -> str:
    """Load an external prompt file from prompts/."""
    path = prompts_dir / filename
    return path.read_text(encoding="utf-8").strip()


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Safely parse a JSON object from model output, stripping optional code fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None


def fallback_extract_intent(
    message: str,
    preferred_language: str,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    """Deterministic fallback intent & entity extractor when Gemini JSON parsing fails."""
    reply_lang = detect_message_language(message, preferred_language)
    lowered = message.lower()

    # Load known intercity aliases from DB (longest first to match 'Chennai Kilambakkam' before 'Chennai')
    alias_rows = conn.execute(
        """
        SELECT DISTINCT pa.alias_normalized, pa.alias
        FROM place_aliases pa
        JOIN bus_stops bs ON bs.id = pa.stop_id
        WHERE bs.stop_type != 'Chennai MTC Bus Stop'
        ORDER BY LENGTH(pa.alias_normalized) DESC;
        """
    ).fetchall()

    matched_places: list[tuple[int, str]] = []
    occupied_spans: list[tuple[int, int]] = []
    msg_norm = " ".join(message.strip().casefold().split())
    for row in alias_rows:
        alias = row["alias_normalized"]
        if len(alias) < 3:
            continue
        idx = msg_norm.find(alias)
        if idx == -1:
            continue
        end = idx + len(alias)
        if alias.isascii():
            before_ok = idx == 0 or not msg_norm[idx - 1].isalnum()
            after_ok = end == len(msg_norm) or not msg_norm[end].isalnum()
            if not (before_ok and after_ok):
                continue
        if any(not (end <= s or idx >= e) for s, e in occupied_spans):
            continue
        occupied_spans.append((idx, end))
        matched_places.append((idx, row["alias"]))

    matched_places.sort(key=lambda pair: pair[0])
    unique_places: list[str] = []
    for _, name in matched_places:
        if name.casefold() not in {p.casefold() for p in unique_places}:
            unique_places.append(name)

    origin = unique_places[0] if len(unique_places) >= 1 else None
    destination = unique_places[1] if len(unique_places) >= 2 else None

    date_match = _ISO_DATE_RE.search(message)
    date_val = date_match.group(1) if date_match else None

    bus_type = None
    for needle, canonical in _BUS_TYPE_PATTERNS:
        if needle in lowered:
            bus_type = canonical
            break

    if any(w in lowered for w in ("book", "ticket", "reserve", "முன்பதிவு", "டிக்கெட்")):
        intent = "booking_guidance"
    elif any(w in lowered for w in ("fare", "price", "cost", "rate", "ticket rate", "கட்டணம்", "விலை")):
        intent = "fare_query"
    elif any(w in lowered for w in ("time", "timing", "schedule", "when", "departure", "நேரம்", "எப்போது")):
        intent = "schedule_query"
    elif any(w in lowered for w in ("bus stand", "bus stop", "station", "terminus", "நிலையம்", "நிறுத்தம்")):
        intent = "stop_info"
    elif origin or destination:
        intent = "route_search"
    elif any(w in lowered for w in ("hi", "hello", "vanakkam", "வணக்கம்")):
        intent = "greeting"
    else:
        intent = "faq"

    return {
        "intent": intent,
        "origin": origin,
        "destination": destination,
        "date": date_val,
        "bus_type": bus_type,
        "stop_query": origin if intent == "stop_info" else None,
        "reply_language": reply_lang,
        "keywords": [tok for tok in lowered.split() if len(tok) > 2][:6],
    }


def _retrieve_db_context(
    extracted: dict[str, Any],
    raw_message: str,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    """Query SQLite for strictly grounded records matching the extracted intent and entities."""
    origin = extracted.get("origin")
    destination = extracted.get("destination")
    date_str = extracted.get("date")
    bus_type = extracted.get("bus_type")
    stop_query = extracted.get("stop_query")

    routes: list[dict[str, Any]] = []
    schedules: list[dict[str, Any]] = []
    fares: list[dict[str, Any]] = []
    stops: list[dict[str, Any]] = []
    faqs: list[dict[str, Any]] = []

    safe_date: str | None = None
    if date_str:
        try:
            safe_date = bus_service.validate_iso_date(str(date_str))
        except ValueError:
            safe_date = None

    if origin or destination:
        routes = bus_service.search_routes(
            from_query=origin,
            to_query=destination,
            date_str=safe_date,
            conn=conn,
        )
        schedules = bus_service.get_schedules(
            from_query=origin,
            to_query=destination,
            date_str=safe_date,
            bus_type=bus_type,
            conn=conn,
        )
        fares = bus_service.get_fares(
            from_query=origin,
            to_query=destination,
            bus_type=bus_type,
            conn=conn,
        )

    for candidate in (stop_query, origin, destination):
        if candidate:
            found_stops = bus_service.search_stops(str(candidate), limit=6, conn=conn)
            for st in found_stops:
                if all(existing["code"] != st["code"] for existing in stops):
                    stops.append(st)

    faq_query = " ".join(
        [raw_message] + [str(k) for k in (extracted.get("keywords") or [])]
    ).strip()
    faqs = bus_service.search_faqs(query=faq_query, limit=5, conn=conn)

    # If the user asked for booking guidance and no FAQ matched keywords, pull booking FAQs
    if extracted.get("intent") == "booking_guidance" and not faqs:
        faqs = bus_service.search_faqs(category="booking", limit=4, conn=conn)

    lowered_msg = raw_message.lower()
    corporations_ctx: dict[str, Any] = {}
    if any(
        w in lowered_msg
        for w in ("corporation", "division", "setc", "tnstc", "website", "contact", "bus type", "class", "கழகம்")
    ):
        corporations_ctx = bus_service.get_corporations_metadata(conn=conn)

    total_records = (
        len(routes)
        + len(schedules)
        + len(fares)
        + len(stops)
        + len(faqs)
        + len(corporations_ctx.get("divisions", []))
    )
    has_verified = any(
        item.get("is_verified") == 1
        for group in (routes, schedules, fares, stops, faqs)
        for item in group
    )

    return {
        "extracted_intent": extracted,
        "routes": routes[:6],
        "schedules": schedules[:12],
        "fares": fares[:12],
        "stops": stops[:6],
        "faqs": faqs[:5],
        "corporations": corporations_ctx,
        "matched_record_count": total_records,
        "has_verified_records": has_verified,
    }


def _get_session_history(
    session_id: str,
    turns: int,
    conn: sqlite3.Connection,
) -> list[dict[str, str]]:
    """Fetch last N conversation turns (2*N messages) for a session from SQLite."""
    limit = max(1, turns) * 2
    rows = conn.execute(
        """
        SELECT role, content
        FROM chat_messages
        WHERE session_id = ?
        ORDER BY id DESC
        LIMIT ?;
        """,
        (session_id, limit),
    ).fetchall()
    return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]


def save_chat_turn(
    session_id: str,
    user_message: str,
    assistant_reply: str,
    language: str,
    conn: sqlite3.Connection,
) -> None:
    """Persist one user+assistant exchange in SQLite."""
    conn.execute(
        "INSERT INTO chat_messages (session_id, role, content, language) VALUES (?, 'user', ?, ?);",
        (session_id, user_message, language),
    )
    conn.execute(
        "INSERT INTO chat_messages (session_id, role, content, language) VALUES (?, 'assistant', ?, ?);",
        (session_id, assistant_reply, language),
    )
    conn.commit()


def clear_session_history(session_id: str, conn: sqlite3.Connection | None = None) -> int:
    """Delete stored chat messages for a given session ID."""
    db = conn or get_db()
    cursor = db.execute("DELETE FROM chat_messages WHERE session_id = ?;", (session_id,))
    db.commit()
    return int(cursor.rowcount)


def format_bilingual_error_message(error: GeminiServiceError, lang: str) -> str:
    """Return a user-friendly localized message for Gemini availability failures."""
    if lang == "ta":
        if error.code == "GEMINI_NOT_CONFIGURED":
            return (
                "AI சேவை இன்னும் கட்டமைக்கப்படவில்லை (Gemini API திறவுகோல் அமைக்கப்படவில்லை). "
                "அதற்குப் பதிலாக மேலே உள்ள வழித்தடம், நேர அட்டவணை மற்றும் கட்டணத் தேடலைப் பயன்படுத்தலாம்."
            )
        if error.code == "GEMINI_QUOTA_EXCEEDED":
            return (
                "தற்போது AI சேவையின் பயன்பாட்டு வரம்பு முடிந்துவிட்டது. "
                "சிறிது நேரம் கழித்து மீண்டும் முயற்சிக்கவும் அல்லது நேரடி தேடல் பிரிவுகளைப் பயன்படுத்தவும்."
            )
        if error.code == "GEMINI_TIMEOUT":
            return (
                "AI சேவையிடமிருந்து பதில் வர அதிக நேரம் எடுத்துக்கொண்டது. "
                "தயவுசெய்து மீண்டும் ஒருமுறை முயற்சிக்கவும்."
            )
        return (
            "தற்போது AI உதவியாளர் தற்காலிகமாக கிடைக்கவில்லை. "
            "சிறிது நேரம் கழித்து மீண்டும் முயற்சிக்கவும் அல்லது கீழே உள்ள நேரடித் தேடலைப் பயன்படுத்தவும்."
        )

    if error.code == "GEMINI_NOT_CONFIGURED":
        return (
            "The AI chatbot is not configured yet (missing Gemini API key on the server). "
            "You can still use the Route Search, Bus Timings, Fare Information, and Bus Stops sections on this page."
        )
    if error.code == "GEMINI_QUOTA_EXCEEDED":
        return (
            "The AI service quota has been exceeded temporarily. "
            "Please try again shortly, or use the direct Route, Schedule, and Fare search sections."
        )
    if error.code == "GEMINI_TIMEOUT":
        return (
            "The AI service took too long to respond. Please try sending your question again."
        )
    return (
        "The AI assistant is temporarily unavailable right now. "
        "Please try again in a moment or use the direct search sections."
    )


def handle_chat_message(
    *,
    message: str,
    language: str = "en",
    session_id: str | None = None,
    client_history: list[dict[str, str]] | None = None,
    app_config: dict[str, Any] | None = None,
    gemini_client: GeminiClientWrapper | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Process a passenger chat query end-to-end with grounded DB context and Gemini."""
    cfg = app_config or Config.to_dict()
    api_key = str(cfg.get("GEMINI_API_KEY", ""))
    model = str(cfg.get("GEMINI_MODEL", Config.GEMINI_MODEL))
    timeout_seconds = int(cfg.get("GEMINI_TIMEOUT_SECONDS", Config.GEMINI_TIMEOUT_SECONDS))
    history_turns = int(cfg.get("CHAT_HISTORY_TURNS", Config.CHAT_HISTORY_TURNS))
    booking_url = str(cfg.get("BOOKING_URL", "")).strip()
    prompts_dir = Path(cfg.get("PROMPTS_DIR", Config.PROMPTS_DIR))

    db = conn or get_db()
    resolved_session = (session_id or "").strip() or str(uuid.uuid4())
    reply_lang = detect_message_language(message, language)

    if not Config.is_gemini_configured(api_key):
        raise GeminiNotConfiguredError()

    wrapper = gemini_client or GeminiClientWrapper()

    # Load recent conversation context
    history = _get_session_history(resolved_session, history_turns, db)
    if not history and client_history:
        sanitized: list[dict[str, str]] = []
        for item in client_history[-(history_turns * 2) :]:
            if isinstance(item, dict) and item.get("role") in ("user", "assistant"):
                text = str(item.get("content", "")).strip()
                if text:
                    sanitized.append({"role": item["role"], "content": text[:500]})
        history = sanitized

    # Step 1: Extract intent & entities (with deterministic fallback if parsing fails)
    intent_prompt = load_prompt_file(prompts_dir, "intent_extraction.txt")
    extracted: dict[str, Any] | None = None
    try:
        raw_intent = wrapper.generate_text(
            api_key=api_key,
            model=model,
            contents=f"Passenger message: {message}\nPreferred UI language: {language}",
            system_instruction=intent_prompt,
            timeout_seconds=timeout_seconds,
            response_mime_type="application/json",
            temperature=0.0,
        )
        parsed = _extract_json_object(raw_intent)
        if parsed and "intent" in parsed:
            extracted = parsed
    except GeminiServiceError as exc:
        # Propagate auth/quota/config errors immediately instead of double-failing
        if exc.code in ("GEMINI_NOT_CONFIGURED", "GEMINI_QUOTA_EXCEEDED"):
            raise
        logger.warning("Intent extraction failed (%s); using deterministic fallback.", exc.code)
    except Exception:
        logger.warning("Unexpected intent extraction parse failure; using deterministic fallback.")

    if not extracted:
        extracted = fallback_extract_intent(message, language, db)
    else:
        # Enforce script-matched reply language
        extracted["reply_language"] = detect_message_language(
            message, str(extracted.get("reply_language") or language)
        )

    reply_lang = extracted["reply_language"]

    # Step 2: Query SQLite for strictly grounded records
    db_context = _retrieve_db_context(extracted, message, db)

    # Step 3: Build grounded prompt with external system instruction
    system_instruction = load_prompt_file(prompts_dir, "system_instruction.txt")

    runtime_context = {
        "reply_language": reply_lang,
        "booking_url": booking_url if booking_url else None,
        "booking_url_configured": bool(booking_url),
        "prototype_limitations": (
            "No ticket booking, no seat reservation, no payment processing, and no live GPS tracking."
        ),
    }

    history_block = ""
    if history:
        lines = [
            f"{'Passenger' if h['role'] == 'user' else 'Assistant'}: {h['content']}"
            for h in history
        ]
        history_block = "RECENT CONVERSATION HISTORY:\n" + "\n".join(lines) + "\n\n"

    full_user_prompt = (
        f"{history_block}"
        f"RUNTIME CONFIGURATION:\n{json.dumps(runtime_context, ensure_ascii=False, indent=2)}\n\n"
        f"DATABASE CONTEXT (USE ONLY THIS DATA FOR ROUTES, TIMINGS, FARES, AND STOPS):\n"
        f"{json.dumps(db_context, ensure_ascii=False, indent=2)}\n\n"
        f"PASSENGER MESSAGE:\n{message}"
    )

    reply_text = wrapper.generate_text(
        api_key=api_key,
        model=model,
        contents=full_user_prompt,
        system_instruction=system_instruction,
        timeout_seconds=timeout_seconds,
        temperature=0.2,
    )

    save_chat_turn(resolved_session, message, reply_text, reply_lang, db)

    sources = sorted(
        {
            item["source"]
            for group in (
                db_context["routes"],
                db_context["schedules"],
                db_context["fares"],
                db_context["stops"],
                db_context["faqs"],
            )
            for item in group
            if item.get("source")
        }
    )

    return {
        "reply": reply_text,
        "language": reply_lang,
        "session_id": resolved_session,
        "intent": extracted.get("intent", "unknown"),
        "matched_records": db_context["matched_record_count"],
        "has_verified_data": db_context["has_verified_records"],
        "sources": sources,
    }
