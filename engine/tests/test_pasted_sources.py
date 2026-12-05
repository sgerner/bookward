from fastapi.testclient import TestClient

from afterword_engine.config import settings
from afterword_engine.database import initialize, rows
from afterword_engine.ingestion import parse_pasted_book_list
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def test_parse_pasted_book_list_formats():
    sample = """
    1. THE MINISTRY OF TIME, by Kaliane Bradley. (Avid Reader, $29.) A time-travel romance.
    - James — Percival Everett
    • Martyr! - Kaveh Akbar
    Intermezzo
    By Sally Rooney
    """
    items = parse_pasted_book_list(sample, source_url="pasted://test")
    assert [(i["title"], i["author"]) for i in items] == [
        ("The Ministry Of Time", "Kaliane Bradley"),
        ("James", "Percival Everett"),
        ("Martyr!", "Kaveh Akbar"),
        ("Intermezzo", "Sally Rooney"),
    ]
    assert "time-travel romance" in items[0]["description"]


def test_paste_source_endpoint_creates_pasted_source_and_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)
    with TestClient(app, headers=authenticated_headers()) as client:
        resp = client.post(
            "/api/sources/paste",
            json={
                "name": "NYT Notable Books 2026",
                "text": "1. James — Percival Everett\n2. Martyr! by Kaveh Akbar\n",
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["imported"] == 2
        assert data["source"]["kind"] == "pasted"
        assert data["source"]["lifecycle"] == "one_time"
        assert data["source"]["name"] == "NYT Notable Books 2026"
        assert data["source"]["last_status"] == "ok:2"
        assert data["source"]["is_custom"] is False

        candidates = rows(
            "SELECT title, author FROM candidates WHERE source_id=? ORDER BY title",
            (data["id"],),
        )
        assert [(c["title"], c["author"]) for c in candidates] == [
            ("James", "Percival Everett"),
            ("Martyr!", "Kaveh Akbar"),
        ]

        empty_resp = client.post(
            "/api/sources/paste",
            json={"name": "Empty", "text": "just some random words without a book"},
        )
        assert empty_resp.status_code == 400
