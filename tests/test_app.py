"""Automated test suite for TNSTC AI (compatible with both pytest and unittest).

Uses an isolated temporary SQLite database and a mocked GeminiClientWrapper
so no real Gemini API key or external network access is required.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Any

from app import create_app
from database.db import check_db_health
from database.seed_data import seed_database
from services.gemini_client import (
    GeminiBlockedError,
    GeminiQuotaError,
    GeminiTimeoutError,
)
from services.rate_limiter import rate_limiter


class FakeGeminiClient:
    """Mock GeminiClientWrapper recording every prompt and system instruction sent."""

    def __init__(
        self,
        *,
        intent_response: str | None = None,
        answer_response: str = "Demo reply grounded in database records.",
        raise_on_answer: Exception | None = None,
        raise_on_intent: Exception | None = None,
    ) -> None:
        self.intent_response = intent_response
        self.answer_response = answer_response
        self.raise_on_answer = raise_on_answer
        self.raise_on_intent = raise_on_intent
        self.calls: list[dict[str, Any]] = []

    def generate_text(
        self,
        *,
        api_key: str,
        model: str,
        contents: Any,
        system_instruction: str,
        timeout_seconds: int = 20,
        response_mime_type: str | None = None,
        temperature: float = 0.2,
    ) -> str:
        call_record = {
            "api_key": api_key,
            "model": model,
            "contents": contents,
            "system_instruction": system_instruction,
            "timeout_seconds": timeout_seconds,
            "response_mime_type": response_mime_type,
            "temperature": temperature,
        }
        self.calls.append(call_record)

        if response_mime_type == "application/json":
            if self.raise_on_intent is not None:
                raise self.raise_on_intent
            if self.intent_response is not None:
                return self.intent_response
            return json.dumps(
                {
                    "intent": "route_search",
                    "origin": "Chennai",
                    "destination": "Madurai",
                    "date": None,
                    "bus_type": None,
                    "stop_query": None,
                    "reply_language": "en",
                    "keywords": ["chennai", "madurai", "bus"],
                }
            )

        if self.raise_on_answer is not None:
            raise self.raise_on_answer
        return self.answer_response


class TnstcAiTestCase(unittest.TestCase):
    """Comprehensive integration tests for pages, REST API, DB grounding, and chat."""

    def setUp(self) -> None:
        rate_limiter.reset()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.temp_dir.name) / "test_tnstc.db")
        self.fake_gemini = FakeGeminiClient()

        self.app = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "GEMINI_API_KEY": "test-fake-key-for-unit-tests-only",
                "GEMINI_MODEL": "gemini-3.8-flash",
                "MAX_MESSAGE_LENGTH": 200,
                "CHAT_HISTORY_TURNS": 4,
                "RATE_LIMIT": "50/minute",
                "BOOKING_URL": "",
            }
        )
        seed_database(self.db_path)
        self.app.extensions["gemini_client"] = self.fake_gemini
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    # ------------------------------------------------------------------
    # Pages & Static i18n
    # ------------------------------------------------------------------
    def test_pages_load_successfully(self) -> None:
        for route in ("/", "/about", "/services"):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Expected 200 for {route}")
            html = res.get_data(as_text=True)
            self.assertIn("TNSTC AI", html)
            self.assertIn("Student project prototype", html)

    def test_i18n_bundles_have_seven_suggested_questions(self) -> None:
        for lang_code in ("en", "ta"):
            with self.client.get(f"/static/i18n/{lang_code}.json") as res:
                self.assertEqual(res.status_code, 200)
                data = res.get_json()
                questions = data["chatbot"]["suggested_questions"]
                self.assertEqual(len(questions), 7)

    # ------------------------------------------------------------------
    # Health & Public Config (No Secret Leaks)
    # ------------------------------------------------------------------
    def test_health_and_config_never_expose_secrets(self) -> None:
        health_res = self.client.get("/api/health")
        self.assertEqual(health_res.status_code, 200)
        health_data = health_res.get_json()
        self.assertEqual(health_data["status"], "ok")
        self.assertTrue(health_data["database"]["connected"])
        self.assertEqual(health_data["database"]["counts"]["routes"], 940)
        self.assertEqual(health_data["database"]["counts"]["bus_stops"], 4002)
        self.assertEqual(health_data["database"]["counts"]["bus_schedules"], 3424)
        self.assertEqual(health_data["database"]["counts"]["bus_divisions"], 7)
        self.assertGreaterEqual(health_data["database"]["counts"]["faqs"], 15)
        self.assertTrue(health_data["gemini"]["configured"])
        self.assertNotIn("test-fake-key-for-unit-tests-only", health_res.get_data(as_text=True))

        cfg_res = self.client.get("/api/config")
        self.assertEqual(cfg_res.status_code, 200)
        cfg_data = cfg_res.get_json()
        self.assertEqual(cfg_data["max_message_length"], 200)
        self.assertEqual(cfg_data["supported_languages"], ["en", "ta"])
        self.assertGreaterEqual(len(cfg_data["bus_types"]), 5)
        self.assertNotIn("GEMINI_API_KEY", cfg_data)
        self.assertNotIn("SECRET_KEY", cfg_data)

    def test_seeding_is_idempotent(self) -> None:
        first = check_db_health(self.db_path)["counts"]
        seed_database(self.db_path)
        second = check_db_health(self.db_path)["counts"]
        self.assertEqual(first, second)

    # ------------------------------------------------------------------
    # Routes, Schedules, Fares, Stops & SQL Injection Safety
    # ------------------------------------------------------------------
    def test_route_search_english_alias_and_tamil(self) -> None:
        # English canonical
        res = self.client.get("/api/routes/search?from=Chennai&to=Madurai")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertGreaterEqual(data["count"], 1)
        self.assertIn("setc-137-chennai-kilambakkam-madurai", [r["route_code"] for r in data["routes"]])
        self.assertEqual(data["routes"][0]["is_verified"], 0)

        # Alias ('Kovai' -> Coimbatore)
        res_alias = self.client.get("/api/routes/search?from=Madurai&to=Kovai")
        self.assertEqual(res_alias.status_code, 200)
        self.assertGreaterEqual(res_alias.get_json()["count"], 1)
        self.assertIn("tnstc-mad-143-madurai-coimbatore", [r["route_code"] for r in res_alias.get_json()["routes"]])

        # Tamil names
        res_ta = self.client.get("/api/routes/search?from=சென்னை&to=திருச்சி")
        self.assertEqual(res_ta.status_code, 200)
        self.assertGreaterEqual(res_ta.get_json()["count"], 1)
        self.assertIn("setc-123-chennai-kilambakkam-trichy", [r["route_code"] for r in res_ta.get_json()["routes"]])

    def test_route_search_not_found_invalid_and_sql_injection(self) -> None:
        # Not found
        res_missing = self.client.get("/api/routes/search?from=Chennai&to=Atlantis")
        self.assertEqual(res_missing.status_code, 200)
        self.assertEqual(res_missing.get_json()["count"], 0)

        # Missing query params -> 400
        res_empty = self.client.get("/api/routes/search")
        self.assertEqual(res_empty.status_code, 400)
        self.assertEqual(res_empty.get_json()["error"]["code"], "MISSING_QUERY_PARAMS")

        # Invalid date -> 422
        res_bad_date = self.client.get("/api/routes/search?from=Chennai&to=Madurai&date=14-12-2026")
        self.assertEqual(res_bad_date.status_code, 422)
        self.assertEqual(res_bad_date.get_json()["error"]["code"], "INVALID_DATE")

        # SQL injection attempt must not error or drop tables
        res_sqli = self.client.get(
            "/api/routes/search?from=' OR 1=1 -- &to=Madurai'; DROP TABLE routes; --"
        )
        self.assertEqual(res_sqli.status_code, 200)
        self.assertEqual(res_sqli.get_json()["count"], 0)
        self.assertEqual(check_db_health(self.db_path)["counts"]["routes"], 940)

    def test_schedules_date_and_bus_type_filtering(self) -> None:
        res_daily = self.client.get("/api/schedules?from=Chennai&to=Madurai&date=2026-12-18")
        self.assertEqual(res_daily.status_code, 200)
        scheds = res_daily.get_json()["schedules"]
        self.assertGreaterEqual(len(scheds), 1)

        # Bus type filter (Air Conditioned on Chennai->Madurai; Ultra Deluxe on Chennai->Trichy)
        res_ac = self.client.get("/api/schedules?from=Chennai&to=Madurai&bus_type=Air Conditioned")
        self.assertEqual(res_ac.status_code, 200)
        ac_scheds = res_ac.get_json()["schedules"]
        self.assertGreaterEqual(len(ac_scheds), 1)
        self.assertTrue(all("air conditioned" in s["bus_type"].lower() for s in ac_scheds))

        res_ud = self.client.get("/api/schedules?from=Chennai&to=Trichy&bus_type=Ultra Deluxe")
        self.assertEqual(res_ud.status_code, 200)
        ud_scheds = res_ud.get_json()["schedules"]
        self.assertGreaterEqual(len(ud_scheds), 1)
        self.assertTrue(all("ultra deluxe" in s["bus_type"].lower() for s in ud_scheds))

    def test_fares_report_unverified_when_absent_in_gtfs(self) -> None:
        res = self.client.get("/api/fares?from=Chennai&to=Madurai")
        self.assertEqual(res.status_code, 200)
        fares = res.get_json()["fares"]
        self.assertGreaterEqual(len(fares), 1)
        self.assertIsNone(fares[0]["fare_inr"])
        self.assertFalse(fares[0]["fare_available"])
        self.assertFalse(fares[0]["fare_verified"])

    def test_stops_search_tamil_mtc_and_corporations(self) -> None:
        res_intercity = self.client.get("/api/stops?kind=intercity&limit=200")
        self.assertEqual(res_intercity.status_code, 200)
        self.assertEqual(res_intercity.get_json()["count"], 171)

        res_ta = self.client.get("/api/stops?q=திருச்சி")
        self.assertEqual(res_ta.status_code, 200)
        self.assertEqual(res_ta.get_json()["stops"][0]["code"], "tnictrichy")

        res_mtc = self.client.get("/api/stops?q=Siruseri")
        self.assertEqual(res_mtc.status_code, 200)
        mtc_stops = res_mtc.get_json()["stops"]
        self.assertGreaterEqual(len(mtc_stops), 1)
        self.assertEqual(mtc_stops[0]["stop_type"], "Chennai MTC Bus Stop")

        res_corp = self.client.get("/api/corporations")
        self.assertEqual(res_corp.status_code, 200)
        corp_data = res_corp.get_json()
        self.assertEqual(len(corp_data["divisions"]), 7)
        self.assertEqual(len(corp_data["bus_types"]), 9)
        self.assertEqual(len(corp_data["contacts"]), 7)

    # ------------------------------------------------------------------
    # Chatbot Grounding, Bilingual Flow, History & Error Handling
    # ------------------------------------------------------------------
    def test_chat_english_passes_db_context_and_no_invention_rules(self) -> None:
        res = self.client.post(
            "/api/chat",
            json={
                "message": "What buses run from Chennai to Madurai?",
                "language": "en",
                "session_id": "sess-en-1",
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["language"], "en")
        self.assertGreater(data["matched_records"], 0)
        self.assertFalse(data["has_verified_data"])

        # Verify Gemini received BOTH the DB context and strict no-invention system rules
        self.assertGreaterEqual(len(self.fake_gemini.calls), 2)
        answer_call = self.fake_gemini.calls[-1]
        self.assertIn("setc-137-chennai-kilambakkam-madurai", answer_call["contents"])
        self.assertIn("NEVER invent", answer_call["system_instruction"])
        self.assertIn("ONLY the provided DATABASE CONTEXT", answer_call["system_instruction"])

    def test_chat_tamil_with_malformed_intent_json_uses_fallback(self) -> None:
        self.app.extensions["gemini_client"] = FakeGeminiClient(
            intent_response="not valid json at all",
            answer_response="சென்னையிலிருந்து திருச்சிக்கு GTFS மாதிரிப் பேருந்துகள் உள்ளன.",
        )
        res = self.client.post(
            "/api/chat",
            json={
                "message": "சென்னையிலிருந்து திருச்சிக்கு பேருந்து கட்டணம் எவ்வளவு?",
                "language": "ta",
                "session_id": "sess-ta-1",
            },
        )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertEqual(data["language"], "ta")
        self.assertGreater(data["matched_records"], 0)

        answer_call = self.app.extensions["gemini_client"].calls[-1]
        self.assertIn("setc-123-chennai-kilambakkam-trichy", answer_call["contents"])

    def test_chat_session_history_and_clear(self) -> None:
        self.client.post(
            "/api/chat",
            json={"message": "Buses from Chennai to Madurai", "session_id": "sess-hist"},
        )
        self.client.post(
            "/api/chat",
            json={"message": "What about AC Sleeper?", "session_id": "sess-hist"},
        )
        second_answer_call = self.fake_gemini.calls[-1]
        self.assertIn("RECENT CONVERSATION HISTORY", second_answer_call["contents"])
        self.assertIn("Buses from Chennai to Madurai", second_answer_call["contents"])

        clear_res = self.client.post("/api/chat/clear", json={"session_id": "sess-hist"})
        self.assertEqual(clear_res.status_code, 200)
        self.assertEqual(clear_res.get_json()["deleted_messages"], 4)

    def test_chat_missing_key_and_gemini_failures(self) -> None:
        # Missing key
        self.app.config["GEMINI_API_KEY"] = ""
        res_missing = self.client.post("/api/chat", json={"message": "Hello", "language": "en"})
        self.assertEqual(res_missing.status_code, 503)
        self.assertEqual(res_missing.get_json()["error"]["code"], "GEMINI_NOT_CONFIGURED")

        # Restore key, test timeout / quota / blocked
        self.app.config["GEMINI_API_KEY"] = "test-fake-key-for-unit-tests-only"

        self.app.extensions["gemini_client"] = FakeGeminiClient(
            raise_on_answer=GeminiTimeoutError()
        )
        res_timeout = self.client.post("/api/chat", json={"message": "Hello", "language": "ta"})
        self.assertEqual(res_timeout.status_code, 503)
        self.assertEqual(res_timeout.get_json()["error"]["code"], "GEMINI_TIMEOUT")

        self.app.extensions["gemini_client"] = FakeGeminiClient(
            raise_on_answer=GeminiQuotaError()
        )
        res_quota = self.client.post("/api/chat", json={"message": "Hello", "language": "en"})
        self.assertEqual(res_quota.status_code, 503)
        self.assertEqual(res_quota.get_json()["error"]["code"], "GEMINI_QUOTA_EXCEEDED")

        self.app.extensions["gemini_client"] = FakeGeminiClient(
            raise_on_answer=GeminiBlockedError()
        )
        res_blocked = self.client.post("/api/chat", json={"message": "Hello", "language": "en"})
        self.assertEqual(res_blocked.status_code, 502)
        self.assertEqual(res_blocked.get_json()["error"]["code"], "GEMINI_RESPONSE_BLOCKED")

    def test_chat_validation_and_rate_limit(self) -> None:
        # Bad JSON
        res_bad = self.client.post(
            "/api/chat", data="not-json", content_type="application/json"
        )
        self.assertEqual(res_bad.status_code, 400)
        self.assertEqual(res_bad.get_json()["error"]["code"], "INVALID_JSON")

        # Empty message
        res_empty = self.client.post("/api/chat", json={"message": "   "})
        self.assertEqual(res_empty.status_code, 400)
        self.assertEqual(res_empty.get_json()["error"]["code"], "EMPTY_MESSAGE")

        # Too long (> 200)
        res_long = self.client.post("/api/chat", json={"message": "a" * 201})
        self.assertEqual(res_long.status_code, 422)
        self.assertEqual(res_long.get_json()["error"]["code"], "MESSAGE_TOO_LONG")

        # Unsupported language
        res_lang = self.client.post("/api/chat", json={"message": "Hi", "language": "fr"})
        self.assertEqual(res_lang.status_code, 422)
        self.assertEqual(res_lang.get_json()["error"]["code"], "UNSUPPORTED_LANGUAGE")

        # Rate limit 429
        rate_limiter.reset()
        self.app.config["RATE_LIMIT"] = "2/minute"
        self.assertEqual(self.client.post("/api/chat", json={"message": "One"}).status_code, 200)
        self.assertEqual(self.client.post("/api/chat", json={"message": "Two"}).status_code, 200)
        res_429 = self.client.post("/api/chat", json={"message": "Three"})
        self.assertEqual(res_429.status_code, 429)
        self.assertEqual(res_429.get_json()["error"]["code"], "RATE_LIMIT_EXCEEDED")

    # ------------------------------------------------------------------
    # Contact Form Persistence & Validation
    # ------------------------------------------------------------------
    def test_contact_form_validation_and_persistence(self) -> None:
        bad_email = self.client.post(
            "/api/contact",
            json={
                "name": "Student",
                "email": "not-an-email",
                "subject": "Test",
                "message": "Hello",
            },
        )
        self.assertEqual(bad_email.status_code, 422)
        self.assertEqual(bad_email.get_json()["error"]["code"], "INVALID_EMAIL")

        ok = self.client.post(
            "/api/contact",
            json={
                "name": "Arjun",
                "email": "arjun@example.com",
                "subject": "Demo Feedback",
                "message": "Tamil search works well.",
                "language": "ta",
            },
        )
        self.assertEqual(ok.status_code, 201)
        conn = sqlite3.connect(self.db_path)
        row = conn.execute("SELECT name, email, language FROM contact_messages;").fetchone()
        conn.close()
        self.assertEqual(row, ("Arjun", "arjun@example.com", "ta"))

    def test_root_app_and_cold_start_autoseed(self) -> None:
        fresh_db = str(Path(self.temp_dir.name) / "vercel_cold.db")
        cold_app = create_app({"TESTING": False, "DATABASE_PATH": fresh_db})
        with cold_app.test_client() as cold_client:
            res = cold_client.get("/api/health")
            self.assertEqual(res.status_code, 200)
            counts = res.get_json()["database"]["counts"]
            self.assertEqual(counts["bus_stops"], 4002)
            self.assertEqual(counts["routes"], 940)
            self.assertEqual(counts["bus_divisions"], 7)


if __name__ == "__main__":
    unittest.main(verbosity=2)
