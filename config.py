"""Application configuration loaded strictly from environment variables."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# Load .env from project root if present; shell environment variables still take precedence.
load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)


def _parse_bool(value: str | None, default: bool = False) -> bool:
    """Parse common truthy/falsy strings into a boolean."""
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int, minimum: int = 1) -> int:
    """Parse an integer environment value safely with a lower bound."""
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
        return max(parsed, minimum)
    except ValueError:
        return default


def _parse_csv(value: str | None, default: list[str]) -> list[str]:
    """Parse a comma-separated environment string into a clean list."""
    if value is None or not value.strip():
        return list(default)
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or list(default)


def _resolve_db_path(raw_path: str | None) -> str:
    """Resolve SQLite database path; use writable temp storage automatically on Vercel."""
    target = (raw_path or "database/tnstc_ai.db").strip()
    if target == ":memory:":
        return target
    if os.getenv("VERCEL") and not Path(target).is_absolute():
        return str(Path(tempfile.gettempdir()) / Path(target).name)
    path_obj = Path(target)
    if not path_obj.is_absolute():
        path_obj = BASE_DIR / path_obj
    return str(path_obj)


def _default_cors_origins() -> list[str]:
    """Build default CORS origins including Vercel deployment URL if present."""
    origins = ["http://127.0.0.1:5000", "http://localhost:5000"]
    vercel_url = os.getenv("VERCEL_URL", "").strip()
    if vercel_url:
        origins.append(f"https://{vercel_url}")
    return origins


_PLACEHOLDER_KEY_MARKERS = {
    "",
    "your_gemini_api_key_here",
    "your-api-key",
    "replace_me",
    "changeme",
}


class Config:
    """Centralized application settings sourced from environment variables."""

    BASE_DIR: Path = BASE_DIR
    PROMPTS_DIR: Path = BASE_DIR / "prompts"
    I18N_DIR: Path = BASE_DIR / "static" / "i18n"
    SEED_DIR: Path = BASE_DIR / "database" / "seed"

    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
    SECRET_KEY: str = os.getenv("FLASK_SECRET_KEY", "dev-only-insecure-key-change-me").strip()
    DEBUG: bool = _parse_bool(os.getenv("FLASK_DEBUG"), default=False)

    DATABASE_PATH: str = _resolve_db_path(os.getenv("DATABASE_PATH"))
    BOOKING_URL: str = os.getenv("BOOKING_URL", "").strip()

    CHAT_HISTORY_TURNS: int = _parse_int(os.getenv("CHAT_HISTORY_TURNS"), default=6, minimum=1)
    MAX_MESSAGE_LENGTH: int = _parse_int(os.getenv("MAX_MESSAGE_LENGTH"), default=500, minimum=20)
    GEMINI_TIMEOUT_SECONDS: int = _parse_int(
        os.getenv("GEMINI_TIMEOUT_SECONDS"), default=20, minimum=5
    )

    RATE_LIMIT: str = os.getenv("RATE_LIMIT", "30/minute").strip() or "30/minute"
    CORS_ORIGINS: list[str] = _parse_csv(
        os.getenv("CORS_ORIGINS"),
        default=_default_cors_origins(),
    )

    SUPPORTED_LANGUAGES: list[str] = _parse_csv(
        os.getenv("SUPPORTED_LANGUAGES"), default=["en", "ta"]
    )
    DEFAULT_LANGUAGE: str = (
        os.getenv("DEFAULT_LANGUAGE", "en").strip().lower() or "en"
    )

    # Ensure JSON preserves Unicode (Tamil script) without \uXXXX escaping
    JSON_AS_ASCII: bool = False

    @classmethod
    def is_gemini_configured(cls, api_key: str | None = None) -> bool:
        """Return True only if a non-placeholder Gemini API key is configured."""
        key = cls.GEMINI_API_KEY if api_key is None else api_key.strip()
        return bool(key) and key.lower() not in _PLACEHOLDER_KEY_MARKERS

    @classmethod
    def to_dict(cls) -> dict[str, Any]:
        """Export configuration attributes for Flask app.config."""
        return {
            "BASE_DIR": cls.BASE_DIR,
            "PROMPTS_DIR": cls.PROMPTS_DIR,
            "I18N_DIR": cls.I18N_DIR,
            "SEED_DIR": cls.SEED_DIR,
            "GEMINI_API_KEY": cls.GEMINI_API_KEY,
            "GEMINI_MODEL": cls.GEMINI_MODEL,
            "SECRET_KEY": cls.SECRET_KEY,
            "DEBUG": cls.DEBUG,
            "DATABASE_PATH": cls.DATABASE_PATH,
            "BOOKING_URL": cls.BOOKING_URL,
            "CHAT_HISTORY_TURNS": cls.CHAT_HISTORY_TURNS,
            "MAX_MESSAGE_LENGTH": cls.MAX_MESSAGE_LENGTH,
            "GEMINI_TIMEOUT_SECONDS": cls.GEMINI_TIMEOUT_SECONDS,
            "RATE_LIMIT": cls.RATE_LIMIT,
            "CORS_ORIGINS": list(cls.CORS_ORIGINS),
            "SUPPORTED_LANGUAGES": list(cls.SUPPORTED_LANGUAGES),
            "DEFAULT_LANGUAGE": cls.DEFAULT_LANGUAGE,
            "JSON_AS_ASCII": cls.JSON_AS_ASCII,
        }

    @classmethod
    def get_public_config(cls, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return only non-secret settings safe to expose to frontend clients."""
        cfg = cls.to_dict()
        if overrides:
            cfg.update(overrides)
        supported = list(cfg.get("SUPPORTED_LANGUAGES", cls.SUPPORTED_LANGUAGES))
        default_lang = str(cfg.get("DEFAULT_LANGUAGE", cls.DEFAULT_LANGUAGE)).lower()
        if default_lang not in supported and supported:
            default_lang = supported[0]
        return {
            "booking_url": str(cfg.get("BOOKING_URL", "")),
            "supported_languages": supported,
            "default_language": default_lang,
            "max_message_length": int(cfg.get("MAX_MESSAGE_LENGTH", cls.MAX_MESSAGE_LENGTH)),
            "chat_history_turns": int(cfg.get("CHAT_HISTORY_TURNS", cls.CHAT_HISTORY_TURNS)),
            "rate_limit": str(cfg.get("RATE_LIMIT", cls.RATE_LIMIT)),
            "demo_mode": True,
            "gemini_configured": cls.is_gemini_configured(str(cfg.get("GEMINI_API_KEY", ""))),
        }
