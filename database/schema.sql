-- TNSTC AI Database Schema (SQLite)
-- All transport tables include source, is_verified (0/1), and last_updated
-- to enforce strict data provenance and prevent unverified claims.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS bus_stops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,
    name_en TEXT NOT NULL,
    name_ta TEXT NOT NULL,
    district_en TEXT NOT NULL,
    district_ta TEXT NOT NULL,
    stop_type TEXT NOT NULL DEFAULT 'Bus Stand',
    facilities_en TEXT NOT NULL DEFAULT '',
    facilities_ta TEXT NOT NULL DEFAULT '',
    travel_info_en TEXT NOT NULL DEFAULT '',
    travel_info_ta TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS place_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stop_id INTEGER NOT NULL,
    alias TEXT NOT NULL,
    alias_normalized TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL,
    FOREIGN KEY (stop_id) REFERENCES bus_stops(id) ON DELETE CASCADE,
    UNIQUE(stop_id, alias_normalized)
);

CREATE TABLE IF NOT EXISTS routes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_code TEXT NOT NULL UNIQUE,
    origin_stop_id INTEGER NOT NULL,
    destination_stop_id INTEGER NOT NULL,
    route_name_en TEXT NOT NULL,
    route_name_ta TEXT NOT NULL,
    via_en TEXT NOT NULL DEFAULT '',
    via_ta TEXT NOT NULL DEFAULT '',
    distance_km INTEGER,
    estimated_duration_en TEXT NOT NULL DEFAULT '',
    estimated_duration_ta TEXT NOT NULL DEFAULT '',
    frequency_note_en TEXT NOT NULL DEFAULT '',
    frequency_note_ta TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL,
    FOREIGN KEY (origin_stop_id) REFERENCES bus_stops(id) ON DELETE CASCADE,
    FOREIGN KEY (destination_stop_id) REFERENCES bus_stops(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS route_stops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id INTEGER NOT NULL,
    stop_id INTEGER NOT NULL,
    stop_order INTEGER NOT NULL,
    approx_offset_minutes INTEGER,
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL,
    FOREIGN KEY (route_id) REFERENCES routes(id) ON DELETE CASCADE,
    FOREIGN KEY (stop_id) REFERENCES bus_stops(id) ON DELETE CASCADE,
    UNIQUE(route_id, stop_order)
);

CREATE TABLE IF NOT EXISTS bus_schedules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id INTEGER NOT NULL,
    service_number TEXT NOT NULL,
    service_name_en TEXT NOT NULL,
    service_name_ta TEXT NOT NULL,
    bus_type TEXT NOT NULL,
    departure_time TEXT NOT NULL,
    arrival_time TEXT NOT NULL DEFAULT '',
    operating_days TEXT NOT NULL DEFAULT 'Daily',
    platform_info_en TEXT NOT NULL DEFAULT '',
    platform_info_ta TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL,
    FOREIGN KEY (route_id) REFERENCES routes(id) ON DELETE CASCADE,
    UNIQUE(route_id, service_number, departure_time)
);

CREATE TABLE IF NOT EXISTS bus_fares (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    route_id INTEGER NOT NULL,
    bus_type TEXT NOT NULL,
    fare_inr REAL,
    concession_note_en TEXT NOT NULL DEFAULT '',
    concession_note_ta TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL,
    FOREIGN KEY (route_id) REFERENCES routes(id) ON DELETE CASCADE,
    UNIQUE(route_id, bus_type)
);

CREATE TABLE IF NOT EXISTS faqs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    faq_code TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    question_en TEXT NOT NULL,
    question_ta TEXT NOT NULL,
    answer_en TEXT NOT NULL,
    answer_ta TEXT NOT NULL,
    keywords TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS contact_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    email TEXT NOT NULL,
    subject TEXT NOT NULL,
    message TEXT NOT NULL,
    language TEXT NOT NULL DEFAULT 'en',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS bus_divisions (
    corporation_id TEXT PRIMARY KEY,
    corporation_name TEXT NOT NULL,
    corporation_group TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    routes_in_feed INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bus_types_info (
    type_id TEXT PRIMARY KEY,
    bus_type TEXT NOT NULL,
    ac_category TEXT NOT NULL DEFAULT '',
    routes_in_feed INTEGER NOT NULL DEFAULT 0,
    corporations TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agency_contacts (
    contact_id TEXT PRIMARY KEY,
    organisation TEXT NOT NULL,
    contact_type TEXT NOT NULL,
    value TEXT NOT NULL,
    source TEXT NOT NULL,
    is_verified INTEGER NOT NULL DEFAULT 0 CHECK (is_verified IN (0, 1)),
    last_updated TEXT NOT NULL
);

-- Indexes for fast lookups
CREATE INDEX IF NOT EXISTS idx_bus_stops_name_en ON bus_stops(name_en);
CREATE INDEX IF NOT EXISTS idx_bus_stops_name_ta ON bus_stops(name_ta);
CREATE INDEX IF NOT EXISTS idx_bus_stops_district_en ON bus_stops(district_en);
CREATE INDEX IF NOT EXISTS idx_bus_stops_type ON bus_stops(stop_type);
CREATE INDEX IF NOT EXISTS idx_place_aliases_norm ON place_aliases(alias_normalized);
CREATE INDEX IF NOT EXISTS idx_place_aliases_stop ON place_aliases(stop_id);
CREATE INDEX IF NOT EXISTS idx_routes_origin_dest ON routes(origin_stop_id, destination_stop_id);
CREATE INDEX IF NOT EXISTS idx_route_stops_route ON route_stops(route_id, stop_order);
CREATE INDEX IF NOT EXISTS idx_bus_schedules_route ON bus_schedules(route_id);
CREATE INDEX IF NOT EXISTS idx_bus_schedules_type ON bus_schedules(bus_type);
CREATE INDEX IF NOT EXISTS idx_bus_fares_route ON bus_fares(route_id, bus_type);
CREATE INDEX IF NOT EXISTS idx_faqs_category ON faqs(category);
CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id, id);
