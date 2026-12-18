"""Idempotent database initializer and seed loader for TNSTC AI.

Combines:
1. Uploaded `bus.zip` GTFS dataset in `database/seed/gtfs/` (171 TNSTC/SETC hubs, 940 routes, 3,424 trips)
2. Uploaded `TNSTC_COMPLETE_DATASET` enrichments in `database/seed/complete/` (shape-derived distances,
   intermediate stop timings, 3,831 Chennai MTC stops, 7 corporations, 9 bus classes, agency contacts)
3. Bilingual Tamil aliases (`tamil_aliases.json`), rich terminal metadata (`stops.json`), and 18 FAQs (`faqs.json`).

Run directly from project root:
    python -m database.seed_data
"""

from __future__ import annotations

import csv
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import Config  # noqa: E402
from database.db import db_session, get_database_path, init_db  # noqa: E402

logger = logging.getLogger(__name__)


def normalize_place_text(value: str) -> str:
    """Normalize English/Tamil place names for case-insensitive alias lookup."""
    return " ".join(value.strip().casefold().split())


def _load_seed_json(seed_dir: Path, filename: str) -> dict[str, Any]:
    """Load and parse a JSON seed file."""
    file_path = seed_dir / filename
    if not file_path.exists():
        raise FileNotFoundError(f"Seed file not found: {file_path}")
    return json.loads(file_path.read_text(encoding="utf-8"))


def _read_csv_rows(path: Path) -> list[dict[str, str]]:
    """Read a UTF-8 CSV/TXT file into a list of dictionaries."""
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _format_gtfs_time_hm(raw_time: str) -> str:
    """Convert GTFS HH:MM:SS (including >=24:00:00) into readable HH:MM."""
    parts = (raw_time or "").strip().split(":")
    if len(parts) < 2:
        return raw_time.strip()
    try:
        hour = int(parts[0])
        minute = int(parts[1])
        day_offset = hour // 24
        norm_hour = hour % 24
        if day_offset > 0:
            return f"{norm_hour:02d}:{minute:02d} (+{day_offset}d)"
        return f"{norm_hour:02d}:{minute:02d}"
    except ValueError:
        return raw_time.strip()[:5]


def _gtfs_seconds(raw_time: str) -> int | None:
    """Parse GTFS HH:MM:SS into seconds since service midnight."""
    parts = (raw_time or "").strip().split(":")
    if len(parts) < 2:
        return None
    try:
        h = int(parts[0])
        m = int(parts[1])
        s = int(parts[2]) if len(parts) > 2 else 0
        return h * 3600 + m * 60 + s
    except ValueError:
        return None


def _compute_duration_label(dep_raw: str, arr_raw: str) -> tuple[str, str]:
    """Compute human-readable duration in English and Tamil from GTFS departure/arrival."""
    dep_sec = _gtfs_seconds(dep_raw)
    arr_sec = _gtfs_seconds(arr_raw)
    if dep_sec is None or arr_sec is None:
        return "", ""
    diff = arr_sec - dep_sec
    if diff < 0:
        diff += 86400
    total_mins = diff // 60
    hours, mins = divmod(total_mins, 60)
    if hours and mins:
        return f"{hours}h {mins}m", f"{hours} மணி {mins} நிமிடம்"
    if hours:
        return f"{hours}h", f"{hours} மணி"
    return f"{mins}m", f"{mins} நிமிடம்"


def _calendar_operating_days(cal_row: dict[str, str] | None) -> str:
    """Convert a GTFS calendar.txt row into an operating_days string."""
    if not cal_row:
        return "Daily"
    day_cols = [
        ("monday", "Mon"),
        ("tuesday", "Tue"),
        ("wednesday", "Wed"),
        ("thursday", "Thu"),
        ("friday", "Fri"),
        ("saturday", "Sat"),
        ("sunday", "Sun"),
    ]
    active = [abbr for col, abbr in day_cols if cal_row.get(col, "0").strip() == "1"]
    if len(active) == 7 or not active:
        return "Daily"
    return ",".join(active)


def _format_feed_date(yyyymmdd: str) -> str:
    """Convert YYYYMMDD into YYYY-MM-DD."""
    cleaned = (yyyymmdd or "").strip()
    if len(cleaned) == 8 and cleaned.isdigit():
        try:
            return datetime.strptime(cleaned, "%Y%m%d").strftime("%Y-%m-%d")
        except ValueError:
            pass
    return cleaned or "2026-11-21"


def _parse_int_or_none(value: str | None) -> int | None:
    """Parse float/int string into rounded integer, or return None."""
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        return round(float(raw))
    except ValueError:
        return None


def _seed_faqs(conn: Any, seed_dir: Path) -> int:
    """Upsert bilingual FAQs from database/seed/faqs.json."""
    faqs_payload = _load_seed_json(seed_dir, "faqs.json")
    count = 0
    for faq in faqs_payload.get("faqs", []):
        conn.execute(
            """
            INSERT INTO faqs (
                faq_code, category, question_en, question_ta,
                answer_en, answer_ta, keywords,
                source, is_verified, last_updated
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(faq_code) DO UPDATE SET
                category = excluded.category,
                question_en = excluded.question_en,
                question_ta = excluded.question_ta,
                answer_en = excluded.answer_en,
                answer_ta = excluded.answer_ta,
                keywords = excluded.keywords,
                source = excluded.source,
                is_verified = excluded.is_verified,
                last_updated = excluded.last_updated;
            """,
            (
                faq["faq_code"],
                faq["category"],
                faq["question_en"],
                faq["question_ta"],
                faq["answer_en"],
                faq["answer_ta"],
                faq.get("keywords", ""),
                faq["source"],
                int(faq.get("is_verified", 0)),
                faq["last_updated"],
            ),
        )
        count += 1
    return count


def _seed_complete_metadata(conn: Any, complete_dir: Path) -> dict[str, int]:
    """Load bus divisions, bus types, and agency contact records from TNSTC_COMPLETE_DATASET."""
    conn.execute("DELETE FROM bus_divisions;")
    conn.execute("DELETE FROM bus_types_info;")
    conn.execute("DELETE FROM agency_contacts;")

    div_rows = _read_csv_rows(complete_dir / "bus_divisions.csv")
    type_rows = _read_csv_rows(complete_dir / "bus_types.csv")
    contact_rows = _read_csv_rows(complete_dir / "contact_information.csv")

    if div_rows:
        conn.executemany(
            """
            INSERT INTO bus_divisions (
                corporation_id, corporation_name, corporation_group,
                website, routes_in_feed, source, is_verified, last_updated
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, ?);
            """,
            [
                (
                    r["corporation_id"].strip(),
                    r["corporation_name"].strip(),
                    r.get("corporation_group", "").strip(),
                    r.get("website", "").strip(),
                    _parse_int_or_none(r.get("routes_in_feed")) or 0,
                    r.get("source_name", "reclaim.city TNSTC/SETC GTFS").strip(),
                    r.get("last_verified_date", "2026-12-17").strip(),
                )
                for r in div_rows
            ],
        )

    if type_rows:
        conn.executemany(
            """
            INSERT INTO bus_types_info (
                type_id, bus_type, ac_category, routes_in_feed,
                corporations, source, is_verified, last_updated
            )
            VALUES (?, ?, ?, ?, ?, ?, 0, ?);
            """,
            [
                (
                    r["type_id"].strip(),
                    r["bus_type"].strip(),
                    r.get("ac", "").strip(),
                    _parse_int_or_none(r.get("routes_in_feed")) or 0,
                    r.get("corporations", "").strip(),
                    r.get("source_name", "reclaim.city TNSTC/SETC GTFS").strip(),
                    r.get("last_verified_date", "2026-12-17").strip(),
                )
                for r in type_rows
            ],
        )

    if contact_rows:
        conn.executemany(
            """
            INSERT INTO agency_contacts (
                contact_id, organisation, contact_type, value,
                source, is_verified, last_updated
            )
            VALUES (?, ?, ?, ?, ?, 0, ?);
            """,
            [
                (
                    r["contact_id"].strip(),
                    r["organisation"].strip(),
                    r.get("contact_type", "Website").strip(),
                    r.get("value", "").strip(),
                    r.get("source_name", "GTFS agency.txt").strip(),
                    r.get("last_verified_date", "2026-12-17").strip(),
                )
                for r in contact_rows
            ],
        )

    return {
        "bus_divisions": len(div_rows),
        "bus_types_info": len(type_rows),
        "agency_contacts": len(contact_rows),
    }


def _seed_from_gtfs_and_complete(conn: Any, seed_dir: Path, gtfs_dir: Path) -> dict[str, int]:
    """Load combined GTFS + TNSTC_COMPLETE_DATASET + legacy stops.json/tamil_aliases/faqs."""
    complete_dir = seed_dir / "complete"

    agencies = {r["agency_id"]: r for r in _read_csv_rows(gtfs_dir / "agency.txt")}
    calendars = {r["service_id"]: r for r in _read_csv_rows(gtfs_dir / "calendar.txt")}
    feed_rows = _read_csv_rows(gtfs_dir / "feed_info.txt")
    feed_meta = feed_rows[0] if feed_rows else {}

    feed_pub = feed_meta.get(
        "feed_publisher_name",
        "reclaim.city (unofficial, from TNSTC/SETC public booking timetables)",
    )
    feed_version = _format_feed_date(feed_meta.get("feed_version", "20261121"))
    source_label = f"{feed_pub} [GTFS v{feed_version}]"

    # Enrichments from TNSTC_COMPLETE_DATASET/master_data
    complete_routes = {
        r["route_id"].strip(): r for r in _read_csv_rows(complete_dir / "all_routes.csv")
    }
    complete_schedules = {
        r["schedule_id"].strip(): r for r in _read_csv_rows(complete_dir / "bus_schedules.csv")
    }
    mtc_stops = _read_csv_rows(complete_dir / "chennai_mtc_stops.csv")

    # Enrichments from old seed files (tamil_aliases.json + stops.json rich terminal notes)
    tamil_map_path = seed_dir / "tamil_aliases.json"
    tamil_map: dict[str, Any] = {}
    if tamil_map_path.exists():
        tamil_map = json.loads(tamil_map_path.read_text(encoding="utf-8"))

    rich_stop_notes: dict[str, dict[str, str]] = {}
    stops_json_path = seed_dir / "stops.json"
    if stops_json_path.exists():
        for st_item in json.loads(stops_json_path.read_text(encoding="utf-8")).get("stops", []):
            rich_stop_notes[normalize_place_text(st_item["name_en"])] = st_item
            for al in st_item.get("aliases", []):
                rich_stop_notes.setdefault(normalize_place_text(al["alias"]), st_item)

    gtfs_stops = _read_csv_rows(gtfs_dir / "stops.txt")
    gtfs_routes = _read_csv_rows(gtfs_dir / "routes.txt")
    gtfs_trips = _read_csv_rows(gtfs_dir / "trips.txt")
    gtfs_stop_times = _read_csv_rows(gtfs_dir / "stop_times.txt")

    stop_times_by_trip: dict[str, list[dict[str, str]]] = {}
    for st in gtfs_stop_times:
        stop_times_by_trip.setdefault(st["trip_id"], []).append(st)
    for trip_id in stop_times_by_trip:
        stop_times_by_trip[trip_id].sort(key=lambda item: int(item["stop_sequence"]))

    trips_by_route: dict[str, list[dict[str, str]]] = {}
    for trip in gtfs_trips:
        trips_by_route.setdefault(trip["route_id"], []).append(trip)

    # Clear transport tables cleanly; preserve chat_messages and contact_messages
    conn.execute("DELETE FROM bus_fares;")
    conn.execute("DELETE FROM bus_schedules;")
    conn.execute("DELETE FROM route_stops;")
    conn.execute("DELETE FROM routes;")
    conn.execute("DELETE FROM place_aliases;")
    conn.execute("DELETE FROM bus_stops;")

    counts = {
        "bus_stops": 0,
        "place_aliases": 0,
        "routes": 0,
        "route_stops": 0,
        "bus_schedules": 0,
        "bus_fares": 0,
        "faqs": 0,
    }

    # 1. Batch-insert 171 GTFS intercity stops + 3,831 Chennai MTC city stops
    stop_rows_to_insert: list[tuple[Any, ...]] = []
    alias_specs: list[tuple[str, str, str, str, str]] = []  # (code, alias, lang, source, updated)
    stop_name_by_code: dict[str, dict[str, str]] = {}

    for st in gtfs_stops:
        code = st["stop_id"].strip()
        name_en = st["stop_name"].strip()
        lat = st.get("stop_lat", "").strip()
        lon = st.get("stop_lon", "").strip()
        ta_entry = tamil_map.get(name_en, {}) if isinstance(tamil_map.get(name_en), dict) else {}
        name_ta = ta_entry.get("name_ta") or name_en

        rich = rich_stop_notes.get(normalize_place_text(name_en))
        district_en = rich["district_en"] if rich else name_en
        district_ta = rich["district_ta"] if rich else name_ta

        facilities_en = f"GTFS Stop ID: {code}" + (f" • Coordinates: {lat}, {lon}" if lat and lon else "")
        if rich and rich.get("facilities_en"):
            facilities_en = f"{facilities_en} • {rich['facilities_en']}"
        facilities_ta = f"GTFS நிறுத்த எண்: {code}" + (f" • ஆயத்தொலைவு: {lat}, {lon}" if lat and lon else "")
        if rich and rich.get("facilities_ta"):
            facilities_ta = f"{facilities_ta} • {rich['facilities_ta']}"

        travel_en = (
            rich["travel_info_en"]
            if rich and rich.get("travel_info_en")
            else "Intercity TNSTC/SETC hub from GTFS timetable feed. Verify boarding bay on official portal."
        )
        travel_ta = (
            rich["travel_info_ta"]
            if rich and rich.get("travel_info_ta")
            else "GTFS கால அட்டவணை தரவில் உள்ள TNSTC/SETC பேருந்து நிலையம்."
        )

        stop_rows_to_insert.append(
            (
                code,
                name_en,
                name_ta,
                district_en,
                district_ta,
                "GTFS Bus Stop",
                facilities_en,
                facilities_ta,
                travel_en,
                travel_ta,
                source_label,
                feed_version,
            )
        )
        stop_name_by_code[code] = {"en": name_en, "ta": name_ta}

        alias_candidates: list[tuple[str, str]] = [(name_en, "en"), (name_ta, "ta")]
        for extra in ta_entry.get("aliases", []):
            lang_hint = "ta" if any("\u0B80" <= ch <= "\u0BFF" for ch in extra) else "en"
            alias_candidates.append((extra, lang_hint))
        for alias_text, alias_lang in alias_candidates:
            alias_specs.append((code, alias_text, alias_lang, source_label, feed_version))

    # Add Chennai MTC stops (prefixed code MTC-<stop_id> to guarantee uniqueness)
    for mtc in mtc_stops:
        raw_id = mtc["stop_id"].strip()
        code = f"MTC-{raw_id}"
        name_en = mtc["stop_name"].strip()
        if not name_en:
            continue
        lat = mtc.get("stop_lat", "").strip()
        lon = mtc.get("stop_lon", "").strip()
        mtc_src = mtc.get("source_name", "reclaim.city Chennai MTC GTFS (third-party)").strip()
        mtc_date = mtc.get("download_date", "2026-12-17").strip() or "2026-12-17"

        stop_rows_to_insert.append(
            (
                code,
                name_en,
                name_en,
                "Chennai Metropolitan (MTC Local Stop)",
                "சென்னை பெருநகரம் (MTC நகர நிறுத்தம்)",
                "Chennai MTC Bus Stop",
                f"MTC Stop ID: {raw_id}" + (f" • Coordinates: {lat}, {lon}" if lat and lon else ""),
                f"MTC நிறுத்த எண்: {raw_id}" + (f" • ஆயத்தொலைவு: {lat}, {lon}" if lat and lon else ""),
                "Local Chennai MTC city stop from TNSTC_COMPLETE_DATASET (not an intercity TNSTC/SETC terminus).",
                "சென்னை மாநகரப் போக்குவரத்துக் கழக (MTC) உள்ளூர் பேருந்து நிறுத்தம்.",
                mtc_src,
                mtc_date,
            )
        )
        alias_specs.append((code, name_en, "en", mtc_src, mtc_date))

    conn.executemany(
        """
        INSERT INTO bus_stops (
            code, name_en, name_ta, district_en, district_ta,
            stop_type, facilities_en, facilities_ta,
            travel_info_en, travel_info_ta,
            source, is_verified, last_updated
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?);
        """,
        stop_rows_to_insert,
    )
    counts["bus_stops"] = len(stop_rows_to_insert)

    stop_id_by_code = {
        row["code"]: int(row["id"])
        for row in conn.execute("SELECT id, code FROM bus_stops;").fetchall()
    }

    alias_rows_to_insert: list[tuple[Any, ...]] = []
    seen_alias_keys: set[tuple[int, str]] = set()
    for code, alias_text, alias_lang, al_src, al_date in alias_specs:
        sid = stop_id_by_code.get(code)
        if sid is None:
            continue
        cleaned = alias_text.strip()
        norm = normalize_place_text(cleaned)
        if not norm or (sid, norm) in seen_alias_keys:
            continue
        seen_alias_keys.add((sid, norm))
        alias_rows_to_insert.append((sid, cleaned, norm, alias_lang, al_src, al_date))

    conn.executemany(
        """
        INSERT INTO place_aliases (
            stop_id, alias, alias_normalized, language,
            source, is_verified, last_updated
        )
        VALUES (?, ?, ?, ?, ?, 0, ?);
        """,
        alias_rows_to_insert,
    )
    counts["place_aliases"] = len(alias_rows_to_insert)

    # 2. Insert GTFS routes enriched with shape-derived distances from all_routes.csv
    route_stops_to_insert: list[tuple[Any, ...]] = []
    schedules_to_insert: list[tuple[Any, ...]] = []

    for r in gtfs_routes:
        route_code = r["route_id"].strip()
        agency_id = r.get("agency_id", "TNSTC").strip()
        agency_name = agencies.get(agency_id, {}).get("agency_name", agency_id)
        short_name = r.get("route_short_name", "").strip()
        long_name = r.get("route_long_name", route_code).strip()
        raw_desc = r.get("route_desc", "").strip()
        bus_classes = raw_desc.removeprefix("Class:").strip() or "Intercity Bus"

        route_trips = trips_by_route.get(route_code, [])
        if not route_trips:
            continue

        rep_trip = max(route_trips, key=lambda t: len(stop_times_by_trip.get(t["trip_id"], [])))
        rep_sts = stop_times_by_trip.get(rep_trip["trip_id"], [])
        if len(rep_sts) < 2:
            continue

        origin_code = rep_sts[0]["stop_id"].strip()
        dest_code = rep_sts[-1]["stop_id"].strip()
        if origin_code not in stop_id_by_code or dest_code not in stop_id_by_code:
            continue

        origin_names = stop_name_by_code[origin_code]
        dest_names = stop_name_by_code[dest_code]
        via_codes = [s["stop_id"].strip() for s in rep_sts[1:-1] if s["stop_id"].strip() in stop_name_by_code]
        via_en = ", ".join(stop_name_by_code[c]["en"] for c in via_codes)
        via_ta = ", ".join(stop_name_by_code[c]["ta"] for c in via_codes)

        comp_route = complete_routes.get(route_code, {})
        distance_km = _parse_int_or_none(comp_route.get("distance_km_shape_derived"))
        dur_en, dur_ta = _compute_duration_label(rep_sts[0]["departure_time"], rep_sts[-1]["arrival_time"])

        route_name_en = f"{long_name} ({agency_id} {short_name})".strip()
        route_name_ta = f"{origin_names['ta']} – {dest_names['ta']} ({agency_id} {short_name})".strip()
        dist_note = " • Shape-derived approx distance" if distance_km is not None else ""
        freq_en = (
            f"{len(route_trips)} scheduled trip(s) • Operator: {agency_name} • Classes: {bus_classes}{dist_note}"
        )
        freq_ta = f"{len(route_trips)} சேவை(கள்) • இயக்கம்: {agency_id} • வகைகள்: {bus_classes}"

        r_cursor = conn.execute(
            """
            INSERT INTO routes (
                route_code, origin_stop_id, destination_stop_id,
                route_name_en, route_name_ta, via_en, via_ta,
                distance_km, estimated_duration_en, estimated_duration_ta,
                frequency_note_en, frequency_note_ta,
                source, is_verified, last_updated
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?);
            """,
            (
                route_code,
                stop_id_by_code[origin_code],
                stop_id_by_code[dest_code],
                route_name_en,
                route_name_ta,
                via_en,
                via_ta,
                distance_km,
                dur_en,
                dur_ta,
                freq_en,
                freq_ta,
                source_label,
                feed_version,
            ),
        )
        db_route_id = int(r_cursor.lastrowid)
        counts["routes"] += 1

        first_sec = _gtfs_seconds(rep_sts[0]["departure_time"]) or 0
        for st_row in rep_sts:
            st_code = st_row["stop_id"].strip()
            if st_code not in stop_id_by_code:
                continue
            cur_sec = _gtfs_seconds(st_row["departure_time"])
            offset_mins = ((cur_sec - first_sec) // 60) if cur_sec is not None else None
            if offset_mins is not None and offset_mins < 0:
                offset_mins += 1440
            route_stops_to_insert.append(
                (
                    db_route_id,
                    stop_id_by_code[st_code],
                    int(st_row["stop_sequence"]),
                    offset_mins,
                    source_label,
                    feed_version,
                )
            )

        seen_sched_keys: set[tuple[str, str]] = set()
        for trip in route_trips:
            t_sts = stop_times_by_trip.get(trip["trip_id"], [])
            if not t_sts:
                continue
            dep_hm = _format_gtfs_time_hm(t_sts[0]["departure_time"])
            arr_hm = _format_gtfs_time_hm(t_sts[-1]["arrival_time"])
            svc_num = (trip.get("trip_short_name") or trip["trip_id"]).strip()
            if (svc_num, dep_hm) in seen_sched_keys:
                svc_num = f"{svc_num} ({trip['trip_id'][:10]})"
            seen_sched_keys.add((svc_num, dep_hm))

            op_days = _calendar_operating_days(calendars.get(trip.get("service_id", "daily")))
            headsign = (trip.get("trip_headsign") or dest_names["en"]).strip()
            svc_name_en = f"{agency_id} {short_name} toward {headsign}".strip()
            svc_name_ta = f"{agency_id} {short_name} → {dest_names['ta']}".strip()

            comp_sched = complete_schedules.get(trip["trip_id"], {})
            inter_timings = comp_sched.get("intermediate_stop_timings", "").strip()
            platform_en = agency_name + (f" • Stops: {inter_timings}" if inter_timings else "")
            platform_ta = agency_id + (f" • நிறுத்த நேரங்கள்: {inter_timings}" if inter_timings else "")

            schedules_to_insert.append(
                (
                    db_route_id,
                    svc_num,
                    svc_name_en,
                    svc_name_ta,
                    bus_classes,
                    dep_hm,
                    arr_hm,
                    op_days,
                    platform_en,
                    platform_ta,
                    source_label,
                    feed_version,
                )
            )

    conn.executemany(
        """
        INSERT INTO route_stops (
            route_id, stop_id, stop_order, approx_offset_minutes,
            source, is_verified, last_updated
        )
        VALUES (?, ?, ?, ?, ?, 0, ?);
        """,
        route_stops_to_insert,
    )
    counts["route_stops"] = len(route_stops_to_insert)

    conn.executemany(
        """
        INSERT INTO bus_schedules (
            route_id, service_number, service_name_en, service_name_ta,
            bus_type, departure_time, arrival_time, operating_days,
            platform_info_en, platform_info_ta,
            source, is_verified, last_updated
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?);
        """,
        schedules_to_insert,
    )
    counts["bus_schedules"] = len(schedules_to_insert)

    if complete_dir.exists():
        counts.update(_seed_complete_metadata(conn, complete_dir))

    counts["faqs"] = _seed_faqs(conn, seed_dir)
    return counts


def _seed_from_json_fallback(conn: Any, seed_dir: Path) -> dict[str, int]:
    """Load lightweight JSON seed files when GTFS directory is not present."""
    stops_payload = _load_seed_json(seed_dir, "stops.json")
    routes_payload = _load_seed_json(seed_dir, "routes.json")
    schedules_payload = _load_seed_json(seed_dir, "schedules.json")
    fares_payload = _load_seed_json(seed_dir, "fares.json")

    counts = {
        "bus_stops": 0,
        "place_aliases": 0,
        "routes": 0,
        "route_stops": 0,
        "bus_schedules": 0,
        "bus_fares": 0,
        "faqs": 0,
    }

    stop_id_by_code: dict[str, int] = {}
    for stop in stops_payload.get("stops", []):
        conn.execute(
            """
            INSERT INTO bus_stops (
                code, name_en, name_ta, district_en, district_ta,
                stop_type, facilities_en, facilities_ta,
                travel_info_en, travel_info_ta,
                source, is_verified, last_updated
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                name_en = excluded.name_en, name_ta = excluded.name_ta,
                district_en = excluded.district_en, district_ta = excluded.district_ta,
                stop_type = excluded.stop_type, facilities_en = excluded.facilities_en,
                facilities_ta = excluded.facilities_ta, travel_info_en = excluded.travel_info_en,
                travel_info_ta = excluded.travel_info_ta, source = excluded.source,
                is_verified = excluded.is_verified, last_updated = excluded.last_updated;
            """,
            (
                stop["code"],
                stop["name_en"],
                stop["name_ta"],
                stop["district_en"],
                stop["district_ta"],
                stop.get("stop_type", "Bus Stand"),
                stop.get("facilities_en", ""),
                stop.get("facilities_ta", ""),
                stop.get("travel_info_en", ""),
                stop.get("travel_info_ta", ""),
                stop["source"],
                int(stop.get("is_verified", 0)),
                stop["last_updated"],
            ),
        )
        row = conn.execute("SELECT id FROM bus_stops WHERE code = ?;", (stop["code"],)).fetchone()
        stop_id = int(row["id"])
        stop_id_by_code[stop["code"]] = stop_id
        counts["bus_stops"] += 1

    counts["faqs"] = _seed_faqs(conn, seed_dir)
    return counts


def seed_database(db_path: str | None = None, seed_dir: Path | None = None) -> dict[str, int]:
    """Initialize schema and idempotently seed SQLite from combined GTFS + complete dataset."""
    resolved_db = get_database_path(db_path)
    resolved_seed_dir = seed_dir or Config.SEED_DIR
    gtfs_dir = resolved_seed_dir / "gtfs"

    init_db(resolved_db)

    with db_session(resolved_db) as conn:
        if (gtfs_dir / "stops.txt").exists() and (gtfs_dir / "routes.txt").exists():
            counts = _seed_from_gtfs_and_complete(conn, resolved_seed_dir, gtfs_dir)
        else:
            counts = _seed_from_json_fallback(conn, resolved_seed_dir)

    logger.info("Database seeded idempotently: %s", counts)
    return counts


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    summary = seed_database()
    logger.info("Seeding finished successfully: %s", summary)
