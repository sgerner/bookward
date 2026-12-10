import hashlib
from pathlib import Path
import re
import uuid
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from afterword_engine import database, main, profiles
from afterword_engine.config import settings
from afterword_engine.main import api_v1, app
from auth_helpers import authenticated_headers


def _setup_temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    monkeypatch.setattr(settings, "service_secret", "")
    profiles.initialize_auth()
    database.initialize(seed_demo=False)


def _registered_v1_operations() -> list[tuple[str, str]]:
    operations: list[tuple[str, str]] = []
    for route in api_v1.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in sorted((route.methods or set()) - {"HEAD", "OPTIONS"}):
            operations.append((route.path, method))
    operations.sort()
    return operations


def test_public_v1_openapi_schema_filters_to_v1_routes_and_security_schemes(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    expected_ops = _registered_v1_operations()

    with TestClient(app) as client:
        for method in ("GET", "HEAD"):
            resp = client.request(method, "/api/v1/openapi.json")
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("application/json")
            assert "max-age=" in resp.headers.get("cache-control", "")

        schema = client.get("/api/v1/openapi.json").json()
        assert schema["info"]["title"] == "Bookward API"
        assert schema["info"]["version"] == "1"

        paths = schema["paths"]
        assert paths
        for path_key in paths:
            assert path_key == "/api/v1" or path_key.startswith("/api/v1/"), path_key
        assert "/api/settings" not in paths
        assert "/api/auth/login" not in paths
        assert "/api/v1/docs" not in paths
        assert "/api/v1/openapi.json" not in paths

        schema_ops: list[tuple[str, str]] = []
        for path_key, path_item in paths.items():
            for http_method, operation in path_item.items():
                if http_method.lower() in {"get", "post", "put", "delete", "patch"}:
                    schema_ops.append((path_key, http_method.upper()))
                    assert operation["security"] == [
                        {"HTTPBearer": []},
                        {"APIKeyHeader": []},
                    ]
        schema_ops.sort()
        assert schema_ops == expected_ops

        schemes = schema["components"]["securitySchemes"]
        assert schemes["HTTPBearer"] == {"type": "http", "scheme": "bearer"}
        assert schemes["APIKeyHeader"] == {
            "type": "apiKey",
            "in": "header",
            "name": "X-API-Key",
        }
        assert "FeedbackIn" in schema["components"]["schemas"]
        assert "SourceIn" in schema["components"]["schemas"]

        # Caching returns the same object across requests.
        assert main._public_v1_openapi_schema() is main._public_v1_openapi_schema()


def test_public_v1_swagger_ui_and_vendored_assets_are_same_origin(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)

    with TestClient(app) as client:
        for method in ("GET", "HEAD"):
            docs_resp = client.request(method, "/api/v1/docs")
            assert docs_resp.status_code == 200
            assert docs_resp.headers["content-type"].startswith("text/html")

        html = client.get("/api/v1/docs").text
        assert '<html lang="en">' in html
        assert "/api/v1/openapi.json" in html
        assert "/api/v1/docs/assets/swagger-ui-bundle.js" in html
        assert "/api/v1/docs/assets/swagger-ui.css" in html
        assert "/api/v1/docs/assets/bookward-a11y.css" in html
        assert "/api/v1/docs/assets/bookward-a11y.js" in html
        assert html.index("/api/v1/docs/assets/swagger-ui.css") < html.index(
            "/api/v1/docs/assets/bookward-a11y.css"
        )
        assert html.index("/api/v1/docs/assets/swagger-ui-bundle.js") < html.index(
            "/api/v1/docs/assets/bookward-a11y.js"
        )
        assert "BookwardSwaggerA11yPlugin" in html
        assert "/favicon.svg" in html
        assert not re.search(r"https?://", html), f"External URL found in Swagger UI HTML: {html}"

        js_resp = client.get("/api/v1/docs/assets/swagger-ui-bundle.js")
        assert js_resp.status_code == 200
        assert js_resp.headers["content-type"].startswith("application/javascript")
        assert len(js_resp.content) > 10_000
        assert client.head("/api/v1/docs/assets/swagger-ui-bundle.js").status_code == 200

        css_resp = client.get("/api/v1/docs/assets/swagger-ui.css")
        assert css_resp.status_code == 200
        assert css_resp.headers["content-type"].startswith("text/css")
        assert len(css_resp.content) > 1_000
        assert client.head("/api/v1/docs/assets/swagger-ui.css").status_code == 200

        a11y_css_resp = client.get("/api/v1/docs/assets/bookward-a11y.css")
        assert a11y_css_resp.status_code == 200
        assert a11y_css_resp.headers["content-type"].startswith("text/css")
        assert len(a11y_css_resp.content) > 100
        assert client.head("/api/v1/docs/assets/bookward-a11y.css").status_code == 200

        a11y_js_resp = client.get("/api/v1/docs/assets/bookward-a11y.js")
        assert a11y_js_resp.status_code == 200
        assert a11y_js_resp.headers["content-type"].startswith("application/javascript")
        assert b"BookwardSwaggerA11yPlugin" in a11y_js_resp.content
        assert client.head("/api/v1/docs/assets/bookward-a11y.js").status_code == 200

        # Unknown or traversal asset paths are rejected with 404.
        assert client.get("/api/v1/docs/assets/unknown.js").status_code == 404
        assert client.get("/api/v1/docs/assets/LICENSE").status_code == 404
        assert client.get("/api/v1/docs/assets/..%2F..%2Fmain.py").status_code == 404


def test_vendored_swagger_ui_assets_match_version_checksums():
    swagger_dir = Path(main.__file__).resolve().parent / "static" / "swagger_ui"
    version_lines = (swagger_dir / "VERSION").read_text(encoding="utf-8").splitlines()
    expected_digests: dict[str, str] = {}
    for line in version_lines:
        match = re.match(r"^([0-9a-f]{64})\s+(\S+)$", line.strip())
        if match:
            digest, filename = match.groups()
            expected_digests[filename] = digest

    assert set(expected_digests) == {"LICENSE", "swagger-ui-bundle.js", "swagger-ui.css"}
    for filename, expected_digest in expected_digests.items():
        actual_digest = hashlib.sha256((swagger_dir / filename).read_bytes()).hexdigest()
        assert actual_digest == expected_digest, (
            f"Vendored Swagger UI asset {filename} checksum mismatch: "
            f"{actual_digest} != {expected_digest}"
        )


def test_public_v1_docs_enforce_service_auth_and_preserve_operational_token_gate(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    service_header_val = uuid.uuid4().hex
    monkeypatch.setattr(settings, "service_secret", service_header_val)

    with TestClient(app) as client:
        # Missing or wrong service header is rejected even on doc routes.
        for doc_path in (
            "/api/v1/openapi.json",
            "/api/v1/docs",
            "/api/v1/docs/assets/swagger-ui.css",
        ):
            missing = client.get(doc_path)
            assert missing.status_code == 403
            assert missing.json()["code"] == "service_auth_mismatch"

            wrong = client.get(doc_path, headers={"x-bookward-service": uuid.uuid4().hex})
            assert wrong.status_code == 403

            ok = client.get(doc_path, headers={"x-bookward-service": service_header_val})
            assert ok.status_code == 200

        # Non-GET/HEAD requests to doc routes and operational endpoints still require an API token.
        service_headers = {"x-bookward-service": service_header_val}
        assert client.post("/api/v1/docs", headers=service_headers).status_code == 401
        assert client.get("/api/v1/recommendations", headers=service_headers).status_code == 401
        assert client.get("/api/v1", headers=service_headers).status_code == 401


def test_api_root_dynamically_lists_all_v1_routes_and_public_doc_urls(tmp_path, monkeypatch):
    _setup_temp_db(tmp_path, monkeypatch)
    expected_ops = _registered_v1_operations()

    with TestClient(app) as client:
        session_headers = authenticated_headers()
        created = client.post(
            "/api/settings/api-tokens",
            json={"name": "Discovery client"},
            headers=session_headers,
        )
        assert created.status_code == 200
        token_headers = {"Authorization": f"Bearer {created.json()['token']}"}

        root = client.get("/api/v1", headers=token_headers)
        assert root.status_code == 200
        payload = root.json()

        assert payload["documentation"] == {
            "swagger_ui": "/api/v1/docs",
            "openapi": "/api/v1/openapi.json",
        }
        endpoints = payload["endpoints"]
        assert len(endpoints) == len(expected_ops)

        returned_ops = []
        for descriptor in endpoints.values():
            method, path = descriptor.split(" ", 1)
            returned_ops.append((path, method))
        # Deterministically sorted by (path, method).
        assert returned_ops == expected_ops
        assert endpoints["reading_history"] == "GET /api/v1/reading-history"
        assert endpoints["reading_history_rating"] == "PUT /api/v1/reading-history/{read_id}"
        assert endpoints["reading_history_delete"] == "DELETE /api/v1/reading-history/{read_id}"
        assert endpoints["digest_preview"] == "GET /api/v1/digest/preview"
        assert endpoints["recommendations"] == "GET /api/v1/recommendations"
