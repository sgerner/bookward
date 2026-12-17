import uuid

from fastapi.testclient import TestClient

from afterword_engine import database, main, profiles
from auth_helpers import authenticated_headers


def test_parse_reading_goals_normalizes_and_drops_malformed_entries():
    assert database.parse_reading_goals(None) == {}
    assert database.parse_reading_goals("") == {}
    assert database.parse_reading_goals("not-json") == {}
    assert database.parse_reading_goals("[]") == {}

    parsed = database.parse_reading_goals(
        {
            "2024": {"books_target": 12},
            "2026": {"books_target": "24", "pages_target": 8000},
            "2025": {"books_target": None, "pages_target": "5500"},
            "26": {"books_target": 10},
            "0000": {"books_target": 10},
            "٢٠٢٦": {"books_target": 10},
            "2023": {"books_target": 0, "pages_target": 1000},
            "2022": {"books_target": True, "pages_target": 1000},
            "2021": {"books_target": 12.5},
            "2020": {"books_target": 5001},
            "2019": {"pages_target": 1_000_001},
            "2018": {"books_target": None, "pages_target": None},
            "2017": "invalid-entry",
        }
    )

    assert list(parsed.keys()) == ["2026", "2025", "2024"]
    assert parsed == {
        "2026": {"books_target": 24, "pages_target": 8000},
        "2025": {"books_target": None, "pages_target": 5500},
        "2024": {"books_target": 12, "pages_target": None},
    }


def test_reading_goals_put_get_update_and_clear_round_trip():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        initial = client.get("/api/settings", headers=headers)
        assert initial.status_code == 200
        assert initial.json()["reading_goals"] == {}

        # Create books + pages goal for 2026
        saved_2026 = client.put(
            "/api/settings/reading-goals",
            headers=headers,
            json={"year": "2026", "books_target": 24, "pages_target": 8000},
        )
        assert saved_2026.status_code == 200
        body = saved_2026.json()
        assert body["changed"] is True
        assert body["year"] == "2026"
        assert body["goal"] == {"books_target": 24, "pages_target": 8000}
        assert body["reading_goals"] == {
            "2026": {"books_target": 24, "pages_target": 8000}
        }

        # Idempotent save reports changed=False
        unchanged = client.put(
            "/api/settings/reading-goals",
            headers=headers,
            json={"year": "2026", "books_target": 24, "pages_target": 8000},
        )
        assert unchanged.status_code == 200
        assert unchanged.json()["changed"] is False

        # Add pages-only goal for 2025 without clobbering 2026
        saved_2025 = client.put(
            "/api/settings/reading-goals",
            headers=headers,
            json={"year": "2025", "books_target": None, "pages_target": 6000},
        )
        assert saved_2025.status_code == 200
        assert saved_2025.json()["reading_goals"] == {
            "2026": {"books_target": 24, "pages_target": 8000},
            "2025": {"books_target": None, "pages_target": 6000},
        }

        # Update 2026 to books-only
        updated_2026 = client.put(
            "/api/settings/reading-goals",
            headers=headers,
            json={"year": "2026", "books_target": 30, "pages_target": ""},
        )
        assert updated_2026.status_code == 200
        assert updated_2026.json()["goal"] == {"books_target": 30, "pages_target": None}
        assert updated_2026.json()["reading_goals"]["2026"] == {
            "books_target": 30,
            "pages_target": None,
        }

        # GET /api/settings reflects persisted goals
        fetched = client.get("/api/settings", headers=headers)
        assert fetched.status_code == 200
        assert fetched.json()["reading_goals"] == {
            "2026": {"books_target": 30, "pages_target": None},
            "2025": {"books_target": None, "pages_target": 6000},
        }

        # Clear 2025 goal
        cleared = client.put(
            "/api/settings/reading-goals",
            headers=headers,
            json={"year": "2025", "clear": True},
        )
        assert cleared.status_code == 200
        assert cleared.json()["changed"] is True
        assert cleared.json()["goal"] is None
        assert cleared.json()["reading_goals"] == {
            "2026": {"books_target": 30, "pages_target": None}
        }

        # Clearing an absent year is a safe no-op
        cleared_again = client.put(
            "/api/settings/reading-goals",
            headers=headers,
            json={"year": "2025", "clear": True},
        )
        assert cleared_again.status_code == 200
        assert cleared_again.json()["changed"] is False


def test_reading_goals_validation_rejects_invalid_inputs_and_preserves_existing():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        seed = client.put(
            "/api/settings/reading-goals",
            headers=headers,
            json={"year": "2026", "books_target": 24, "pages_target": 8000},
        )
        assert seed.status_code == 200

        invalid_payloads = [
            {"year": "26", "books_target": 10},
            {"year": "20266", "books_target": 10},
            {"year": "abcd", "books_target": 10},
            {"year": "٢٠٢٦", "books_target": 10},
            {"year": "0000", "books_target": 10},
            {"year": "2026", "books_target": 0},
            {"year": "2026", "books_target": -5},
            {"year": "2026", "books_target": 5001},
            {"year": "2026", "books_target": "twenty"},
            {"year": "2026", "books_target": "٢٤"},
            {"year": "2026", "books_target": 12.5},
            {"year": "2026", "books_target": True},
            {"year": "2026", "pages_target": 0},
            {"year": "2026", "pages_target": -100},
            {"year": "2026", "pages_target": 1_000_001},
            {"year": "2026", "pages_target": "eight-thousand"},
            {"year": "2026", "books_target": None, "pages_target": None},
        ]

        for payload in invalid_payloads:
            resp = client.put(
                "/api/settings/reading-goals",
                headers=headers,
                json=payload,
            )
            assert resp.status_code == 400, f"Expected 400 for {payload!r}, got {resp.status_code}"

        # Existing saved goal remains intact
        after = client.get("/api/settings", headers=headers)
        assert after.status_code == 200
        assert after.json()["reading_goals"] == {
            "2026": {"books_target": 24, "pages_target": 8000}
        }


def test_reading_goals_are_isolated_per_profile():
    with TestClient(main.app) as client:
        admin_headers = authenticated_headers()
        save_admin = client.put(
            "/api/settings/reading-goals",
            headers=admin_headers,
            json={"year": "2026", "books_target": 24, "pages_target": 8000},
        )
        assert save_admin.status_code == 200

        cred = f"cred-{uuid.uuid4().hex}"
        second = profiles.create_account("reader-two", cred)
        profiles.update_password(second["id"], f"next-{cred}")
        main._ensure_profile_database(second["profile_id"])
        session_id, _ = profiles.create_session(second["id"])
        second_headers = {
            **admin_headers,
            "x-bookward-session": session_id,
        }

        second_initial = client.get("/api/settings", headers=second_headers)
        assert second_initial.status_code == 200
        assert second_initial.json()["reading_goals"] == {}

        save_second = client.put(
            "/api/settings/reading-goals",
            headers=second_headers,
            json={"year": "2026", "books_target": 12},
        )
        assert save_second.status_code == 200
        assert save_second.json()["reading_goals"] == {
            "2026": {"books_target": 12, "pages_target": None}
        }

        # Admin profile is unchanged
        admin_after = client.get("/api/settings", headers=admin_headers)
        assert admin_after.status_code == 200
        assert admin_after.json()["reading_goals"] == {
            "2026": {"books_target": 24, "pages_target": 8000}
        }
