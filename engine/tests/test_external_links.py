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


def test_external_links_post_mutations_from_same_starting_page_preserve_other_rows():
    """Two stale-tab requests from the same starting state must not clobber each other."""
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        seed = client.put(
            "/api/settings/external-links",
            headers=headers,
            json={"templates": [_valid_template(1), _valid_template(2)]},
        )
        assert seed.status_code == 200
        # Starting page state seen by both Tab A and Tab B: [library-1 (enabled), library-2 (enabled)]

        # Tab A adds a new link
        add_resp = client.post(
            "/api/settings/external-links",
            headers=headers,
            json={
                "operation": "add",
                "label": "WorldCat",
                "url_template": "https://search.worldcat.org/search?q={query}",
            },
        )
        assert add_resp.status_code == 200
        assert add_resp.json()["changed"] is True
        assert add_resp.json()["template"]["id"] == "worldcat"

        # Tab B (still on the starting page) toggles library-1
        toggle_resp = client.post(
            "/api/settings/external-links",
            headers=headers,
            json={"operation": "toggle", "id": "library-1", "enabled": False},
        )
        assert toggle_resp.status_code == 200
        assert toggle_resp.json()["changed"] is True
        templates_after_toggle = toggle_resp.json()["external_link_templates"]
        assert [t["id"] for t in templates_after_toggle] == [
            "library-1",
            "library-2",
            "worldcat",
        ]
        assert templates_after_toggle[0]["enabled"] is False
        assert templates_after_toggle[1]["enabled"] is True
        assert templates_after_toggle[2]["enabled"] is True

        # Tab C (also from the starting page) deletes library-2 without knowing about worldcat or toggle
        delete_resp = client.post(
            "/api/settings/external-links",
            headers=headers,
            json={"operation": "delete", "id": "library-2"},
        )
        assert delete_resp.status_code == 200
        assert delete_resp.json()["changed"] is True
        final_templates = delete_resp.json()["external_link_templates"]
        assert [(t["id"], t["enabled"]) for t in final_templates] == [
            ("library-1", False),
            ("worldcat", True),
        ]

        # Stale toggle on already-deleted library-2 is a safe no-op that preserves current state
        stale_toggle = client.post(
            "/api/settings/external-links",
            headers=headers,
            json={"operation": "toggle", "id": "library-2"},
        )
        assert stale_toggle.status_code == 200
        assert stale_toggle.json()["changed"] is False
        assert stale_toggle.json()["template"] is None
        assert [
            (t["id"], t["enabled"])
            for t in stale_toggle.json()["external_link_templates"]
        ] == [("library-1", False), ("worldcat", True)]


def test_external_links_post_add_validation_dedup_and_max_limit():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        # Invalid URL rejected with 400
        bad = client.post(
            "/api/settings/external-links",
            headers=headers,
            json={
                "operation": "add",
                "label": "Insecure",
                "url_template": "http://catalog.example.org/search?q={query}",
            },
        )
        assert bad.status_code == 400

        # Missing template ID on toggle/delete rejected with 400
        missing_id = client.post(
            "/api/settings/external-links",
            headers=headers,
            json={"operation": "delete", "id": "   "},
        )
        assert missing_id.status_code == 400

        # Duplicate labels get unique IDs, up to 8 templates
        ids: list[str] = []
        for idx in range(8):
            res = client.post(
                "/api/settings/external-links",
                headers=headers,
                json={
                    "operation": "add",
                    "label": "WorldCat",
                    "url_template": f"https://search.worldcat.org/search?q={{query}}&n={idx}",
                },
            )
            assert res.status_code == 200
            ids.append(res.json()["template"]["id"])
        assert len(set(ids)) == 8
        assert ids[0] == "worldcat"
        assert ids[1] == "worldcat-2"

        # 9th add fails with 400 and preserves existing 8
        ninth = client.post(
            "/api/settings/external-links",
            headers=headers,
            json={
                "operation": "add",
                "label": "Ninth",
                "url_template": "https://ninth.example.org/search?q={query}",
            },
        )
        assert ninth.status_code == 400
        assert "8" in ninth.json()["detail"]

        reloaded = client.get("/api/settings", headers=headers)
        assert len(reloaded.json()["external_link_templates"]) == 8

