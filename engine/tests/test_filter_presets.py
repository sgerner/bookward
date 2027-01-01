from fastapi.testclient import TestClient

from afterword_engine import database, main, profiles
from auth_helpers import authenticated_headers


def _discover_preset_payload(name: str = "Recent Sci-Fi") -> dict[str, object]:
    return {
        "operation": "add",
        "name": name,
        "view": "discover",
        "filters": {
            "q": "space",
            "genre": "Sci-Fi",
            "exclude_genres": ["Horror", "Romance", "sci-fi"],
            "published_after": 2018,
            "published_before": 2026,
            "length": "short",
            "series_mode": "standalone",
            "author_familiarity": "new_authors",
            "release_status": "upcoming",
            "source_id": 7,
            "sort": "oldest_saved",
            "tag": "ignored-for-discover",
        },
    }


def _saved_preset_payload(name: str = "Quick sci-fi") -> dict[str, object]:
    return {
        "operation": "add",
        "name": name,
        "view": "saved",
        "filters": {
            "q": "chambers",
            "genre": "Sci-Fi",
            "exclude_genres": ["Horror"],
            "published_after": 2018,
            "published_before": None,
            "length": "short",
            "series_mode": "standalone",
            "author_familiarity": "read_authors",
            "release_status": "published",
            "source_id": 42,
            "sort": "oldest_saved",
            "tag": " staff-picks ",
        },
    }


def test_filter_presets_add_get_and_delete_round_trip():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        initial = client.get("/api/settings", headers=headers)
        assert initial.status_code == 200
        assert initial.json()["saved_filter_presets"] == []

        added_discover = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json=_discover_preset_payload(),
        )
        assert added_discover.status_code == 200
        discover_body = added_discover.json()
        assert discover_body["changed"] is True
        discover_preset = discover_body["preset"]
        assert discover_preset["id"] == "recent-sci-fi"
        assert discover_preset["name"] == "Recent Sci-Fi"
        assert discover_preset["view"] == "discover"
        # Discover strips shortlist sort and removes included genre from exclude_genres
        assert discover_preset["filters"] == {
            "q": "space",
            "genre": "Sci-Fi",
            "genres": ["Sci-Fi"],
            "exclude_genres": ["Horror", "Romance"],
            "published_after": 2018,
            "published_before": 2026,
            "length": "short",
            "series_mode": "standalone",
            "author_familiarity": "new_authors",
            "release_status": "upcoming",
            "source_id": 7,
            "sort": None,
            "tag": "",
            "tags": [],
            "exclude_tags": [],
            "owned_only": False,
            "book_format": "",
            "search_mode": "literal",
            "award": "",
            "honor_level": "",
        }

        added_saved = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json=_saved_preset_payload(),
        )
        assert added_saved.status_code == 200
        saved_preset = added_saved.json()["preset"]
        assert saved_preset["view"] == "saved"
        # Shortlist strips discover source_id and retains sort
        assert saved_preset["filters"] == {
            "q": "chambers",
            "genre": "Sci-Fi",
            "genres": ["Sci-Fi"],
            "exclude_genres": ["Horror"],
            "published_after": 2018,
            "published_before": None,
            "length": "short",
            "series_mode": "standalone",
            "author_familiarity": "read_authors",
            "release_status": "published",
            "source_id": None,
            "sort": "oldest_saved",
            "tag": "staff-picks",
            "tags": ["staff-picks"],
            "exclude_tags": [],
            "owned_only": False,
            "book_format": "",
            "search_mode": "literal",
            "award": "",
            "honor_level": "",
        }

        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        assert len(reloaded.json()["saved_filter_presets"]) == 2

        deleted = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={"operation": "delete", "id": discover_preset["id"]},
        )
        assert deleted.status_code == 200
        assert deleted.json()["changed"] is True
        assert deleted.json()["preset"]["id"] == discover_preset["id"]
        assert [p["id"] for p in deleted.json()["saved_filter_presets"]] == [
            saved_preset["id"]
        ]

        missing_delete = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={"operation": "delete", "id": "does-not-exist"},
        )
        assert missing_delete.status_code == 200
        assert missing_delete.json()["changed"] is False
        assert missing_delete.json()["preset"] is None


def test_filter_presets_multi_tag_and_exclude_tags_round_trip():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        added = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "WWII Nonfiction",
                "view": "saved",
                "filters": {
                    "tags": ["  france ", "wwii", "FRANCE"],
                    "exclude_tags": ["fiction", "wwii", "FICTION", "biography"],
                },
            },
        )
        assert added.status_code == 200
        preset = added.json()["preset"]
        assert preset["filters"]["tags"] == ["france", "wwii"]
        assert preset["filters"]["exclude_tags"] == ["fiction", "biography"]
        assert preset["filters"]["tag"] == "france"

        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        presets = reloaded.json()["saved_filter_presets"]
        assert len(presets) == 1
        assert presets[0]["filters"]["tags"] == ["france", "wwii"]
        assert presets[0]["filters"]["exclude_tags"] == ["fiction", "biography"]

        # Legacy single-tag payload still normalizes into tags=[tag]
        legacy = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Legacy Single Tag",
                "view": "saved",
                "filters": {"tag": "  classics "},
            },
        )
        assert legacy.status_code == 200
        legacy_filters = legacy.json()["preset"]["filters"]
        assert legacy_filters["tag"] == "classics"
        assert legacy_filters["tags"] == ["classics"]
        assert legacy_filters["exclude_tags"] == []


def test_filter_presets_multi_genre_intersection_round_trip():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        discover_added = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Sci-Fi Mystery",
                "view": "discover",
                "filters": {
                    "genres": ["  Science Fiction ", "Mystery", "science fiction"],
                    "exclude_genres": ["Horror", "mystery", "HORROR"],
                },
            },
        )
        assert discover_added.status_code == 200
        discover_filters = discover_added.json()["preset"]["filters"]
        assert discover_filters["genres"] == ["Science Fiction", "Mystery"]
        assert discover_filters["genre"] == "Science Fiction"
        assert discover_filters["exclude_genres"] == ["Horror"]

        shortlist_added = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Shortlist Sci-Fi Mystery",
                "view": "saved",
                "filters": {
                    "genres": ["Science Fiction", "Mystery"],
                    "exclude_genres": ["Romance", "Science Fiction"],
                },
            },
        )
        assert shortlist_added.status_code == 200
        shortlist_filters = shortlist_added.json()["preset"]["filters"]
        assert shortlist_filters["genres"] == ["Science Fiction", "Mystery"]
        assert shortlist_filters["genre"] == "Science Fiction"
        assert shortlist_filters["exclude_genres"] == ["Romance"]

        # Legacy single-genre payload still normalizes into genres=[genre]
        legacy_added = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Legacy Single Genre",
                "view": "discover",
                "filters": {
                    "genre": "  Fantasy ",
                    "exclude_genres": ["fantasy", "Horror"],
                },
            },
        )
        assert legacy_added.status_code == 200
        legacy_filters = legacy_added.json()["preset"]["filters"]
        assert legacy_filters["genre"] == "Fantasy"
        assert legacy_filters["genres"] == ["Fantasy"]
        assert legacy_filters["exclude_genres"] == ["Horror"]

        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        by_name = {p["name"]: p["filters"] for p in reloaded.json()["saved_filter_presets"]}
        assert by_name["Sci-Fi Mystery"]["genres"] == ["Science Fiction", "Mystery"]
        assert by_name["Shortlist Sci-Fi Mystery"]["genres"] == ["Science Fiction", "Mystery"]
        assert by_name["Legacy Single Genre"]["genres"] == ["Fantasy"]
        assert by_name["Legacy Single Genre"]["genre"] == "Fantasy"


def test_filter_presets_validation_rejects_empty_long_duplicate_and_invalid_filters():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        empty_name = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={"operation": "add", "name": "   ", "view": "saved", "filters": {}},
        )
        assert empty_name.status_code == 400
        assert "name" in empty_name.json()["detail"].lower()

        long_name = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={"operation": "add", "name": "a" * 41, "view": "saved", "filters": {}},
        )
        assert long_name.status_code == 400
        assert "40" in long_name.json()["detail"]

        bad_years = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Bad years",
                "view": "discover",
                "filters": {"published_after": 2024, "published_before": 2020},
            },
        )
        assert bad_years.status_code == 400
        assert "year" in bad_years.json()["detail"].lower()

        bad_sort = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Bad sort",
                "view": "saved",
                "filters": {"sort": "invalid_sort"},
            },
        )
        assert bad_sort.status_code == 400
        assert "sort" in bad_sort.json()["detail"].lower()

        first = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json=_saved_preset_payload("Quick sci-fi"),
        )
        assert first.status_code == 200

        duplicate = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json=_saved_preset_payload("quick SCI-FI"),
        )
        assert duplicate.status_code == 400
        assert "already exists" in duplicate.json()["detail"].lower()

        # Same name in a different view is allowed and gets a unique ID
        other_view = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json=_discover_preset_payload("Quick sci-fi"),
        )
        assert other_view.status_code == 200
        assert other_view.json()["preset"]["id"] == "quick-sci-fi-2"


def test_filter_presets_enforces_max_twenty_four_presets_per_profile():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        views = ("discover", "saved", "history")
        for idx in range(1, 25):
            res = client.post(
                "/api/settings/filter-presets",
                headers=headers,
                json={
                    "operation": "add",
                    "name": f"Preset {idx}",
                    "view": views[(idx - 1) % 3],
                    "filters": {"length": "short"},
                },
            )
            assert res.status_code == 200
            assert len(res.json()["saved_filter_presets"]) == idx

        twenty_fifth = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Preset 25",
                "view": "discover",
                "filters": {},
            },
        )
        assert twenty_fifth.status_code == 400
        assert "24" in twenty_fifth.json()["detail"]

        # Updating an existing preset at max capacity still succeeds
        updated_at_cap = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "update",
                "id": "preset-1",
                "name": "Preset 1 Renamed",
                "view": "discover",
                "filters": {"length": "long"},
            },
        )
        assert updated_at_cap.status_code == 200
        assert updated_at_cap.json()["preset"]["name"] == "Preset 1 Renamed"
        assert len(updated_at_cap.json()["saved_filter_presets"]) == 24


def test_filter_presets_are_isolated_per_profile():
    with TestClient(main.app) as client:
        headers_a = authenticated_headers()
        second = profiles.create_account("reader-b", "another-secret-pass-123")
        profiles.update_password(second["id"], "another-secret-pass-123")
        main._ensure_profile_database(second["profile_id"])
        session_b, _ = profiles.create_session(second["id"])
        headers_b = {"x-bookward-session": session_b}

        res_a = client.post(
            "/api/settings/filter-presets",
            headers=headers_a,
            json=_saved_preset_payload("Reader A view"),
        )
        assert res_a.status_code == 200

        settings_b = client.get("/api/settings", headers=headers_b)
        assert settings_b.status_code == 200
        assert settings_b.json()["saved_filter_presets"] == []


def test_filter_presets_allow_custom_shortlist_sort_and_preserve_stored_presets():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        added_custom = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "My custom shelf",
                "view": "saved",
                "filters": {
                    "genre": "Sci-Fi",
                    "sort": "custom",
                },
            },
        )
        assert added_custom.status_code == 200
        custom_preset = added_custom.json()["preset"]
        assert custom_preset["view"] == "saved"
        assert custom_preset["filters"]["sort"] == "custom"

        # Case-insensitive and whitespace-trimmed normalization
        added_trimmed = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Trimmed custom shelf",
                "view": "saved",
                "filters": {
                    "sort": " CUSTOM ",
                },
            },
        )
        assert added_trimmed.status_code == 200
        assert added_trimmed.json()["preset"]["filters"]["sort"] == "custom"

        # Discover presets still clear sort to None even when sort="custom" is sent
        added_discover = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Discover custom ignored",
                "view": "discover",
                "filters": {
                    "genre": "Sci-Fi",
                    "sort": "custom",
                },
            },
        )
        assert added_discover.status_code == 200
        assert added_discover.json()["preset"]["filters"]["sort"] is None

        # Unknown sort values still return HTTP 400
        bad_sort = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Unsupported sort",
                "view": "saved",
                "filters": {
                    "sort": "unsupported_sort",
                },
            },
        )
        assert bad_sort.status_code == 400
        assert "sort" in bad_sort.json()["detail"].lower()

        # Reloading through GET /api/settings preserves saved custom presets
        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        reloaded_presets = reloaded.json()["saved_filter_presets"]
        by_name = {preset["name"]: preset for preset in reloaded_presets}
        assert by_name["My custom shelf"]["filters"]["sort"] == "custom"
        assert by_name["Trimmed custom shelf"]["filters"]["sort"] == "custom"
        assert by_name["Discover custom ignored"]["filters"]["sort"] is None

    # parse_saved_filter_presets preserves stored sort="custom" presets
    parsed = database.parse_saved_filter_presets(
        [
            {
                "id": "custom-order",
                "name": "Custom order",
                "view": "saved",
                "filters": {"sort": "custom"},
            },
            {
                "id": "custom-order-trimmed",
                "name": "Custom order trimmed",
                "view": "saved",
                "filters": {"sort": " CUSTOM "},
            },
            {
                "id": "discover-custom",
                "name": "Discover custom",
                "view": "discover",
                "filters": {"sort": "custom"},
            },
            {
                "id": "invalid-sort",
                "name": "Invalid sort",
                "view": "saved",
                "filters": {"sort": "not_a_sort"},
            },
        ]
    )
    assert [preset["id"] for preset in parsed] == [
        "custom-order",
        "custom-order-trimmed",
        "discover-custom",
    ]
    assert parsed[0]["filters"]["sort"] == "custom"
    assert parsed[1]["filters"]["sort"] == "custom"
    assert parsed[2]["filters"]["sort"] is None


def test_filter_presets_persist_owned_format_and_search_mode_with_validation():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        # Shortlist persists owned_only, book_format, and search_mode
        added_saved = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Owned ebooks semantic",
                "view": "saved",
                "filters": {
                    "q": "cozy space station",
                    "owned_only": True,
                    "book_format": " EBOOK ",
                    "search_mode": " SEMANTIC ",
                },
            },
        )
        assert added_saved.status_code == 200
        saved_filters = added_saved.json()["preset"]["filters"]
        assert saved_filters["owned_only"] is True
        assert saved_filters["book_format"] == "ebook"
        assert saved_filters["search_mode"] == "semantic"

        # Discover persists search_mode and normalizes owned_only and book_format
        added_discover = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Semantic discover",
                "view": "discover",
                "filters": {
                    "q": "found family",
                    "owned_only": True,
                    "book_format": "ebook",
                    "search_mode": "semantic",
                },
            },
        )
        assert added_discover.status_code == 200
        discover_filters = added_discover.json()["preset"]["filters"]
        assert discover_filters["owned_only"] is False
        assert discover_filters["book_format"] == ""
        assert discover_filters["search_mode"] == "semantic"

        # Invalid book_format on saved returns HTTP 400
        bad_format = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Invalid format",
                "view": "saved",
                "filters": {"book_format": "hardcover"},
            },
        )
        assert bad_format.status_code == 400
        assert "format" in bad_format.json()["detail"].lower()

        # Invalid search_mode on both views returns HTTP 400
        for view_name in ("saved", "discover"):
            bad_mode = client.post(
                "/api/settings/filter-presets",
                headers=headers,
                json={
                    "operation": "add",
                    "name": f"Invalid mode {view_name}",
                    "view": view_name,
                    "filters": {"search_mode": "fuzzy"},
                },
            )
            assert bad_mode.status_code == 400
            assert "search mode" in bad_mode.json()["detail"].lower()

        # Round-trip reload via GET /api/settings preserves all three fields
        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        by_name = {p["name"]: p for p in reloaded.json()["saved_filter_presets"]}
        assert by_name["Owned ebooks semantic"]["filters"]["owned_only"] is True
        assert by_name["Owned ebooks semantic"]["filters"]["book_format"] == "ebook"
        assert by_name["Owned ebooks semantic"]["filters"]["search_mode"] == "semantic"
        assert by_name["Semantic discover"]["filters"]["owned_only"] is False
        assert by_name["Semantic discover"]["filters"]["book_format"] == ""
        assert by_name["Semantic discover"]["filters"]["search_mode"] == "semantic"

    # Legacy 12-field presets parse cleanly with backward-compatible defaults
    legacy_parsed = database.parse_saved_filter_presets(
        [
            {
                "id": "legacy-saved",
                "name": "Legacy saved",
                "view": "saved",
                "filters": {
                    "q": "chambers",
                    "genre": "Sci-Fi",
                    "exclude_genres": [],
                    "published_after": None,
                    "published_before": None,
                    "length": "short",
                    "series_mode": "all",
                    "author_familiarity": "all",
                    "release_status": "all",
                    "source_id": None,
                    "sort": "score",
                    "tag": "",
                },
            },
            {
                "id": "invalid-format-stored",
                "name": "Invalid format stored",
                "view": "saved",
                "filters": {"book_format": "papyrus"},
            },
            {
                "id": "invalid-mode-stored",
                "name": "Invalid mode stored",
                "view": "discover",
                "filters": {"search_mode": "vector"},
            },
        ]
    )
    assert [preset["id"] for preset in legacy_parsed] == ["legacy-saved"]
    assert legacy_parsed[0]["filters"]["owned_only"] is False
    assert legacy_parsed[0]["filters"]["book_format"] == ""
    assert legacy_parsed[0]["filters"]["search_mode"] == "literal"


def test_filter_presets_history_view_round_trip_and_validation():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        added = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Owned missing covers",
                "view": "history",
                "filters": {
                    "q": "  le guin ",
                    "genre": "Sci-Fi",
                    "length": "unknown",
                    "tag": "  favorites ",
                    "tags": ["favorites", "classic"],
                    "exclude_tags": ["boring", "CLASSIC"],
                    "owned_only": True,
                    "book_format": "print",
                    "sort": "rating_high",
                    "rating": "5",
                    "year": "2024",
                    "author": "ursula k. le guin",
                    "series_key": "earthsea",
                    "source": "goodreads",
                    "exclusion": "excluded",
                    "shelf_location": "Living room A2",
                    "inventory_status": "missing",
                    "copy_condition": "worn",
                    "acquisition_source": "Powell's",
                    "recommended_by": "Sam",
                    "on_loan_only": True,
                    "on_hold_only": False,
                    "pace": "slow",
                    "moods": ["reflective", "dark", "reflective"],
                    "missing_metadata": "cover_url",
                    "setting_place": "Archipelago",
                    "setting_period": "Ancient",
                },
            },
        )
        assert added.status_code == 200, added.text
        preset = added.json()["preset"]
        assert preset["id"] == "owned-missing-covers"
        assert preset["view"] == "history"
        assert preset["filters"] == {
            "q": "le guin",
            "genre": "Sci-Fi",
            "genres": ["Sci-Fi"],
            "exclude_genres": [],
            "published_after": None,
            "published_before": None,
            "length": "unknown",
            "series_mode": "all",
            "author_familiarity": "all",
            "release_status": "all",
            "source_id": None,
            "sort": "rating_high",
            "tag": "favorites",
            "tags": ["favorites", "classic"],
            "exclude_tags": ["boring"],
            "owned_only": True,
            "book_format": "print",
            "search_mode": "literal",
            "award": "",
            "honor_level": "",
            "rating": "5",
            "year": "2024",
            "author": "ursula k. le guin",
            "series_key": "earthsea",
            "source": "goodreads",
            "exclusion": "excluded",
            "shelf_location": "Living room A2",
            "inventory_status": "missing",
            "copy_condition": "worn",
            "acquisition_source": "Powell's",
            "recommended_by": "Sam",
            "on_loan_only": True,
            "on_hold_only": False,
            "pace": "slow",
            "moods": ["dark", "reflective"],
            "missing_metadata": "cover_url",
            "setting_place": "Archipelago",
            "setting_period": "Ancient",
        }

        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        assert reloaded.json()["saved_filter_presets"] == [preset]

        # Reject invalid history-specific fields
        invalid_cases = [
            {"rating": "6"},
            {"year": "202"},
            {"exclusion": "maybe"},
            {"inventory_status": "lost"},
            {"copy_condition": "mint"},
            {"pace": "turbo"},
            {"moods": ["nonexistent"]},
            {"missing_metadata": "synopsis"},
            {"sort": "oldest_saved"},
            {"length": "giant"},
        ]
        for idx, bad_filters in enumerate(invalid_cases):
            bad_res = client.post(
                "/api/settings/filter-presets",
                headers=headers,
                json={
                    "operation": "add",
                    "name": f"Bad history {idx}",
                    "view": "history",
                    "filters": bad_filters,
                },
            )
            assert bad_res.status_code == 400, (bad_filters, bad_res.text)


def test_filter_presets_update_in_place_rename_and_overwrite():
    with TestClient(main.app) as client:
        headers = authenticated_headers()
        first = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json=_discover_preset_payload("Sci-Fi picks"),
        )
        second = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Missing pages",
                "view": "history",
                "filters": {"owned_only": True, "missing_metadata": "page_count"},
            },
        )
        assert first.status_code == 200
        assert second.status_code == 200
        discover_id = first.json()["preset"]["id"]
        history_id = second.json()["preset"]["id"]

        # Rename and add an excluded genre on Discover preset while preserving ID and order
        updated_discover = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "update",
                "id": discover_id,
                "name": "Sci-Fi no thriller",
                "view": "discover",
                "filters": {
                    **first.json()["preset"]["filters"],
                    "exclude_genres": ["Horror", "Romance", "Thriller"],
                },
            },
        )
        assert updated_discover.status_code == 200, updated_discover.text
        body = updated_discover.json()
        assert body["changed"] is True
        assert body["preset"]["id"] == discover_id
        assert body["preset"]["name"] == "Sci-Fi no thriller"
        assert body["preset"]["filters"]["exclude_genres"] == [
            "Horror",
            "Romance",
            "Thriller",
        ]
        assert [p["id"] for p in body["saved_filter_presets"]] == [
            discover_id,
            history_id,
        ]

        # Rename-only update on History preset (omitting filters preserves existing filters)
        renamed_history = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "update",
                "id": history_id,
                "name": "Audit pages",
            },
        )
        assert renamed_history.status_code == 200
        assert renamed_history.json()["changed"] is True
        assert renamed_history.json()["preset"]["id"] == history_id
        assert renamed_history.json()["preset"]["name"] == "Audit pages"
        assert renamed_history.json()["preset"]["filters"]["owned_only"] is True
        assert (
            renamed_history.json()["preset"]["filters"]["missing_metadata"]
            == "page_count"
        )

        # No-op update returns changed=False
        noop = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "update",
                "id": history_id,
                "name": "Audit pages",
            },
        )
        assert noop.status_code == 200
        assert noop.json()["changed"] is False

        # Changing view is rejected
        wrong_view = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "update",
                "id": history_id,
                "name": "Audit pages",
                "view": "discover",
            },
        )
        assert wrong_view.status_code == 400

        # Missing ID is rejected
        missing = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "update",
                "id": "no-such-preset",
                "name": "Renamed",
            },
        )
        assert missing.status_code == 400
        assert "not found" in missing.json()["detail"].lower()

        # Duplicate name within same view is rejected
        third = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Five stars",
                "view": "history",
                "filters": {"rating": "5"},
            },
        )
        assert third.status_code == 200
        dup = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "update",
                "id": third.json()["preset"]["id"],
                "name": "audit pages",
                "view": "history",
            },
        )
        assert dup.status_code == 400
        assert "already exists" in dup.json()["detail"].lower()


def test_filter_presets_custom_field_round_trip_and_normalization():
    with TestClient(main.app) as client:
        headers = authenticated_headers()

        # Shortlist preset normalizes field/operator/value and persists across reload
        added_saved = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Signed shortlist",
                "view": "saved",
                "filters": {
                    "custom_field": {
                        "field": "  Signed_Copy ",
                        "operator": "EQ",
                        "value": " true ",
                    },
                },
            },
        )
        assert added_saved.status_code == 200, added_saved.text
        saved_filters = added_saved.json()["preset"]["filters"]
        assert saved_filters["custom_field"] == {
            "field": "signed_copy",
            "operator": "eq",
            "value": "true",
        }

        # History preset preserves contains operator and value
        added_history = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Gifts from Alice",
                "view": "history",
                "filters": {
                    "custom_field": {
                        "field": "gift_giver",
                        "operator": "contains",
                        "value": "  Alice  ",
                    },
                },
            },
        )
        assert added_history.status_code == 200, added_history.text
        history_filters = added_history.json()["preset"]["filters"]
        assert history_filters["custom_field"] == {
            "field": "gift_giver",
            "operator": "contains",
            "value": "Alice",
        }

        # Reload verifies persistence in settings
        reloaded = client.get("/api/settings", headers=headers)
        assert reloaded.status_code == 200
        by_name = {
            p["name"]: p["filters"]
            for p in reloaded.json()["saved_filter_presets"]
        }
        assert by_name["Signed shortlist"]["custom_field"] == {
            "field": "signed_copy",
            "operator": "eq",
            "value": "true",
        }
        assert by_name["Gifts from Alice"]["custom_field"] == {
            "field": "gift_giver",
            "operator": "contains",
            "value": "Alice",
        }

        # Empty custom_field value omits custom_field from persisted filters
        empty_cf = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "No custom field",
                "view": "saved",
                "filters": {
                    "custom_field": {
                        "field": "signed_copy",
                        "operator": "eq",
                        "value": "   ",
                    },
                },
            },
        )
        assert empty_cf.status_code == 200
        assert "custom_field" not in empty_cf.json()["preset"]["filters"]

        # Discover presets ignore custom_field
        discover_cf = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Discover ignores custom",
                "view": "discover",
                "filters": {
                    "custom_field": {
                        "field": "signed_copy",
                        "operator": "eq",
                        "value": "true",
                    },
                },
            },
        )
        assert discover_cf.status_code == 200
        assert "custom_field" not in discover_cf.json()["preset"]["filters"]

        # Invalid operator is rejected with 400
        bad_op = client.post(
            "/api/settings/filter-presets",
            headers=headers,
            json={
                "operation": "add",
                "name": "Bad custom op",
                "view": "history",
                "filters": {
                    "custom_field": {
                        "field": "gift_giver",
                        "operator": "regex",
                        "value": "Alice",
                    },
                },
            },
        )
        assert bad_op.status_code == 400
        assert "operator" in bad_op.json()["detail"].lower()