"""Google Books without a key, at its quota, and with an install-wide key."""

import asyncio
from datetime import UTC, datetime, timedelta
import json

from auth_helpers import authenticated_headers
from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from afterword_engine import auth_admin, google_books_access as access, profiles
from afterword_engine.covers import GOOGLE_BOOKS_SEARCH, resolve_book_metadata, search_catalog_books
from afterword_engine.database import (
    initialize,
    private_setting,
    row,
    transaction,
    upsert_setting,
)
from afterword_engine.ingestion import (
    METADATA_NORMALIZATION_VERSION,
    candidate_metadata_refresh_remaining,
)
from afterword_engine.quality import (
    APPLE_BOOKS_SEARCH,
    OPEN_LIBRARY_SEARCH,
    audit_candidates,
    candidate_quality_audit_remaining,
)

KEY_SETTING = access.PROFILE_KEY_SETTING
DAILY = {
    "error": {
        "code": 429,
        "message": "Quota exceeded for quota metric 'Queries' and limit 'Queries per day'",
    }
}


@pytest.fixture
def database():
    initialize(seed_demo=False)


def add_candidate(title="Quiet Book", quality="pending", **columns):
    values = {
        "title": title,
        "author": "A Writer",
        "status": "saved",
        "normalized_key": f"{title} a writer".lower(),
        **columns,
    }
    with transaction() as con:
        candidate_id = con.execute(
            f"INSERT INTO candidates({','.join(values)}) VALUES({','.join('?' * len(values))})",
            tuple(values.values()),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status=? WHERE candidate_id=?",
            (quality, candidate_id),
        )
    return candidate_id


def quality_row(candidate_id):
    return row("SELECT * FROM candidate_quality WHERE candidate_id=?", (candidate_id,))


def lookups():
    async def run():
        await resolve_book_metadata("Quiet Book", "A Writer", isbn13="9780307474278")
        await search_catalog_books("Quiet Book")

    asyncio.run(run())


@respx.mock
def test_without_a_key_google_is_never_called_or_reported(database):
    google = respx.get(GOOGLE_BOOKS_SEARCH)
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))
    candidate_id = add_candidate()

    lookups()
    asyncio.run(audit_candidates(only_pending=True))

    assert not google.called
    found = quality_row(candidate_id)
    assert json.loads(found["flags_json"]) == ["catalog_unmatched"]
    assert found["metadata_retry_status"] == ""


@respx.mock
def test_daily_quota_pauses_the_key_until_pacific_midnight(database, monkeypatch):
    upsert_setting(KEY_SETTING, "own-key")
    google = respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(429, json=DAILY))
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))
    ids = [add_candidate(f"Book {number}") for number in range(5)]

    asyncio.run(audit_candidates(only_pending=True))
    lookups()

    assert google.call_count == 1
    assert not access.available("own-key")
    for candidate_id in ids:
        found = quality_row(candidate_id)
        assert json.loads(found["flags_json"]) == ["catalog_unmatched"]
        assert found["metadata_retry_status"] == access.PAUSED_RETRY_STATUS
    # Nothing is due again before the reset, and everything is afterwards.
    assert candidate_quality_audit_remaining() == 0
    assert candidate_quality_audit_remaining(now=datetime.now(UTC) + timedelta(days=1)) == 5
    reset_in = access._paused_until[access._key_digest("own-key")]
    assert reset_in == (access.last_quota_reset(datetime.now(UTC) + timedelta(days=1))).timestamp()


@respx.mock
def test_short_rate_limit_honours_retry_after(database, monkeypatch):
    clock = [1_000_000.0]
    monkeypatch.setattr(access.time, "time", lambda: clock[0])
    response = httpx.Response(429, headers={"retry-after": "30"}, json={"error": {}})
    assert access.note_quota_response("k", response)
    until = access._paused_until[access._key_digest("k")]
    assert 25 <= until - datetime.now(UTC).timestamp() <= 31
    assert not access.note_quota_response("k", httpx.Response(403, json={"error": {}}))


@respx.mock
def test_paused_key_does_not_demote_an_accepted_book(database):
    upsert_setting(KEY_SETTING, "own-key")
    respx.get(GOOGLE_BOOKS_SEARCH).mock(return_value=httpx.Response(429, json=DAILY))
    respx.get(OPEN_LIBRARY_SEARCH).mock(return_value=httpx.Response(200, json={"docs": []}))
    respx.get(APPLE_BOOKS_SEARCH).mock(return_value=httpx.Response(200, json={"results": []}))
    candidate_id = add_candidate(quality="accepted")
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET provider='google_books',provider_id='g1',"
            "audit_version='candidate-quality-v1' WHERE candidate_id=?",
            (candidate_id,),
        )

    asyncio.run(audit_candidates(only_pending=False))

    found = quality_row(candidate_id)
    assert found["quality_status"] == "accepted"
    assert found["provider"] == "google_books"
    assert json.loads(found["flags_json"]) == []


def test_sparse_books_skipped_while_paused_are_due_after_the_reset(database):
    now = datetime.now(UTC)
    candidate_id = add_candidate(quality="accepted")
    checked = access.last_quota_reset(now) + timedelta(seconds=1)
    with transaction() as con:
        con.execute(
            "UPDATE candidate_quality SET metadata_version=?,metadata_checked_at=?,"
            "metadata_retry_status=? WHERE candidate_id=?",
            (
                METADATA_NORMALIZATION_VERSION,
                checked.isoformat(timespec="microseconds"),
                access.PAUSED_RETRY_STATUS,
                candidate_id,
            ),
        )
    assert candidate_metadata_refresh_remaining(now=checked) == 0
    assert candidate_metadata_refresh_remaining(now=checked + timedelta(days=1, hours=2)) == 1


def test_stuck_rows_are_released_once_and_open_library_outages_are_left(database):
    unavailable = '["catalog_provider_rate_limited","catalog_provider_unavailable","keep_me"]'

    def stuck(title, quality, provider, retry, flags=unavailable):
        candidate_id = add_candidate(title, quality=quality)
        with transaction() as con:
            con.execute(
                "UPDATE candidate_quality SET provider=?,metadata_retry_status=?,flags_json=?,"
                "audited_at='2026-01-01T00:00:00+00:00' WHERE candidate_id=?",
                (provider, retry, flags, candidate_id),
            )
        return candidate_id

    identified = stuck("One", "accepted", "openlibrary", "google_books_transient")
    apple = stuck(
        "Two", "accepted", "apple_books", "google_books_transient",
        '["catalog_primary_unavailable"]',
    )
    held = stuck("Three", "quarantine", "", "google_books_transient")
    open_library = stuck("Four", "quarantine", "", "")
    with transaction() as con:
        con.execute("DELETE FROM settings WHERE key='google_books_outage_repair'")

    initialize(seed_demo=False)

    assert json.loads(quality_row(identified)["flags_json"]) == ["keep_me"]
    assert quality_row(identified)["audited_at"] is not None
    assert quality_row(apple)["audited_at"] is None
    assert quality_row(held)["quality_status"] == "pending"
    assert quality_row(open_library)["quality_status"] == "quarantine"
    assert quality_row(open_library)["flags_json"] == unavailable
    for candidate_id in (identified, apple, held):
        assert quality_row(candidate_id)["metadata_retry_status"] == ""

    later = stuck("Five", "accepted", "openlibrary", "google_books_transient")
    initialize(seed_demo=False)
    assert quality_row(later)["metadata_retry_status"] == "google_books_transient"


def test_install_key_is_sealed_admin_only_and_never_returned(monkeypatch):
    from afterword_engine import main

    async def valid(_key):
        return {"status": "verified"}

    monkeypatch.setattr(main, "validate_google_books_api_key", valid)
    with TestClient(main.app) as client:
        admin = authenticated_headers()
        saved = client.put(
            "/admin/google-books-key", json={"api_key": "install-secret"}, headers=admin
        )
        assert saved.status_code == 200, saved.text
        assert "install-secret" not in saved.text
        assert saved.json()["google_books_key_source"] == "install"
        settings_body = client.get("/api/settings", headers=admin)
        assert "install-secret" not in settings_body.text
        assert settings_body.json()["google_books_install_key_set"] is True
        assert settings_body.json()["google_books_api_key_set"] is False
        with profiles.auth_connect() as con:
            stored = con.execute(
                "SELECT value FROM auth_meta WHERE key=?", (access.INSTALL_KEY_META,)
            ).fetchone()[0]
        assert "install-secret" not in stored
        assert access.effective_api_key() == ("install-secret", "install")

        password = "a sufficiently long password"
        reader = profiles.create_account("reader", password, role="user")
        profiles.update_password(reader["id"], password)
        session, _ = profiles.create_session(reader["id"])
        denied = client.put(
            "/admin/google-books-key",
            json={"clear": True},
            headers={"x-bookward-session": session},
        )
        assert denied.status_code == 403
    assert access.read_install_key() == ("install-secret", False)


def test_install_key_survives_a_later_root_key_and_reports_unreadable(database, monkeypatch):
    from cryptography.fernet import Fernet

    from afterword_engine.config import settings

    profiles.initialize_auth()
    access.save_install_key("install-secret")
    monkeypatch.setattr(settings, "secret_key", Fernet.generate_key().decode())
    assert access.read_install_key() == ("install-secret", False)
    access.reseal_install_key()
    with profiles.auth_connect() as con:
        sealed = con.execute(
            "SELECT value FROM auth_meta WHERE key=?", (access.INSTALL_KEY_META,)
        ).fetchone()[0]
    assert Fernet(settings.secret_key).decrypt(sealed.encode()) == b"install-secret"

    with profiles.auth_connect() as con:
        con.execute(
            "UPDATE auth_meta SET value=? WHERE key=?",
            (Fernet(Fernet.generate_key()).encrypt(b"x").decode(), access.INSTALL_KEY_META),
        )
    assert access.read_install_key() == ("", True)
    assert access.effective_api_key() == ("", "none")


def test_promote_moves_a_profile_key_without_printing_it(database, capsys):
    profiles.initialize_auth()
    upsert_setting(KEY_SETTING, "owner-secret")
    with pytest.raises(SystemExit):
        auth_admin.main(["promote-google-books-key", "legacy"])
    assert private_setting(KEY_SETTING) == "owner-secret"

    auth_admin.main(["promote-google-books-key", "legacy", "--confirm"])

    assert private_setting(KEY_SETTING) == ""
    assert access.effective_api_key() == ("owner-secret", "install")
    captured = capsys.readouterr()
    assert "owner-secret" not in captured.out + captured.err
