from __future__ import annotations

import pytest

from afterword_engine.security import (
    SAFE_SERVICE_PATH_RE,
    canonical_service_url,
    looks_like_local_host,
)


class TestCanonicalServiceUrl:
    def test_default_flags_allow_empty_path_and_percent_in_base_path(self) -> None:
        url, host = canonical_service_url("https://Service.Example.com./")
        assert str(url) == "https://service.example.com"
        assert host == "service.example.com"

        url_pct, host_pct = canonical_service_url("https://example.com/my%20api", "/v1/items")
        assert str(url_pct) == "https://example.com/my%20api/v1/items"
        assert host_pct == "example.com"

    def test_embedding_flags_default_empty_path_to_root(self) -> None:
        url, host = canonical_service_url(
            "http://ollama:11434/",
            "",
            reject_percent_in_base_path=True,
            default_root_path=True,
        )
        assert str(url) == "http://ollama:11434/"
        assert host == "ollama"

    def test_embedding_flags_reject_percent_in_base_path_only(self) -> None:
        with pytest.raises(ValueError, match="Service URL must be a plain HTTP\\(S\\) origin"):
            canonical_service_url(
                "https://example.com/my%20api",
                "/v1/embeddings",
                reject_percent_in_base_path=True,
                default_root_path=True,
            )

        url, host = canonical_service_url(
            "https://example.com/v1",
            "/models/my%20model",
            reject_percent_in_base_path=True,
            default_root_path=True,
        )
        assert str(url) == "https://example.com/v1/models/my%20model"
        assert host == "example.com"

    @pytest.mark.parametrize(
        "bad_base",
        [
            "https://example.com/./v1",
            "https://example.com/v1/..",
            "https://example.com/a/./b",
            "https://example.com/a/../b",
            "https://example.com/a\\b",
            "https://example.com/\\foo",
            "ftp://example.com",
            "https://user:pass@example.com",
            "https://example.com?q=1",
            "https://example.com#frag",
            "https://example.com:0",
            "",
        ],
    )
    @pytest.mark.parametrize("strict", [False, True])
    def test_rejects_dot_segments_backslashes_and_invalid_origins(
        self, bad_base: str, strict: bool
    ) -> None:
        with pytest.raises(ValueError, match="Service URL must be a plain HTTP\\(S\\) origin"):
            canonical_service_url(
                bad_base,
                "/api",
                reject_percent_in_base_path=strict,
                default_root_path=strict,
            )

    def test_ipv6_literals_preserved_with_brackets_in_authority(self) -> None:
        url, host = canonical_service_url("http://[::1]:11434", "/api/embed")
        assert str(url) == "http://[::1]:11434/api/embed"
        assert host == "::1"

        url_no_port, host_no_port = canonical_service_url(
            "https://[2001:db8::1]/v1/",
            "/embeddings",
            reject_percent_in_base_path=True,
            default_root_path=True,
        )
        assert str(url_no_port) == "https://[2001:db8::1]/v1/embeddings"
        assert host_no_port == "2001:db8::1"

    def test_rejects_unsafe_suffix_against_safe_service_path_re(self) -> None:
        assert SAFE_SERVICE_PATH_RE.fullmatch("/v1/models/foo%20bar:run") is not None
        assert SAFE_SERVICE_PATH_RE.fullmatch("/v1/models?x=1") is None
        with pytest.raises(ValueError, match="Service URL must be a plain HTTP\\(S\\) origin"):
            canonical_service_url("https://example.com", "/v1/models?x=1")
        with pytest.raises(ValueError, match="Service URL must be a plain HTTP\\(S\\) origin"):
            canonical_service_url(
                "https://example.com",
                "no-leading-slash",
                reject_percent_in_base_path=True,
                default_root_path=True,
            )


class TestLooksLikeLocalHost:
    @pytest.mark.parametrize(
        "host",
        [
            "127.0.0.1",
            "127.0.1.1",
            "::1",
            "[::1]",
            "10.0.0.8",
            "172.16.0.5",
            "192.168.1.42",
            "fc00::1",
            "[fd12:3456::1]",
            "localhost",
            "LOCALHOST.",
            "api.localhost",
            "ollama.local",
            "llm.internal",
            "nas.lan",
            "router.home.arpa",
            "ollama",
            "engine",
        ],
    )
    def test_local_hosts_return_true(self, host: str) -> None:
        assert looks_like_local_host(host) is True

    @pytest.mark.parametrize(
        "host",
        [
            "",
            "   ",
            "169.254.169.254",
            "fe80::1",
            "[fe80::1]",
            "224.0.0.1",
            "ff02::1",
            "0.0.0.0",
            "::",
            "[::]",
            "93.184.216.34",
            "2001:4860:4860::8888",
            "[2001:4860:4860::8888]",
            "api.openai.com",
            "embeddings.example.com.",
        ],
    )
    def test_non_local_and_disallowed_special_hosts_return_false(self, host: str) -> None:
        assert looks_like_local_host(host) is False
