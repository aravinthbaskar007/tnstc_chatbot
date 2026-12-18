"""REST API blueprint for TNSTC AI."""

from __future__ import annotations

import logging
import re
from typing import Any

from flask import Blueprint, current_app, jsonify, request

from config import Config
from database.db import check_db_health
from services import bus_service, chat_service
from services.gemini_client import GeminiServiceError
from services.rate_limiter import rate_limiter

logger = logging.getLogger(__name__)

api_bp = Blueprint("api", __name__, url_prefix="/api")

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def error_response(code: str, message: str, status_code: int) -> tuple[Any, int]:
    """Return a consistent JSON error payload."""
    return jsonify({"error": {"code": code, "message": message}}), status_code


def _client_ip() -> str:
    """Resolve client IP address for rate limiting."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return forwarded or request.remote_addr or "127.0.0.1"


def _check_rate_limit(scope: str) -> tuple[Any, int] | None:
    """Enforce configurable per-IP rate limiting; return 429 response if exceeded."""
    rate_expr = str(current_app.config.get("RATE_LIMIT", Config.RATE_LIMIT))
    allowed, retry_after = rate_limiter.is_allowed(f"{scope}:{_client_ip()}", rate_expr)
    if not allowed:
        resp, status = error_response(
            "RATE_LIMIT_EXCEEDED",
            f"Too many requests. Please wait {retry_after} seconds and try again.",
            429,
        )
        resp.headers["Retry-After"] = str(retry_after)
        return resp, status
    return None


@api_bp.get("/health")
def health_check() -> tuple[Any, int]:
    """Report application, SQLite database, and Gemini configuration status (no secrets)."""
    db_path = str(current_app.config.get("DATABASE_PATH", Config.DATABASE_PATH))
    db_status = check_db_health(db_path)
    api_key = str(current_app.config.get("GEMINI_API_KEY", ""))
    gemini_configured = Config.is_gemini_configured(api_key)
    model = str(current_app.config.get("GEMINI_MODEL", Config.GEMINI_MODEL))

    overall_status = "ok" if db_status["connected"] else "degraded"
    http_code = 200 if db_status["connected"] else 503
    return (
        jsonify(
            {
                "status": overall_status,
                "app": "tnstc-ai",
                "database": db_status,
                "gemini": {
                    "configured": gemini_configured,
                    "model": model,
                },
            }
        ),
        http_code,
    )


@api_bp.get("/config")
def public_config() -> tuple[Any, int]:
    """Return non-secret public configuration and DB bus-type list for the frontend."""
    cfg = Config.get_public_config(dict(current_app.config))
    cfg["bus_types"] = bus_service.get_bus_types()
    return jsonify(cfg), 200


@api_bp.get("/routes")
def get_all_routes() -> tuple[Any, int]:
    """List seeded routes (bounded by optional limit) with schedules, fares, and provenance."""
    raw_limit = request.args.get("limit", "40").strip()
    try:
        limit = max(1, min(200, int(raw_limit)))
    except ValueError:
        return error_response("INVALID_LIMIT", "limit must be an integer.", 422)
    routes = bus_service.list_routes(limit=limit)
    return jsonify({"count": len(routes), "routes": routes}), 200


@api_bp.get("/routes/search")
def search_routes() -> tuple[Any, int]:
    """Search routes by origin, destination, and optional YYYY-MM-DD date."""
    from_q = request.args.get("from", "").strip()
    to_q = request.args.get("to", "").strip()
    date_q = request.args.get("date", "").strip() or None

    if not from_q and not to_q:
        return error_response(
            "MISSING_QUERY_PARAMS",
            "Provide at least 'from' or 'to' location parameter to search routes.",
            400,
        )

    try:
        routes = bus_service.search_routes(
            from_query=from_q or None,
            to_query=to_q or None,
            date_str=date_q,
        )
    except ValueError as exc:
        return error_response("INVALID_DATE", str(exc), 422)

    return (
        jsonify(
            {
                "count": len(routes),
                "query": {"from": from_q, "to": to_q, "date": date_q},
                "routes": routes,
            }
        ),
        200,
    )


@api_bp.get("/schedules")
def get_schedules() -> tuple[Any, int]:
    """Query bus schedules with optional from, to, date, and bus_type filters."""
    from_q = request.args.get("from", "").strip() or None
    to_q = request.args.get("to", "").strip() or None
    date_q = request.args.get("date", "").strip() or None
    bus_type_q = request.args.get("bus_type", "").strip() or None

    try:
        schedules = bus_service.get_schedules(
            from_query=from_q,
            to_query=to_q,
            date_str=date_q,
            bus_type=bus_type_q,
        )
    except ValueError as exc:
        return error_response("INVALID_DATE", str(exc), 422)

    return (
        jsonify(
            {
                "count": len(schedules),
                "query": {
                    "from": from_q,
                    "to": to_q,
                    "date": date_q,
                    "bus_type": bus_type_q,
                },
                "schedules": schedules,
            }
        ),
        200,
    )


@api_bp.get("/fares")
def get_fares() -> tuple[Any, int]:
    """Query bus fares with optional from, to, and bus_type filters."""
    from_q = request.args.get("from", "").strip() or None
    to_q = request.args.get("to", "").strip() or None
    bus_type_q = request.args.get("bus_type", "").strip() or None

    fares = bus_service.get_fares(
        from_query=from_q,
        to_query=to_q,
        bus_type=bus_type_q,
    )
    return (
        jsonify(
            {
                "count": len(fares),
                "query": {"from": from_q, "to": to_q, "bus_type": bus_type_q},
                "fares": fares,
            }
        ),
        200,
    )


@api_bp.get("/stops")
def get_stops() -> tuple[Any, int]:
    """Search bus stops by English/Tamil name, district, or alias (supports kind=intercity|mtc|all)."""
    q = request.args.get("q", "").strip() or None
    kind = request.args.get("kind", "all").strip().lower() or "all"
    if kind not in {"all", "intercity", "mtc"}:
        return error_response("INVALID_KIND", "kind must be 'all', 'intercity', or 'mtc'.", 422)
    raw_limit = request.args.get("limit", "80").strip()
    try:
        limit = max(1, min(250, int(raw_limit)))
    except ValueError:
        return error_response("INVALID_LIMIT", "limit must be an integer.", 422)
    stops = bus_service.search_stops(query=q, kind=kind, limit=limit)
    return jsonify({"count": len(stops), "query": {"q": q or "", "kind": kind}, "stops": stops}), 200


@api_bp.get("/corporations")
def get_corporations() -> tuple[Any, int]:
    """Return TNSTC/SETC corporations, bus class metadata, and agency websites."""
    return jsonify(bus_service.get_corporations_metadata()), 200


@api_bp.get("/faqs")
def get_faqs() -> tuple[Any, int]:
    """List or search bilingual FAQs."""
    q = request.args.get("q", "").strip() or None
    category = request.args.get("category", "").strip() or None
    faqs = bus_service.search_faqs(query=q, category=category, limit=25)
    return jsonify({"count": len(faqs), "faqs": faqs}), 200


@api_bp.post("/chat")
def post_chat() -> tuple[Any, int]:
    """Handle passenger chat message via grounded SQLite retrieval and Gemini."""
    limited = _check_rate_limit("chat")
    if limited is not None:
        return limited

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response(
            "INVALID_JSON",
            "Request body must be a valid JSON object.",
            400,
        )

    raw_message = payload.get("message")
    if not isinstance(raw_message, str) or not raw_message.strip():
        return error_response(
            "EMPTY_MESSAGE",
            "Please enter a non-empty message.",
            400,
        )

    message = raw_message.strip()
    max_len = int(current_app.config.get("MAX_MESSAGE_LENGTH", Config.MAX_MESSAGE_LENGTH))
    if len(message) > max_len:
        return error_response(
            "MESSAGE_TOO_LONG",
            f"Message exceeds maximum allowed length of {max_len} characters.",
            422,
        )

    supported_langs = list(
        current_app.config.get("SUPPORTED_LANGUAGES", Config.SUPPORTED_LANGUAGES)
    )
    default_lang = str(current_app.config.get("DEFAULT_LANGUAGE", Config.DEFAULT_LANGUAGE))
    language = str(payload.get("language") or default_lang).strip().lower()
    if language not in supported_langs:
        return error_response(
            "UNSUPPORTED_LANGUAGE",
            f"Language '{language}' is not supported. Allowed: {', '.join(supported_langs)}.",
            422,
        )

    session_id = payload.get("session_id")
    if session_id is not None and not isinstance(session_id, str):
        return error_response("INVALID_SESSION_ID", "session_id must be a string.", 422)
    if isinstance(session_id, str) and len(session_id) > 128:
        return error_response("INVALID_SESSION_ID", "session_id is too long.", 422)

    client_history = payload.get("history")
    if client_history is not None and not isinstance(client_history, list):
        return error_response("INVALID_HISTORY", "history must be a list of messages.", 422)

    try:
        result = chat_service.handle_chat_message(
            message=message,
            language=language,
            session_id=session_id,
            client_history=client_history,
            app_config=dict(current_app.config),
            gemini_client=current_app.extensions.get("gemini_client"),
        )
        return jsonify(result), 200
    except GeminiServiceError as exc:
        msg_lang = chat_service.detect_message_language(message, language)
        friendly = chat_service.format_bilingual_error_message(exc, msg_lang)
        return error_response(exc.code, friendly, exc.status_code)


@api_bp.post("/chat/clear")
def clear_chat_history() -> tuple[Any, int]:
    """Clear stored conversation history for a chat session."""
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return error_response("INVALID_JSON", "Request body must be a JSON object.", 400)
    session_id = str(payload.get("session_id") or "").strip()
    if not session_id:
        return error_response("MISSING_SESSION_ID", "session_id is required.", 400)
    deleted = chat_service.clear_session_history(session_id)
    return jsonify({"cleared": True, "deleted_messages": deleted}), 200


@api_bp.post("/contact")
def submit_contact() -> tuple[Any, int]:
    """Validate and store a passenger feedback/contact message in SQLite."""
    limited = _check_rate_limit("contact")
    if limited is not None:
        return limited

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return error_response("INVALID_JSON", "Request body must be a valid JSON object.", 400)

    name = str(payload.get("name") or "").strip()
    email = str(payload.get("email") or "").strip()
    subject = str(payload.get("subject") or "").strip()
    message = str(payload.get("message") or "").strip()
    language = str(payload.get("language") or "en").strip().lower()

    if not name or not email or not subject or not message:
        return error_response(
            "MISSING_FIELDS",
            "Name, email, subject, and message are all required.",
            400,
        )

    if len(name) > 100 or len(subject) > 160 or len(message) > 2000 or len(email) > 150:
        return error_response(
            "FIELD_TOO_LONG",
            "One or more contact fields exceed the allowed character limit.",
            422,
        )

    if not _EMAIL_RE.match(email):
        return error_response(
            "INVALID_EMAIL",
            "Please provide a valid email address.",
            422,
        )

    supported_langs = list(
        current_app.config.get("SUPPORTED_LANGUAGES", Config.SUPPORTED_LANGUAGES)
    )
    if language not in supported_langs:
        language = str(current_app.config.get("DEFAULT_LANGUAGE", Config.DEFAULT_LANGUAGE))

    record_id = bus_service.save_contact_message(
        name=name,
        email=email,
        subject=subject,
        message=message,
        language=language,
    )
    logger.info("Stored contact submission id=%d (lang=%s)", record_id, language)
    return (
        jsonify(
            {
                "id": record_id,
                "status": "received",
                "message": "Your message has been recorded in the prototype database.",
            }
        ),
        201,
    )
