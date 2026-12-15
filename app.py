"""Flask application factory and entry point for TNSTC AI."""

from __future__ import annotations

import logging
from typing import Any

from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from config import Config
from database import db as db_module
from routes.api_routes import api_bp
from routes.web_routes import web_bp


def _configure_logging(debug_mode: bool) -> None:
    """Configure structured application logging without exposing secrets."""
    level = logging.DEBUG if debug_mode else logging.INFO
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(
            level=level,
            format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        )
    else:
        root_logger.setLevel(level)


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """Create and configure the TNSTC AI Flask application."""
    app = Flask(
        __name__,
        template_folder=str(Config.BASE_DIR / "templates"),
        static_folder=str(Config.BASE_DIR / "static"),
    )

    app.config.from_mapping(Config.to_dict())
    if test_config:
        app.config.update(test_config)

    _configure_logging(bool(app.config.get("DEBUG", False)))
    logger = logging.getLogger(__name__)

    # Configure CORS strictly from environment config for /api/* routes
    cors_origins = app.config.get("CORS_ORIGINS", Config.CORS_ORIGINS)
    CORS(app, resources={r"/api/*": {"origins": cors_origins}})

    # Register SQLite teardown, initialize schema, and auto-seed empty non-test DBs (e.g. Vercel /tmp)
    db_module.init_app(app)
    with app.app_context():
        db_path = str(app.config["DATABASE_PATH"])
        db_module.init_db(db_path)
        if not app.config.get("TESTING"):
            health = db_module.check_db_health(db_path)
            if health.get("connected") and health.get("counts", {}).get("bus_stops", 0) == 0:
                from database.seed_data import seed_database

                seed_database(db_path)

    # Register blueprints
    app.register_blueprint(web_bp)
    app.register_blueprint(api_bp)

    # Consistent JSON errors for API routes
    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException) -> Any:
        if request.path.startswith("/api/"):
            code = (exc.name or "HTTP_ERROR").upper().replace(" ", "_")
            return (
                jsonify({"error": {"code": code, "message": exc.description or exc.name}}),
                exc.code or 500,
            )
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected_exception(exc: Exception) -> Any:
        logger.exception("Unhandled server error on %s", request.path)
        if request.path.startswith("/api/"):
            return (
                jsonify(
                    {
                        "error": {
                            "code": "INTERNAL_SERVER_ERROR",
                            "message": "An unexpected server error occurred.",
                        }
                    }
                ),
                500,
            )
        return "Internal Server Error", 500

    return app


app = create_app()

if __name__ == "__main__":
    app_logger = logging.getLogger(__name__)
    app_logger.info(
        "Starting TNSTC AI server (debug=%s, model=%s, gemini_configured=%s)",
        app.config.get("DEBUG"),
        app.config.get("GEMINI_MODEL"),
        Config.is_gemini_configured(str(app.config.get("GEMINI_API_KEY", ""))),
    )
    app.run(host="127.0.0.1", port=5000, debug=bool(app.config.get("DEBUG", False)))
