import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO_ROOT / "compose.yaml"
COMPOSE_GPU_PATH = REPO_ROOT / "compose.gpu.yaml"
DOTENV_EXAMPLE_PATH = REPO_ROOT / ".env.example"
AGENTS_DOC_PATH = REPO_ROOT / "AGENTS.md"
README_DOC_PATH = REPO_ROOT / "README.md"
WEB_DOCKERFILE_PATH = REPO_ROOT / "Dockerfile"
ENGINE_DOCKERFILE_PATH = REPO_ROOT / "engine" / "Dockerfile"


_COMPOSE_IMAGE_PIN_RE = re.compile(
    r"^(?P<repo>(?:[a-z0-9.-]+(?::\d+)?/)?[a-z0-9._/-]+):"
    r"(?P<tag>[A-Za-z0-9][A-Za-z0-9._-]*)@sha256:(?P<digest>[0-9a-f]{64})$"
)


def _validate_compose_image_pins(compose: dict) -> list[str]:
    errors: list[str] = []
    services = compose.get("services")
    if not isinstance(services, dict):
        return ["Compose config must define a services mapping"]

    for service_name, service_config in services.items():
        if not isinstance(service_config, dict) or "image" not in service_config:
            continue
        image = service_config["image"]
        if not isinstance(image, str) or not image.strip():
            errors.append(f"services.{service_name}.image must be a non-empty string")
            continue
        match = _COMPOSE_IMAGE_PIN_RE.fullmatch(image)
        if match is None:
            errors.append(
                f"services.{service_name}.image must pin a version tag and 64-character lowercase @sha256: digest, got: {image!r}"
            )
            continue
        if match.group("tag").lower() == "latest":
            errors.append(
                f"services.{service_name}.image must not use the mutable :latest tag, got: {image!r}"
            )
    return errors


def _load_yaml(path: Path) -> dict:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _parse_dotenv(text: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        assert sep == "=", f"Malformed .env.example line: {raw_line!r}"
        entries[key.strip()] = value.strip()
    return entries


def _interpolate_compose_default(template: str, env: dict[str, str]) -> str:
    def _replace(match: re.Match[str]) -> str:
        var_name, default_value = match.group(1), match.group(2)
        val = env.get(var_name, "")
        return val if val != "" else default_value

    return re.sub(r"\$\{([A-Z0-9_]+):-([^}]*)\}", _replace, template)


def _join_continued_lines(text: str) -> list[str]:
    logical_lines: list[str] = []
    buffer = ""
    for raw_line in text.splitlines():
        stripped_right = raw_line.rstrip()
        if stripped_right.endswith("\\"):
            buffer += stripped_right[:-1] + " "
        else:
            buffer += stripped_right
            logical_lines.append(" ".join(buffer.split()))
            buffer = ""
    if buffer:
        logical_lines.append(" ".join(buffer.split()))
    return logical_lines


def _extract_smoke_section(doc_text: str) -> list[str]:
    logical_lines = _join_continued_lines(doc_text)
    smoke_lines = [
        line
        for line in logical_lines
        if "SMOKE_PORT=" in line
        or "bookward-smoke" in line
        or ("BOOKWARD_SMOKE_URL=" in line and "community_smoke.py" in line)
    ]
    assert smoke_lines, "Expected bookward-smoke commands in documentation"
    return smoke_lines


def _has_docker_compose() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(
        ["docker", "compose", "version"],
        capture_output=True,
        text=True,
        check=False,
    )
    return probe.returncode == 0


def test_compose_parameterizes_host_port_and_preserves_container_ports():
    compose = _load_yaml(COMPOSE_PATH)
    services = compose["services"]

    afterword = services["afterword"]
    assert afterword["ports"] == ["${BIND_ADDRESS:-127.0.0.1}:${HOST_PORT:-3000}:3000"]

    port_spec = afterword["ports"][0]
    assert _interpolate_compose_default(port_spec, {}) == "127.0.0.1:3000:3000"
    assert _interpolate_compose_default(port_spec, {"HOST_PORT": ""}) == "127.0.0.1:3000:3000"
    assert (
        _interpolate_compose_default(port_spec, {"BIND_ADDRESS": "0.0.0.0", "HOST_PORT": "13000"})
        == "0.0.0.0:13000:3000"
    )

    web_dockerfile = WEB_DOCKERFILE_PATH.read_text(encoding="utf-8")
    assert "PORT=3000" in web_dockerfile
    assert "EXPOSE 3000" in web_dockerfile

    engine = services["engine"]
    assert "ports" not in engine
    assert engine["expose"] == ["8000"]


def test_compose_configures_fast_startup_probes_while_dockerfiles_keep_steady_state_interval():
    compose = _load_yaml(COMPOSE_PATH)
    services = compose["services"]

    expected_startup_probe = {
        "start_period": "10s",
        "start_interval": "2s",
    }
    for service_name in ("afterword", "engine"):
        healthcheck = services[service_name].get("healthcheck")
        assert healthcheck == expected_startup_probe, (
            f"Expected {service_name}.healthcheck == {expected_startup_probe}, got {healthcheck!r}"
        )

    assert services["afterword"]["depends_on"] == {
        "engine": {"condition": "service_healthy"}
    }

    web_dockerfile = WEB_DOCKERFILE_PATH.read_text(encoding="utf-8")
    engine_dockerfile = ENGINE_DOCKERFILE_PATH.read_text(encoding="utf-8")
    assert "HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD node -e" in web_dockerfile
    assert "--start-interval" not in web_dockerfile
    assert (
        'HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD ["python", "-c",'
        in engine_dockerfile
    )
    assert "--start-interval" not in engine_dockerfile


def test_dotenv_example_and_readme_document_host_port():
    dotenv_text = DOTENV_EXAMPLE_PATH.read_text(encoding="utf-8")
    dotenv_entries = _parse_dotenv(dotenv_text)
    assert dotenv_entries.get("BIND_ADDRESS") == "127.0.0.1"
    assert dotenv_entries.get("HOST_PORT") == "3000"

    dotenv_keys = list(dotenv_entries)
    assert dotenv_keys.index("HOST_PORT") == dotenv_keys.index("BIND_ADDRESS") + 1

    readme_text = README_DOC_PATH.read_text(encoding="utf-8")
    host_port_rows = [
        line
        for line in readme_text.splitlines()
        if line.startswith("|") and "`HOST_PORT`" in line
    ]
    assert len(host_port_rows) == 1
    assert "3000" in host_port_rows[0]
    assert "`ORIGIN`" in host_port_rows[0]
    assert "`AFTERWORD_PUBLIC_URL`" in host_port_rows[0]


@pytest.mark.parametrize("doc_path", [AGENTS_DOC_PATH, README_DOC_PATH], ids=["AGENTS.md", "README.md"])
def test_smoke_docs_isolate_dotenv_port_and_auth_overrides(doc_path: Path):
    doc_text = doc_path.read_text(encoding="utf-8")
    smoke_lines = _extract_smoke_section(doc_text)

    assert 'SMOKE_PORT="${SMOKE_PORT:-13000}"' in smoke_lines

    compose_smoke_cmds = [line for line in smoke_lines if "bookward-smoke" in line]
    assert len(compose_smoke_cmds) == 3, (
        f"Expected up, logs, and down bookward-smoke commands in {doc_path.name}, got: {compose_smoke_cmds!r}"
    )
    for cmd in compose_smoke_cmds:
        assert "docker compose --env-file /dev/null -p bookward-smoke" in cmd, (
            f"Missing '--env-file /dev/null' before '-p bookward-smoke' in {doc_path.name}: {cmd!r}"
        )

    up_cmds = [cmd for cmd in compose_smoke_cmds if " up " in cmd]
    assert len(up_cmds) == 1
    up_cmd = up_cmds[0]
    assert 'HOST_PORT="$SMOKE_PORT"' in up_cmd
    assert 'ORIGIN="http://127.0.0.1:$SMOKE_PORT"' in up_cmd
    assert 'AFTERWORD_PUBLIC_URL="http://127.0.0.1:$SMOKE_PORT"' in up_cmd
    assert "ADDRESS_HEADER=x-forwarded-for" in up_cmd
    assert "XFF_DEPTH=1" in up_cmd
    assert "OIDC_AUTO_LOGIN=false" in up_cmd
    assert "AFTERWORD_AUTH_PASSWORD=" in up_cmd
    assert "OIDC_ISSUER=" in up_cmd
    assert "EMBEDDING_BACKEND=local" in up_cmd
    assert "--wait" in up_cmd
    assert ":3000" not in up_cmd

    runner_cmds = [line for line in smoke_lines if "scripts/community_smoke.py" in line]
    assert len(runner_cmds) == 1
    runner_cmd = runner_cmds[0]
    assert 'BOOKWARD_SMOKE_URL="http://127.0.0.1:$SMOKE_PORT"' in runner_cmd
    assert "BOOKWARD_SMOKE_FULL_STACK=1" in runner_cmd
    assert ":3000" not in runner_cmd

    logs_cmds = [cmd for cmd in compose_smoke_cmds if " logs " in cmd]
    assert len(logs_cmds) == 1
    assert "Rate-limited login password verification" in logs_cmds[0]

    down_cmds = [cmd for cmd in compose_smoke_cmds if " down -v" in cmd]
    assert len(down_cmds) == 1


def test_agents_and_readme_smoke_blocks_remain_identical():
    agents_smoke = _extract_smoke_section(AGENTS_DOC_PATH.read_text(encoding="utf-8"))
    readme_smoke = _extract_smoke_section(README_DOC_PATH.read_text(encoding="utf-8"))
    assert agents_smoke == readme_smoke


@pytest.mark.skipif(not _has_docker_compose(), reason="docker compose CLI not installed")
def test_docker_compose_cli_blocks_dotenv_leakage_and_overrides_host_port(tmp_path: Path):
    shutil.copy2(COMPOSE_PATH, tmp_path / "compose.yaml")
    shutil.copy2(COMPOSE_GPU_PATH, tmp_path / "compose.gpu.yaml")
    (tmp_path / ".env").write_text(
        "\n".join(
            [
                "HOST_PORT=9999",
                "ORIGIN=https://leaked.example",
                "AFTERWORD_PUBLIC_URL=https://leaked.example",
                "AFTERWORD_AUTH_PASSWORD=leaked-secret",
                "OIDC_ISSUER=https://idp.leaked.example",
                "OIDC_AUTO_LOGIN=true",
                "EMBEDDING_BACKEND=openai",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    clean_env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("AFTERWORD_", "OIDC_", "EMBEDDING_", "ENGINE_"))
        and k not in {"ORIGIN", "HOST_PORT", "BIND_ADDRESS", "PROTOCOL_HEADER", "HOST_HEADER"}
    }

    default_rendered = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "--profile",
            "ollama",
            "-f",
            "compose.yaml",
            "-f",
            "compose.gpu.yaml",
            "config",
        ],
        cwd=tmp_path,
        env={**clean_env, "HOST_PORT": ""},
        capture_output=True,
        text=True,
        check=True,
    )
    parsed_default = yaml.safe_load(default_rendered.stdout)
    afterword_default = parsed_default["services"]["afterword"]
    engine_default = parsed_default["services"]["engine"]
    assert str(afterword_default["ports"][0]["published"]) == "3000"
    assert int(afterword_default["ports"][0]["target"]) == 3000
    assert afterword_default["environment"]["ORIGIN"] == ""
    assert afterword_default["environment"]["OIDC_AUTO_LOGIN"] == "false"
    assert engine_default["environment"]["AFTERWORD_AUTH_PASSWORD"] == ""
    assert engine_default["environment"]["AFTERWORD_OIDC_ISSUER"] == ""
    assert engine_default["environment"]["AFTERWORD_EMBEDDING_BACKEND"] == "local"
    assert afterword_default["healthcheck"]["start_period"] == "10s"
    assert afterword_default["healthcheck"]["start_interval"] == "2s"
    assert engine_default["healthcheck"]["start_period"] == "10s"
    assert engine_default["healthcheck"]["start_interval"] == "2s"

    smoke_rendered = subprocess.run(
        [
            "docker",
            "compose",
            "--env-file",
            "/dev/null",
            "-p",
            "bookward-smoke",
            "-f",
            "compose.yaml",
            "config",
        ],
        cwd=tmp_path,
        env={
            **clean_env,
            "HOST_PORT": "13000",
            "ORIGIN": "http://127.0.0.1:13000",
            "AFTERWORD_PUBLIC_URL": "http://127.0.0.1:13000",
            "OIDC_AUTO_LOGIN": "false",
            "EMBEDDING_BACKEND": "local",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    parsed_smoke = yaml.safe_load(smoke_rendered.stdout)
    afterword_smoke = parsed_smoke["services"]["afterword"]
    engine_smoke = parsed_smoke["services"]["engine"]
    assert str(afterword_smoke["ports"][0]["published"]) == "13000"
    assert int(afterword_smoke["ports"][0]["target"]) == 3000
    assert afterword_smoke["environment"]["ORIGIN"] == "http://127.0.0.1:13000"
    assert engine_smoke["environment"]["AFTERWORD_PUBLIC_URL"] == "http://127.0.0.1:13000"
    assert engine_smoke["environment"]["AFTERWORD_AUTH_PASSWORD"] == ""


def test_compose_and_dotenv_wire_oidc_allowed_hosts(monkeypatch):
    from afterword_engine.config import Settings

    dotenv_entries = _parse_dotenv(DOTENV_EXAMPLE_PATH.read_text(encoding="utf-8"))
    assert dotenv_entries.get("OIDC_ALLOWED_HOSTS") == ""

    compose = _load_yaml(COMPOSE_PATH)
    afterword_env = compose["services"]["afterword"]["environment"]
    assert afterword_env.get("OIDC_ALLOWED_HOSTS") == "${OIDC_ALLOWED_HOSTS:-}"
    assert _interpolate_compose_default(afterword_env["OIDC_ALLOWED_HOSTS"], {}) == ""
    assert (
        _interpolate_compose_default(
            afterword_env["OIDC_ALLOWED_HOSTS"],
            {"OIDC_ALLOWED_HOSTS": "keycloak,authelia"},
        )
        == "keycloak,authelia"
    )

    engine_env = compose["services"]["engine"]["environment"]
    assert engine_env.get("AFTERWORD_OIDC_ALLOWED_HOSTS") == "${OIDC_ALLOWED_HOSTS:-}"
    assert (
        _interpolate_compose_default(engine_env["AFTERWORD_OIDC_ALLOWED_HOSTS"], {})
        == ""
    )
    assert (
        _interpolate_compose_default(
            engine_env["AFTERWORD_OIDC_ALLOWED_HOSTS"],
            {"OIDC_ALLOWED_HOSTS": "keycloak,authelia"},
        )
        == "keycloak,authelia"
    )

    monkeypatch.delenv("AFTERWORD_OIDC_ALLOWED_HOSTS", raising=False)
    assert Settings().oidc_allowed_hosts == ""
    monkeypatch.setenv("AFTERWORD_OIDC_ALLOWED_HOSTS", "keycloak, authelia")
    assert Settings().oidc_allowed_hosts == "keycloak, authelia"


def test_compose_pins_service_images_with_version_tags_and_digests():
    compose = _load_yaml(COMPOSE_PATH)
    assert "image" in compose["services"]["ollama"]
    assert _validate_compose_image_pins(compose) == []

    compose_gpu = _load_yaml(COMPOSE_GPU_PATH)
    assert _validate_compose_image_pins(compose_gpu) == []


@pytest.mark.parametrize(
    ("bad_image", "expected_fragment"),
    [
        (
            "ollama/ollama@sha256:" + "a" * 64,
            "must pin a version tag and 64-character lowercase @sha256: digest",
        ),
        (
            "ollama/ollama:0.40.19",
            "must pin a version tag and 64-character lowercase @sha256: digest",
        ),
        (
            "ollama/ollama:latest@sha256:" + "a" * 64,
            "must not use the mutable :latest tag",
        ),
        (
            "ollama/ollama:latest",
            "must pin a version tag and 64-character lowercase @sha256: digest",
        ),
        (
            "ollama/ollama:0.40.19@sha256:7e8c7ba3",
            "must pin a version tag and 64-character lowercase @sha256: digest",
        ),
        (
            "ollama/ollama:0.40.19@sha256:" + "A" * 64,
            "must pin a version tag and 64-character lowercase @sha256: digest",
        ),
    ],
    ids=[
        "untagged-with-digest",
        "unpinned-no-digest",
        "latest-with-digest",
        "latest-without-digest",
        "truncated-digest",
        "uppercase-digest",
    ],
)
def test_validate_compose_image_pins_rejects_unpinned_or_malformed_images(
    bad_image: str, expected_fragment: str
):
    errors = _validate_compose_image_pins({"services": {"ollama": {"image": bad_image}}})
    assert len(errors) == 1
    assert "services.ollama.image" in errors[0]
    assert expected_fragment in errors[0]

