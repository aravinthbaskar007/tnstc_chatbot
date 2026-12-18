"""SQLite connection management, schema initialization, and query helpers."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from flask import current_app, g, has_app_context

from config import Config

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def get_database_path(db_path: str | None = None) -> str:
    """Resolve the active SQLite database path from argument, Flask app config, or Config."""
    if db_path:
        return db_path
    if has_app_context():
        return str(current_app.config.get("DATABASE_PATH", Config.DATABASE_PATH))
    return Config.DATABASE_PATH


def create_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Open a configured SQLite connection with foreign keys and Row factory enabled."""
    resolved = get_database_path(db_path)
    if resolved != ":memory:":
        Path(resolved).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(resolved, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def get_db() -> sqlite3.Connection:
    """Get a request-scoped SQLite connection inside a Flask app context."""
    if not has_app_context():
        return create_connection()
    if "db_conn" not in g:
        g.db_conn = create_connection()
    return g.db_conn


def close_db(_exception: BaseException | None = None) -> None:
    """Close the request-scoped SQLite connection at teardown."""
    conn = g.pop("db_conn", None)
    if conn is not None:
        conn.close()


@contextmanager
def db_session(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager for standalone scripts and services outside Flask request teardown."""
    conn = create_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str | None = None) -> None:
    """Initialize database schema idempotently from database/schema.sql."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with db_session(db_path) as conn:
        conn.executescript(schema_sql)
    logger.info("Initialized SQLite schema at %s", get_database_path(db_path))


def check_db_health(db_path: str | None = None) -> dict[str, Any]:
    """Check SQLite connectivity and return table row counts (no sensitive data)."""
    try:
        with db_session(db_path) as conn:
            conn.execute("SELECT 1;").fetchone()
            counts = {}
            for table in (
                "bus_stops",
                "routes",
                "bus_schedules",
                "bus_fares",
                "faqs",
                "bus_divisions",
            ):
                row = conn.execute(f"SELECT COUNT(*) AS total FROM {table};").fetchone()
                counts[table] = int(row["total"]) if row else 0
        return {"connected": True, "counts": counts}
    except sqlite3.Error as exc:
        logger.error("Database health check failed: %s", exc)
        return {"connected": False, "counts": {}}


def init_app(app: Any) -> None:
    """Register database teardown hook with the Flask app."""
    app.teardown_appcontext(close_db)
