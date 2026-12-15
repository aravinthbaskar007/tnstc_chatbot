"""Web page routes serving Flask templates with i18n-keyed labels."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from flask import Blueprint, current_app, render_template

from config import Config

logger = logging.getLogger(__name__)

web_bp = Blueprint("web", __name__)


def load_i18n_strings(lang: str, i18n_dir: Path | None = None) -> dict[str, Any]:
    """Load translation dictionary from static/i18n/<lang>.json with safe fallback."""
    resolved_dir = i18n_dir or Path(current_app.config.get("I18N_DIR", Config.I18N_DIR))
    candidate = resolved_dir / f"{lang}.json"
    if not candidate.exists():
        candidate = resolved_dir / "en.json"
    if not candidate.exists():
        return {}
    try:
        return json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.error("Failed to read i18n file %s: %s", candidate, exc)
        return {}


def _resolve_nested_key(bundle: dict[str, Any], key: str, default: str = "") -> str:
    """Resolve dot-separated translation keys such as 'hero.title'."""
    node: Any = bundle
    for part in key.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return default or key
    return str(node) if not isinstance(node, (dict, list)) else (default or key)


def _template_context(active_page: str) -> dict[str, Any]:
    """Provide shared template variables without hardcoding UI copy in Python or HTML."""
    public_cfg = Config.get_public_config(dict(current_app.config))
    default_lang = public_cfg["default_language"]
    bundle = load_i18n_strings(default_lang)

    def translate(key: str) -> str:
        return _resolve_nested_key(bundle, key, key)

    return {
        "active_page": active_page,
        "public_config": public_cfg,
        "default_lang": default_lang,
        "t": translate,
        "i18n_bundle": bundle,
    }


@web_bp.get("/")
def index() -> str:
    """Render the main TNSTC AI landing, bus info, chatbot, and contact page."""
    return render_template("index.html", **_template_context("home"))


@web_bp.get("/about")
def about() -> str:
    """Render the About page."""
    return render_template("about.html", **_template_context("about"))


@web_bp.get("/services")
def services() -> str:
    """Render the Services overview page."""
    return render_template("services.html", **_template_context("services"))
