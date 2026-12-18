"""Parameterized SQLite query service for TNSTC AI transport & FAQ records."""

from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from database.db import get_db
from database.seed_data import normalize_place_text

_WEEKDAY_ABBR = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def validate_iso_date(date_str: str | None) -> str | None:
    """Validate optional YYYY-MM-DD date string; raise ValueError on invalid format."""
    if date_str is None:
        return None
    cleaned = date_str.strip()
    if not cleaned:
        return None
    try:
        datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("Invalid date format. Use YYYY-MM-DD.") from exc
    return cleaned


def _schedule_operates_on_date(operating_days: str, date_str: str | None) -> bool:
    """Return True if operating_days applies on the given YYYY-MM-DD date."""
    if not date_str:
        return True
    days_raw = (operating_days or "Daily").strip()
    if not days_raw or days_raw.lower() == "daily":
        return True
    dt = datetime.strptime(date_str, "%Y-%m-%d")
    day_abbr = _WEEKDAY_ABBR[dt.weekday()].lower()
    tokens = {tok.strip().lower()[:3] for tok in days_raw.split(",") if tok.strip()}
    if "wee" in tokens:
        if "weekdays" in days_raw.lower():
            return dt.weekday() < 5
        if "weekends" in days_raw.lower():
            return dt.weekday() >= 5
    return day_abbr in tokens


def resolve_stop_ids(
    query_text: str,
    conn: sqlite3.Connection | None = None,
    intercity_only: bool = False,
) -> list[int]:
    """Resolve an English or Tamil place name / alias into matching bus_stop IDs."""
    norm = normalize_place_text(query_text)
    if not norm:
        return []
    db = conn or get_db()
    type_filter = " AND bs.stop_type != 'Chennai MTC Bus Stop'" if intercity_only else ""

    exact_rows = db.execute(
        f"""
        SELECT DISTINCT bs.id
        FROM bus_stops bs
        LEFT JOIN place_aliases pa ON pa.stop_id = bs.id
        WHERE (
            LOWER(bs.code) = ?
            OR pa.alias_normalized = ?
            OR LOWER(bs.name_en) = ?
            OR bs.name_ta = ?
        ){type_filter};
        """,
        (norm, norm, norm, query_text.strip()),
    ).fetchall()
    if exact_rows:
        return [int(r["id"]) for r in exact_rows]

    like_pattern = f"%{norm}%"
    raw_like = f"%{query_text.strip()}%"
    fuzzy_rows = db.execute(
        f"""
        SELECT DISTINCT bs.id
        FROM bus_stops bs
        LEFT JOIN place_aliases pa ON pa.stop_id = bs.id
        WHERE (
            pa.alias_normalized LIKE ?
            OR LOWER(bs.name_en) LIKE ?
            OR bs.name_ta LIKE ?
            OR LOWER(bs.district_en) LIKE ?
            OR bs.district_ta LIKE ?
        ){type_filter};
        """,
        (like_pattern, like_pattern, raw_like, like_pattern, raw_like),
    ).fetchall()
    return [int(r["id"]) for r in fuzzy_rows]


def get_bus_types(conn: sqlite3.Connection | None = None) -> list[str]:
    """Return sorted distinct bus class names present in bus_schedules."""
    db = conn or get_db()
    rows = db.execute("SELECT DISTINCT bus_type FROM bus_schedules;").fetchall()
    tokens: set[str] = set()
    for row in rows:
        raw = str(row["bus_type"] or "")
        for part in raw.split(","):
            cleaned = part.strip()
            if cleaned:
                tokens.add(cleaned)
    return sorted(tokens)


def search_stops(
    query: str | None = None,
    *,
    kind: str = "all",
    limit: int | None = 80,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Return bus stops matching query across GTFS intercity hubs and Chennai MTC stops."""
    db = conn or get_db()
    cleaned = (query or "").strip()
    kind_clean = (kind or "all").strip().lower()

    where_parts: list[str] = []
    params: list[Any] = []

    if kind_clean == "intercity":
        where_parts.append("stop_type != 'Chennai MTC Bus Stop'")
    elif kind_clean == "mtc":
        where_parts.append("stop_type = 'Chennai MTC Bus Stop'")

    if cleaned:
        stop_ids = resolve_stop_ids(
            cleaned,
            conn=db,
            intercity_only=(kind_clean == "intercity"),
        )
        if not stop_ids:
            return []
        # Cap IN-clause length to SQLite parameter limits while preserving all matches up to 500
        bounded_ids = stop_ids[:500]
        placeholders = ",".join("?" for _ in bounded_ids)
        where_parts.append(f"id IN ({placeholders})")
        params.extend(bounded_ids)

    sql = "SELECT * FROM bus_stops"
    if where_parts:
        sql += " WHERE " + " AND ".join(where_parts)
    sql += " ORDER BY CASE WHEN stop_type = 'Chennai MTC Bus Stop' THEN 1 ELSE 0 END, name_en"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    sql += ";"

    rows = db.execute(sql, tuple(params)).fetchall()

    if not rows:
        return []

    selected_ids = [int(r["id"]) for r in rows]
    ph = ",".join("?" for _ in selected_ids)

    aliases_by_stop: dict[int, list[str]] = {sid: [] for sid in selected_ids}
    for ar in db.execute(
        f"SELECT stop_id, alias FROM place_aliases WHERE stop_id IN ({ph}) ORDER BY id;",
        tuple(selected_ids),
    ).fetchall():
        aliases_by_stop[int(ar["stop_id"])].append(ar["alias"])

    routes_by_stop: dict[int, list[dict[str, str]]] = {sid: [] for sid in selected_ids}
    seen_route_per_stop: dict[int, set[str]] = {sid: set() for sid in selected_ids}
    for rr in db.execute(
        f"""
        SELECT DISTINCT rs.stop_id AS sid, r.route_code, r.route_name_en, r.route_name_ta
        FROM route_stops rs
        JOIN routes r ON r.id = rs.route_id
        WHERE rs.stop_id IN ({ph})
        ORDER BY r.route_code;
        """,
        tuple(selected_ids),
    ).fetchall():
        sid = int(rr["sid"])
        code = rr["route_code"]
        if code not in seen_route_per_stop[sid] and len(routes_by_stop[sid]) < 12:
            seen_route_per_stop[sid].add(code)
            routes_by_stop[sid].append(
                {
                    "route_code": code,
                    "route_name_en": rr["route_name_en"],
                    "route_name_ta": rr["route_name_ta"],
                }
            )

    return [
        {
            "id": int(row["id"]),
            "code": row["code"],
            "name_en": row["name_en"],
            "name_ta": row["name_ta"],
            "district_en": row["district_en"],
            "district_ta": row["district_ta"],
            "stop_type": row["stop_type"],
            "facilities_en": row["facilities_en"],
            "facilities_ta": row["facilities_ta"],
            "travel_info_en": row["travel_info_en"],
            "travel_info_ta": row["travel_info_ta"],
            "aliases": aliases_by_stop[int(row["id"])],
            "routes": routes_by_stop[int(row["id"])],
            "source": row["source"],
            "is_verified": int(row["is_verified"]),
            "last_updated": row["last_updated"],
        }
        for row in rows
    ]


def _hydrate_routes(
    route_rows: list[sqlite3.Row],
    db: sqlite3.Connection,
    date_str: str | None = None,
) -> list[dict[str, Any]]:
    """Batch-load schedules, fares, and intermediate stops for route rows."""
    if not route_rows:
        return []

    route_ids = [int(r["id"]) for r in route_rows]
    ph = ",".join("?" for _ in route_ids)

    scheds_by_route: dict[int, list[dict[str, Any]]] = {rid: [] for rid in route_ids}
    for sr in db.execute(
        f"""
        SELECT s.*, f.fare_inr, f.is_verified AS fare_is_verified
        FROM bus_schedules s
        LEFT JOIN bus_fares f ON f.route_id = s.route_id AND LOWER(f.bus_type) = LOWER(s.bus_type)
        WHERE s.route_id IN ({ph})
        ORDER BY s.departure_time;
        """,
        tuple(route_ids),
    ).fetchall():
        if not _schedule_operates_on_date(sr["operating_days"], date_str):
            continue
        scheds_by_route[int(sr["route_id"])].append(
            {
                "id": int(sr["id"]),
                "service_number": sr["service_number"],
                "service_name_en": sr["service_name_en"],
                "service_name_ta": sr["service_name_ta"],
                "bus_type": sr["bus_type"],
                "departure_time": sr["departure_time"],
                "arrival_time": sr["arrival_time"],
                "operating_days": sr["operating_days"],
                "platform_info_en": sr["platform_info_en"],
                "platform_info_ta": sr["platform_info_ta"],
                "fare_inr": sr["fare_inr"],
                "fare_verified": bool(sr["fare_is_verified"] and sr["fare_inr"] is not None),
                "source": sr["source"],
                "is_verified": int(sr["is_verified"]),
                "last_updated": sr["last_updated"],
            }
        )

    fares_by_route: dict[int, list[dict[str, Any]]] = {rid: [] for rid in route_ids}
    for fr in db.execute(
        f"SELECT * FROM bus_fares WHERE route_id IN ({ph}) ORDER BY bus_type;",
        tuple(route_ids),
    ).fetchall():
        fares_by_route[int(fr["route_id"])].append(
            {
                "id": int(fr["id"]),
                "bus_type": fr["bus_type"],
                "fare_inr": fr["fare_inr"],
                "fare_available": fr["fare_inr"] is not None,
                "fare_verified": bool(fr["is_verified"] and fr["fare_inr"] is not None),
                "concession_note_en": fr["concession_note_en"],
                "concession_note_ta": fr["concession_note_ta"],
                "source": fr["source"],
                "is_verified": int(fr["is_verified"]),
                "last_updated": fr["last_updated"],
            }
        )

    stops_by_route: dict[int, list[dict[str, Any]]] = {rid: [] for rid in route_ids}
    for st in db.execute(
        f"""
        SELECT rs.route_id, rs.stop_order, rs.approx_offset_minutes,
               bs.code, bs.name_en, bs.name_ta, bs.district_en, bs.district_ta
        FROM route_stops rs
        JOIN bus_stops bs ON bs.id = rs.stop_id
        WHERE rs.route_id IN ({ph})
        ORDER BY rs.route_id, rs.stop_order;
        """,
        tuple(route_ids),
    ).fetchall():
        stops_by_route[int(st["route_id"])].append(
            {
                "stop_order": int(st["stop_order"]),
                "approx_offset_minutes": st["approx_offset_minutes"],
                "code": st["code"],
                "name_en": st["name_en"],
                "name_ta": st["name_ta"],
                "district_en": st["district_en"],
                "district_ta": st["district_ta"],
            }
        )

    results: list[dict[str, Any]] = []
    for route_row in route_rows:
        rid = int(route_row["id"])
        results.append(
            {
                "id": rid,
                "route_code": route_row["route_code"],
                "origin": {
                    "code": route_row["origin_code"],
                    "name_en": route_row["origin_name_en"],
                    "name_ta": route_row["origin_name_ta"],
                    "district_en": route_row["origin_district_en"],
                    "district_ta": route_row["origin_district_ta"],
                },
                "destination": {
                    "code": route_row["destination_code"],
                    "name_en": route_row["destination_name_en"],
                    "name_ta": route_row["destination_name_ta"],
                    "district_en": route_row["destination_district_en"],
                    "district_ta": route_row["destination_district_ta"],
                },
                "route_name_en": route_row["route_name_en"],
                "route_name_ta": route_row["route_name_ta"],
                "via_en": route_row["via_en"],
                "via_ta": route_row["via_ta"],
                "distance_km": route_row["distance_km"],
                "estimated_duration_en": route_row["estimated_duration_en"],
                "estimated_duration_ta": route_row["estimated_duration_ta"],
                "frequency_note_en": route_row["frequency_note_en"],
                "frequency_note_ta": route_row["frequency_note_ta"],
                "stops": stops_by_route[rid],
                "schedules": scheds_by_route[rid],
                "fares": fares_by_route[rid],
                "source": route_row["source"],
                "is_verified": int(route_row["is_verified"]),
                "last_updated": route_row["last_updated"],
            }
        )
    return results


_ROUTE_BASE_SELECT = """
    SELECT r.*,
           o.code AS origin_code, o.name_en AS origin_name_en, o.name_ta AS origin_name_ta,
           o.district_en AS origin_district_en, o.district_ta AS origin_district_ta,
           d.code AS destination_code, d.name_en AS destination_name_en, d.name_ta AS destination_name_ta,
           d.district_en AS destination_district_en, d.district_ta AS destination_district_ta
    FROM routes r
    JOIN bus_stops o ON o.id = r.origin_stop_id
    JOIN bus_stops d ON d.id = r.destination_stop_id
"""


def list_routes(
    limit: int | None = 50,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Return routes (up to limit when set) with hydrated schedules, fares, and stops."""
    db = conn or get_db()
    if limit is not None:
        rows = db.execute(f"{_ROUTE_BASE_SELECT} ORDER BY r.route_code LIMIT ?;", (limit,)).fetchall()
    else:
        rows = db.execute(f"{_ROUTE_BASE_SELECT} ORDER BY r.route_code;").fetchall()
    return _hydrate_routes(rows, db)


def search_routes(
    from_query: str | None = None,
    to_query: str | None = None,
    date_str: str | None = None,
    limit: int | None = 50,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Search routes by origin and/or destination (supports English, Tamil, and aliases)."""
    validated_date = validate_iso_date(date_str)
    db = conn or get_db()

    from_clean = (from_query or "").strip()
    to_clean = (to_query or "").strip()

    where_clauses: list[str] = []
    params: list[Any] = []

    if from_clean:
        from_ids = resolve_stop_ids(from_clean, conn=db, intercity_only=True)
        if not from_ids:
            return []
        placeholders = ",".join("?" for _ in from_ids)
        where_clauses.append(f"r.origin_stop_id IN ({placeholders})")
        params.extend(from_ids)

    if to_clean:
        to_ids = resolve_stop_ids(to_clean, conn=db, intercity_only=True)
        if not to_ids:
            return []
        placeholders = ",".join("?" for _ in to_ids)
        where_clauses.append(f"r.destination_stop_id IN ({placeholders})")
        params.extend(to_ids)

    sql = _ROUTE_BASE_SELECT
    if where_clauses:
        sql += " WHERE " + " AND ".join(where_clauses)
    sql += " ORDER BY r.route_code"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    sql += ";"

    rows = db.execute(sql, tuple(params)).fetchall()
    return _hydrate_routes(rows, db, date_str=validated_date)


def get_schedules(
    from_query: str | None = None,
    to_query: str | None = None,
    date_str: str | None = None,
    bus_type: str | None = None,
    limit: int | None = 60,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Query bus schedules filtered by optional origin, destination, date, and bus_type."""
    validated_date = validate_iso_date(date_str)
    db = conn or get_db()

    where_clauses: list[str] = []
    params: list[Any] = []

    if from_query and from_query.strip():
        from_ids = resolve_stop_ids(from_query.strip(), conn=db, intercity_only=True)
        if not from_ids:
            return []
        placeholders = ",".join("?" for _ in from_ids)
        where_clauses.append(f"r.origin_stop_id IN ({placeholders})")
        params.extend(from_ids)

    if to_query and to_query.strip():
        to_ids = resolve_stop_ids(to_query.strip(), conn=db, intercity_only=True)
        if not to_ids:
            return []
        placeholders = ",".join("?" for _ in to_ids)
        where_clauses.append(f"r.destination_stop_id IN ({placeholders})")
        params.extend(to_ids)

    if bus_type and bus_type.strip():
        where_clauses.append("LOWER(s.bus_type) LIKE ?")
        params.append(f"%{bus_type.strip().lower()}%")

    sql = """
        SELECT s.*,
               r.route_code, r.route_name_en, r.route_name_ta, r.via_en, r.via_ta,
               r.estimated_duration_en, r.estimated_duration_ta,
               o.name_en AS origin_name_en, o.name_ta AS origin_name_ta,
               d.name_en AS destination_name_en, d.name_ta AS destination_name_ta,
               f.fare_inr, f.is_verified AS fare_is_verified
        FROM bus_schedules s
        JOIN routes r ON r.id = s.route_id
        JOIN bus_stops o ON o.id = r.origin_stop_id
        JOIN bus_stops d ON d.id = r.destination_stop_id
        LEFT JOIN bus_fares f ON f.route_id = r.id AND LOWER(f.bus_type) = LOWER(s.bus_type)
    """
    if where_clauses:
        sql += " WHERE " + " AND ".join(where_clauses)
    sql += " ORDER BY s.departure_time, r.route_code;"

    rows = db.execute(sql, tuple(params)).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        if not _schedule_operates_on_date(row["operating_days"], validated_date):
            continue
        results.append(
            {
                "id": int(row["id"]),
                "route_code": row["route_code"],
                "route_name_en": row["route_name_en"],
                "route_name_ta": row["route_name_ta"],
                "origin_name_en": row["origin_name_en"],
                "origin_name_ta": row["origin_name_ta"],
                "destination_name_en": row["destination_name_en"],
                "destination_name_ta": row["destination_name_ta"],
                "via_en": row["via_en"],
                "via_ta": row["via_ta"],
                "service_number": row["service_number"],
                "service_name_en": row["service_name_en"],
                "service_name_ta": row["service_name_ta"],
                "bus_type": row["bus_type"],
                "departure_time": row["departure_time"],
                "arrival_time": row["arrival_time"],
                "operating_days": row["operating_days"],
                "platform_info_en": row["platform_info_en"],
                "platform_info_ta": row["platform_info_ta"],
                "fare_inr": row["fare_inr"],
                "fare_verified": bool(row["fare_is_verified"] and row["fare_inr"] is not None),
                "source": row["source"],
                "is_verified": int(row["is_verified"]),
                "last_updated": row["last_updated"],
            }
        )
        if limit is not None and len(results) >= limit:
            break
    return results


def get_fares(
    from_query: str | None = None,
    to_query: str | None = None,
    bus_type: str | None = None,
    limit: int | None = 50,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Query bus fares; when GTFS routes lack fare rows, report fare_inr=None honestly."""
    db = conn or get_db()
    where_clauses: list[str] = []
    params: list[Any] = []

    if from_query and from_query.strip():
        from_ids = resolve_stop_ids(from_query.strip(), conn=db, intercity_only=True)
        if not from_ids:
            return []
        placeholders = ",".join("?" for _ in from_ids)
        where_clauses.append(f"r.origin_stop_id IN ({placeholders})")
        params.extend(from_ids)

    if to_query and to_query.strip():
        to_ids = resolve_stop_ids(to_query.strip(), conn=db, intercity_only=True)
        if not to_ids:
            return []
        placeholders = ",".join("?" for _ in to_ids)
        where_clauses.append(f"r.destination_stop_id IN ({placeholders})")
        params.extend(to_ids)

    fare_where = list(where_clauses)
    fare_params = list(params)
    if bus_type and bus_type.strip():
        fare_where.append("LOWER(f.bus_type) LIKE ?")
        fare_params.append(f"%{bus_type.strip().lower()}%")

    sql = """
        SELECT f.*,
               r.route_code, r.route_name_en, r.route_name_ta, r.distance_km,
               o.name_en AS origin_name_en, o.name_ta AS origin_name_ta,
               d.name_en AS destination_name_en, d.name_ta AS destination_name_ta
        FROM bus_fares f
        JOIN routes r ON r.id = f.route_id
        JOIN bus_stops o ON o.id = r.origin_stop_id
        JOIN bus_stops d ON d.id = r.destination_stop_id
    """
    if fare_where:
        sql += " WHERE " + " AND ".join(fare_where)
    sql += " ORDER BY r.route_code, f.bus_type"
    if limit is not None:
        sql += " LIMIT ?"
        fare_params.append(limit)
    sql += ";"

    rows = db.execute(sql, tuple(fare_params)).fetchall()
    if rows:
        return [
            {
                "id": int(row["id"]),
                "route_code": row["route_code"],
                "route_name_en": row["route_name_en"],
                "route_name_ta": row["route_name_ta"],
                "origin_name_en": row["origin_name_en"],
                "origin_name_ta": row["origin_name_ta"],
                "destination_name_en": row["destination_name_en"],
                "destination_name_ta": row["destination_name_ta"],
                "distance_km": row["distance_km"],
                "bus_type": row["bus_type"],
                "fare_inr": row["fare_inr"],
                "fare_available": row["fare_inr"] is not None,
                "fare_verified": bool(row["is_verified"] and row["fare_inr"] is not None),
                "concession_note_en": row["concession_note_en"],
                "concession_note_ta": row["concession_note_ta"],
                "source": row["source"],
                "is_verified": int(row["is_verified"]),
                "last_updated": row["last_updated"],
            }
            for row in rows
        ]

    # When GTFS dataset has no fare table, surface matching route classes honestly with fare_inr=None
    sched_where = list(where_clauses)
    sched_params = list(params)
    if bus_type and bus_type.strip():
        sched_where.append("LOWER(s.bus_type) LIKE ?")
        sched_params.append(f"%{bus_type.strip().lower()}%")

    fallback_sql = """
        SELECT DISTINCT r.id, r.route_code, r.route_name_en, r.route_name_ta, r.distance_km,
               r.source, r.is_verified, r.last_updated,
               o.name_en AS origin_name_en, o.name_ta AS origin_name_ta,
               d.name_en AS destination_name_en, d.name_ta AS destination_name_ta,
               s.bus_type
        FROM bus_schedules s
        JOIN routes r ON r.id = s.route_id
        JOIN bus_stops o ON o.id = r.origin_stop_id
        JOIN bus_stops d ON d.id = r.destination_stop_id
    """
    if sched_where:
        fallback_sql += " WHERE " + " AND ".join(sched_where)
    fallback_sql += " ORDER BY r.route_code, s.bus_type"
    if limit is not None:
        fallback_sql += " LIMIT ?"
        sched_params.append(limit)
    fallback_sql += ";"

    fallback_rows = db.execute(fallback_sql, tuple(sched_params)).fetchall()
    return [
        {
            "id": int(row["id"]),
            "route_code": row["route_code"],
            "route_name_en": row["route_name_en"],
            "route_name_ta": row["route_name_ta"],
            "origin_name_en": row["origin_name_en"],
            "origin_name_ta": row["origin_name_ta"],
            "destination_name_en": row["destination_name_en"],
            "destination_name_ta": row["destination_name_ta"],
            "distance_km": row["distance_km"],
            "bus_type": row["bus_type"],
            "fare_inr": None,
            "fare_available": False,
            "fare_verified": False,
            "concession_note_en": "Fare data is not included in this GTFS timetable dataset; check the official TNSTC portal.",
            "concession_note_ta": "இந்த GTFS கால அட்டவணை தரவில் கட்டண விவரம் இல்லை; அதிகாரப்பூர்வ TNSTC இணையதளத்தில் சரிபார்க்கவும்.",
            "source": row["source"],
            "is_verified": int(row["is_verified"]),
            "last_updated": row["last_updated"],
        }
        for row in fallback_rows
    ]


def search_faqs(
    query: str | None = None,
    category: str | None = None,
    limit: int = 8,
    conn: sqlite3.Connection | None = None,
) -> list[dict[str, Any]]:
    """Search bilingual FAQs by keyword overlap or category."""
    db = conn or get_db()
    sql = "SELECT * FROM faqs"
    where_clauses: list[str] = []
    params: list[Any] = []

    if category and category.strip():
        where_clauses.append("LOWER(category) = ?")
        params.append(category.strip().lower())

    if where_clauses:
        sql += " WHERE " + " AND ".join(where_clauses)
    sql += " ORDER BY faq_code;"

    rows = db.execute(sql, tuple(params)).fetchall()
    items = [
        {
            "id": int(row["id"]),
            "faq_code": row["faq_code"],
            "category": row["category"],
            "question_en": row["question_en"],
            "question_ta": row["question_ta"],
            "answer_en": row["answer_en"],
            "answer_ta": row["answer_ta"],
            "keywords": row["keywords"],
            "source": row["source"],
            "is_verified": int(row["is_verified"]),
            "last_updated": row["last_updated"],
        }
        for row in rows
    ]

    cleaned = (query or "").strip().lower()
    if not cleaned:
        return items[:limit]

    terms = [tok for tok in cleaned.replace("?", " ").replace(",", " ").split() if len(tok) > 1]
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in items:
        haystack = " ".join(
            [
                item["question_en"].lower(),
                item["question_ta"].lower(),
                item["answer_en"].lower(),
                item["answer_ta"].lower(),
                item["keywords"].lower(),
                item["category"].lower(),
            ]
        )
        score = sum(1 for term in terms if term in haystack)
        if score > 0:
            scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [pair[1] for pair in scored[:limit]]


def get_corporations_metadata(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Return TNSTC/SETC corporations, bus types metadata, and agency contacts."""
    db = conn or get_db()
    divisions = [dict(r) for r in db.execute("SELECT * FROM bus_divisions ORDER BY corporation_id;").fetchall()]
    bus_types_info = [dict(r) for r in db.execute("SELECT * FROM bus_types_info ORDER BY type_id;").fetchall()]
    contacts = [dict(r) for r in db.execute("SELECT * FROM agency_contacts ORDER BY contact_id;").fetchall()]
    return {
        "divisions": divisions,
        "bus_types": bus_types_info,
        "contacts": contacts,
    }


def save_contact_message(
    name: str,
    email: str,
    subject: str,
    message: str,
    language: str = "en",
    conn: sqlite3.Connection | None = None,
) -> int:
    """Persist a validated contact form submission in SQLite and return its ID."""
    db = conn or get_db()
    cursor = db.execute(
        """
        INSERT INTO contact_messages (name, email, subject, message, language)
        VALUES (?, ?, ?, ?, ?);
        """,
        (name, email, subject, message, language),
    )
    db.commit()
    return int(cursor.lastrowid)
