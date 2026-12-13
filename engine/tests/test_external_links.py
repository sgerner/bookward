from fastapi.testclient import TestClient

from afterword_engine import main, profiles
from auth_helpers import authenticated_headers


def _valid_template(idx: int = 1, *, enabled: bool = True) -> dict[str, object]:
    return {
        "id": f"library-{idx}",
        "label": f"Library {idx}",
        "url_template": f"https://catalog{idx}.example.org/search?q={{query}}",
        "enabled": enabled,
    }


def test_external_links_put_and_get_settings_round_trip():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        initial = client.get("/api/settings", headers=headers)
        assert initial.status_code == 200
        assert initial.json()["external_link_templates"] == []

        templates = [
            {
                "id": "local-library",
                "label": "Local Public Library",
                "url_template": "https://catalog.citylibrary.org/search?isbn={isbn}",
                "enabled": True,
            },
            {
                "id": "worldcat",
                "label": "WorldCat",
                "url_template": "https://search.worldcat.org/search?q={query}",
                "enabled": False,
            },
        ]
        saved = client.put(
            "/api/settings/external-links",
            headers=headers,
            json={"templates": templates},
        )
        assert saved.status_code == 200
        assert saved.json()["external_link_templates"] == templates

        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        assert reloaded.json()["external_link_templates"] == templates


def test_external_links_rejects_invalid_schemes_credentials_and_placeholders():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        invalid_cases = [
            "http://catalog.example.org/search?q={query}",
            "javascript:alert({title})",
            "data:text/html,{title}",
            "https://reader:secret@catalog.example.org/search?q={query}",
            "https://catalog.example.org/search?q=noplaceholder",
            "https://catalog.example.org:badport/search?q={query}",
            "https://localhost/search?q={query}",
        ]
        for bad_url in invalid_cases:
            response = client.put(
                "/api/settings/external-links",
                headers=headers,
                json={
                    "templates": [
                        {
                            "id": "bad",
                            "label": "Bad Link",
                            "url_template": bad_url,
                            "enabled": True,
                        }
                    ]
                },
            )
            assert (
                response.status_code == 400
            ), f"Expected 400 for {bad_url}, got {response.status_code}"
            assert response.json()["detail"]


def test_external_links_enforces_max_eight_templates():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        eight = [_valid_template(i) for i in range(1, 9)]
        ok_resp = client.put(
            "/api/settings/external-links",
            headers=headers,
            json={"templates": eight},
        )
        assert ok_resp.status_code == 200
        assert len(ok_resp.json()["external_link_templates"]) == 8

        nine = [_valid_template(i) for i in range(1, 10)]
        too_many = client.put(
            "/api/settings/external-links",
            headers=headers,
            json={"templates": nine},
        )
        assert too_many.status_code == 400
        assert "8" in too_many.json()["detail"]


def test_external_links_are_profile_scoped():
    with TestClient(main.app) as client:
        headers_a = authenticated_headers()
        second = profiles.create_account("reader-b", "strong-password-5678")
        profiles.update_password(second["id"], "strong-password-5678")
        main._ensure_profile_database(second["profile_id"])
        session_b, _ = profiles.create_session(second["id"])
        headers_b = {"x-bookward-session": session_b}

        save_a = client.put(
            "/api/settings/external-links",
            headers=headers_a,
            json={"templates": [_valid_template(1)]},
        )
        assert save_a.status_code == 200

        settings_b = client.get("/api/settings", headers=headers_b)
        assert settings_b.status_code == 200
        assert settings_b.json()["external_link_templates"] == []

        save_b = client.put(
            "/api/settings/external-links",
            headers=headers_b,
            json={"templates": [_valid_template(2)]},
        )
        assert save_b.status_code == 200

        settings_a = client.get("/api/settings", headers=headers_a)
        assert settings_a.status_code == 200
        assert [
            item["id"] for item in settings_a.json()["external_link_templates"]
        ] == ["library-1"]


def test_format_recommendation_item_preserves_isbn13_and_isbn10():
    formatted = main._format_recommendation_item(
        {
            "id": 1,
            "title": "Piranesi",
            "author": "Susanna Clarke",
            "genres": '["Fantasy"]',
            "explanation": '["Matches your taste"]',
            "isbn13": " 9781635575637 ",
            "isbn10": " 163557563X ",
            "source_url": "",
            "cover_url": "",
        },
        format_urls=False,
    )
    assert formatted["isbn13"] == "9781635575637"
    assert formatted["isbn10"] == "163557563X"

    blank = main._format_recommendation_item(
        {
            "id": 2,
            "title": "No ISBN Book",
            "author": "Anon",
            "genres": "[]",
            "explanation": "[]",
            "isbn13": "   ",
            "isbn10": None,
            "source_url": "",
            "cover_url": "",
        },
        format_urls=False,
    )
    assert blank["isbn13"] is None
    assert blank["isbn10"] is None
