from collections.abc import Iterable
import importlib.metadata
from itertools import permutations
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tomllib

from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
AGENTS_DOC_PATH = REPO_ROOT / "AGENTS.md"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
CODEQL_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "codeql.yml"
PUBLISH_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "publish.yml"
ENGINE_DOCKERFILE_PATH = REPO_ROOT / "engine" / "Dockerfile"
DEPENDABOT_CONFIG_PATH = REPO_ROOT / ".github" / "dependabot.yml"
ENGINE_PYPROJECT_PATH = REPO_ROOT / "engine" / "pyproject.toml"
ENGINE_UV_LOCK_PATH = REPO_ROOT / "engine" / "uv.lock"


def _load_workflow(path: Path) -> dict:
    loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _load_toml(path: Path) -> dict:
    loaded = tomllib.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def _parse_lower_bound_specifier(specifier: SpecifierSet) -> Version | None:
    clauses = list(specifier)
    if not clauses:
        return None
    lower_bounds: list[Version] = []
    for clause in clauses:
        if clause.operator != ">=":
            return None
        try:
            lower_bounds.append(Version(clause.version))
        except InvalidVersion:
            return None
    return max(lower_bounds)


def _normalize_marker(raw_marker: str | None) -> str:
    if not raw_marker:
        return ""
    return str(Requirement(f"placeholder; {raw_marker}").marker)


def _collect_active_extras(pyproject: dict, uv_lock: dict) -> dict[str, set[str]]:
    active_extras: dict[str, set[str]] = {}
    project_name = canonicalize_name(pyproject.get("project", {}).get("name", "bookward-engine"))
    active_extras.setdefault(project_name, set()).add("dev")

    for raw_dep in pyproject.get("project", {}).get("dependencies", []):
        req = Requirement(raw_dep)
        if req.extras:
            active_extras.setdefault(canonicalize_name(req.name), set()).update(
                extra.lower() for extra in req.extras
            )

    for pkg in uv_lock.get("package", []):
        dep_lists: list[list[dict]] = [pkg.get("dependencies", [])]
        dep_lists.extend(pkg.get("optional-dependencies", {}).values())
        dep_lists.extend(pkg.get("dev-dependencies", {}).values())
        for dep_list in dep_lists:
            for dep in dep_list:
                extras = dep.get("extra", [])
                if extras:
                    active_extras.setdefault(canonicalize_name(dep["name"]), set()).update(
                        extra.lower() for extra in extras
                    )
    return active_extras


def _validate_engine_dependabot_groups(pyproject: dict, dependabot: dict) -> list[str]:
    errors: list[str] = []

    build_requires = pyproject.get("build-system", {}).get("requires", [])
    build_group = pyproject.get("dependency-groups", {}).get("build", [])
    if build_requires != build_group:
        errors.append(
            f"build-system.requires ({build_requires}) != dependency-groups.build ({build_group})"
        )

    runtime_packages = {
        canonicalize_name(Requirement(raw).name)
        for raw in pyproject.get("project", {}).get("dependencies", [])
    }

    non_runtime_raw: list[str] = []
    for group_deps in pyproject.get("project", {}).get("optional-dependencies", {}).values():
        non_runtime_raw.extend(group_deps)
    for group_deps in pyproject.get("dependency-groups", {}).values():
        non_runtime_raw.extend(group_deps)
    non_runtime_raw.extend(build_requires)

    non_runtime_packages = {
        canonicalize_name(Requirement(raw).name) for raw in non_runtime_raw
    } - runtime_packages

    uv_updates = [
        entry
        for entry in dependabot.get("updates", [])
        if isinstance(entry, dict)
        and entry.get("package-ecosystem") == "uv"
        and entry.get("directory") == "/engine"
    ]
    if len(uv_updates) != 1:
        return [*errors, f"Expected exactly one uv /engine Dependabot rule, found {len(uv_updates)}"]

    groups = uv_updates[0].get("groups", {})
    runtime_group = groups.get("engine-runtime", {})
    tooling_group = groups.get("engine-tooling", {})

    if runtime_group.get("patterns") != ["*"]:
        errors.append(
            f"engine-runtime.patterns must be ['*'], got {runtime_group.get('patterns')!r}"
        )

    raw_runtime_excludes = runtime_group.get("exclude-patterns", [])
    raw_tooling_patterns = tooling_group.get("patterns", [])
    if tooling_group.get("exclude-patterns", []):
        errors.append(
            f"engine-tooling.exclude-patterns must be empty, got {tooling_group.get('exclude-patterns')!r}"
        )

    runtime_excludes = {canonicalize_name(pattern) for pattern in raw_runtime_excludes}
    tooling_patterns = {canonicalize_name(pattern) for pattern in raw_tooling_patterns}

    missing_excludes = sorted(non_runtime_packages - runtime_excludes)
    if missing_excludes:
        errors.append(
            f"Non-runtime engine packages missing from engine-runtime.exclude-patterns: {missing_excludes}"
        )
    unexpected_excludes = sorted(runtime_excludes - non_runtime_packages)
    if unexpected_excludes:
        errors.append(
            f"Unexpected or runtime packages in engine-runtime.exclude-patterns: {unexpected_excludes}"
        )

    missing_tooling = sorted(non_runtime_packages - tooling_patterns)
    if missing_tooling:
        errors.append(
            f"Non-runtime engine packages missing from engine-tooling.patterns: {missing_tooling}"
        )
    unexpected_tooling = sorted(tooling_patterns - non_runtime_packages)
    if unexpected_tooling:
        errors.append(
            f"Unexpected or runtime packages in engine-tooling.patterns: {unexpected_tooling}"
        )

    return errors


def _validate_engine_overrides(
    pyproject: dict,
    uv_lock: dict,
    distributions: Iterable[object] | None = None,
) -> list[str]:
    errors: list[str] = []
    project_name = canonicalize_name(pyproject.get("project", {}).get("name", "bookward-engine"))

    uv_table = pyproject.get("tool", {}).get("uv", {})
    has_pyproject_key = isinstance(uv_table, dict) and "override-dependencies" in uv_table
    raw_pyproject_overrides = uv_table.get("override-dependencies") if isinstance(uv_table, dict) else None

    parsed_pyproject: list[tuple[str, str, str, Version]] = []
    if has_pyproject_key:
        if not isinstance(raw_pyproject_overrides, list) or not all(
            isinstance(item, str) for item in raw_pyproject_overrides
        ):
            errors.append("engine/pyproject.toml [tool.uv].override-dependencies must be a list of strings")
        elif len(raw_pyproject_overrides) == 0:
            errors.append("engine/pyproject.toml [tool.uv].override-dependencies is empty and should be removed")
        else:
            for raw_item in raw_pyproject_overrides:
                try:
                    req = Requirement(raw_item)
                except InvalidRequirement as exc:
                    errors.append(f"Invalid override requirement {raw_item!r}: {exc}")
                    continue
                if req.url or req.extras:
                    errors.append(
                        f"Override {raw_item!r} must not use URLs or extras; use a lower-bound >=X.Y.Z range"
                    )
                    continue
                lower_bound = _parse_lower_bound_specifier(req.specifier)
                if lower_bound is None:
                    errors.append(
                        f"Override {raw_item!r} in engine/pyproject.toml must use a lower-bound >=X.Y.Z range, not an exact or upper-bounded pin"
                    )
                    continue
                parsed_pyproject.append(
                    (
                        canonicalize_name(req.name),
                        str(req.specifier),
                        str(req.marker) if req.marker else "",
                        lower_bound,
                    )
                )

    manifest_table = uv_lock.get("manifest", {})
    has_manifest_key = isinstance(manifest_table, dict) and "overrides" in manifest_table
    raw_manifest_overrides = manifest_table.get("overrides") if isinstance(manifest_table, dict) else None

    normalized_lock_overrides: list[tuple[str, str, str]] = []
    if has_manifest_key:
        if not isinstance(raw_manifest_overrides, list):
            errors.append("engine/uv.lock [manifest].overrides must be a list")
        elif len(raw_manifest_overrides) == 0:
            errors.append("engine/uv.lock [manifest].overrides is empty and should be removed")
        else:
            for entry in raw_manifest_overrides:
                if not isinstance(entry, dict) or "name" not in entry:
                    errors.append(f"Invalid [manifest].overrides entry in engine/uv.lock: {entry!r}")
                    continue
                name = canonicalize_name(str(entry["name"]))
                raw_spec = str(entry.get("specifier", ""))
                try:
                    spec_set = SpecifierSet(raw_spec)
                    marker = _normalize_marker(entry.get("marker"))
                except (InvalidSpecifier, InvalidRequirement) as exc:
                    errors.append(f"Invalid [manifest].overrides specifier for {name}: {exc}")
                    continue
                if _parse_lower_bound_specifier(spec_set) is None:
                    errors.append(
                        f"Locked override {name}{raw_spec} in engine/uv.lock must use a lower-bound >=X.Y.Z range, not an exact or upper-bounded pin"
                    )
                normalized_lock_overrides.append((name, str(spec_set), marker))

    normalized_pyproject_overrides = [
        (name, spec, marker) for name, spec, marker, _ in parsed_pyproject
    ]
    if sorted(normalized_pyproject_overrides) != sorted(normalized_lock_overrides):
        errors.append(
            "engine/pyproject.toml [tool.uv].override-dependencies "
            f"({normalized_pyproject_overrides}) != engine/uv.lock [manifest].overrides ({normalized_lock_overrides})"
        )

    if not parsed_pyproject:
        return errors

    installed = list(
        importlib.metadata.distributions() if distributions is None else distributions
    )
    active_extras = _collect_active_extras(pyproject, uv_lock)
    locked_packages = uv_lock.get("package", [])

    for target_name, _, _, patched_version in parsed_pyproject:
        matching_locked = [
            pkg
            for pkg in locked_packages
            if isinstance(pkg, dict)
            and canonicalize_name(str(pkg.get("name", ""))) == target_name
        ]
        if not matching_locked:
            errors.append(
                f"Override for {target_name}>={patched_version} does not match any package in engine/uv.lock"
            )
            continue
        for pkg in matching_locked:
            locked_version = Version(str(pkg["version"]))
            if locked_version < patched_version:
                errors.append(
                    f"Override requires {target_name}>={patched_version}, but engine/uv.lock resolves {locked_version}"
                )

        blocking_consumers: list[str] = []
        for dist in installed:
            metadata = getattr(dist, "metadata", None)
            raw_dist_name = (
                metadata.get("Name")
                if metadata is not None and hasattr(metadata, "get")
                else getattr(dist, "name", "")
            )
            if not raw_dist_name:
                continue
            dist_name = canonicalize_name(str(raw_dist_name))
            if dist_name in {project_name, target_name}:
                continue

            for raw_req in getattr(dist, "requires", None) or []:
                try:
                    consumer_req = Requirement(raw_req)
                except InvalidRequirement:
                    continue
                if canonicalize_name(consumer_req.name) != target_name:
                    continue
                if consumer_req.marker is not None:
                    marker_active = consumer_req.marker.evaluate() or any(
                        consumer_req.marker.evaluate({"extra": extra})
                        for extra in active_extras.get(dist_name, ())
                    )
                    if not marker_active:
                        continue
                if not consumer_req.specifier.contains(patched_version, prereleases=True):
                    blocking_consumers.append(f"{dist_name} ({raw_req})")

        if not blocking_consumers:
            errors.append(
                f"Override for {target_name}>={patched_version} is stale or unused: "
                f"no installed consumer blocks {patched_version}"
            )

    return errors


def _unwrap_gha_expression(raw: str) -> str:
    match = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", raw.strip())
    assert match is not None, f"Expected GitHub Actions expression, got: {raw!r}"
    return match.group(1)


def _evaluate_ci_cancel_in_progress(expr: str, github_ref: str) -> bool:
    """Evaluate simple GitHub Actions boolean concurrency expressions against github.ref."""
    inner = _unwrap_gha_expression(expr)
    clauses = [clause.strip() for clause in inner.split("&&")]
    assert clauses, f"Empty expression: {expr!r}"

    results: list[bool] = []
    for clause in clauses:
        neq_match = re.fullmatch(r"github\.ref\s*!=\s*'([^']*)'", clause)
        if neq_match:
            results.append(github_ref != neq_match.group(1))
            continue

        not_startswith_match = re.fullmatch(
            r"!\s*startsWith\(\s*github\.ref\s*,\s*'([^']*)'\s*\)",
            clause,
        )
        if not_startswith_match:
            prefix = not_startswith_match.group(1).lower()
            results.append(not github_ref.lower().startswith(prefix))
            continue

        raise AssertionError(f"Unsupported CI cancel-in-progress clause: {clause!r}")

    return all(results)


def _render_group(template: str, *, workflow: str, ref: str) -> str:
    return (
        template.replace("${{ github.workflow }}", workflow)
        .replace("${{ github.ref }}", ref)
    )


def _release_step(publish_workflow: dict) -> dict:
    steps = publish_workflow["jobs"]["publish"]["steps"]
    for step in steps:
        if step.get("id") == "release":
            return step
    raise AssertionError("Missing Determine latest release step (id: release)")


def _run_determine_latest_release_outputs(
    repo_dir: Path,
    release_script: str,
    release_tag: str,
    owner: str = "sgerner",
) -> dict[str, str]:
    output_file = repo_dir / "github_output.txt"
    output_file.write_text("", encoding="utf-8")
    env = {
        **os.environ,
        "OWNER": owner,
        "RELEASE": release_tag,
        "GITHUB_OUTPUT": str(output_file),
    }
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", release_script],
        cwd=repo_dir,
        env=env,
        check=True,
    )
    return dict(
        line.split("=", 1)
        for line in output_file.read_text(encoding="utf-8").splitlines()
        if "=" in line
    )


def _run_determine_latest_release(
    repo_dir: Path,
    release_script: str,
    release_tag: str,
    owner: str = "sgerner",
) -> str:
    return _run_determine_latest_release_outputs(
        repo_dir,
        release_script,
        release_tag,
        owner=owner,
    )["latest"]


def _init_git_repo(repo_dir: Path, tags: list[str] | tuple[str, ...] = ()) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Bookward Test",
            "-c",
            "user.email=test@bookward.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "--allow-empty",
            "-q",
            "-m",
            "initial",
        ],
        cwd=repo_dir,
        check=True,
    )
    for tag in tags:
        _add_git_tag(repo_dir, tag)


def _add_git_tag(repo_dir: Path, tag: str) -> None:
    subprocess.run(
        ["git", "-c", "tag.gpgsign=false", "tag", tag],
        cwd=repo_dir,
        check=True,
    )


def test_ci_workflow_runs_engine_pytest_and_protects_main_and_tag_refs():
    ci = _load_workflow(CI_WORKFLOW_PATH)

    concurrency = ci.get("concurrency")
    assert isinstance(concurrency, dict)
    assert concurrency.get("group") == "ci-${{ github.workflow }}-${{ github.ref }}"

    cancel_expr = concurrency.get("cancel-in-progress")
    assert isinstance(cancel_expr, str)
    assert "refs/heads/main" in cancel_expr
    assert "refs/tags/" in cancel_expr

    assert _evaluate_ci_cancel_in_progress(cancel_expr, "refs/heads/main") is False
    assert _evaluate_ci_cancel_in_progress(cancel_expr, "refs/tags/v1.0.0") is False
    assert _evaluate_ci_cancel_in_progress(cancel_expr, "refs/tags/v2.10.3") is False
    assert _evaluate_ci_cancel_in_progress(cancel_expr, "refs/pull/42/merge") is True
    assert _evaluate_ci_cancel_in_progress(cancel_expr, "refs/heads/feature-x") is True

    engine_steps = ci["jobs"]["engine"]["steps"]
    pytest_commands = [
        step.get("run", "")
        for step in engine_steps
        if "pytest" in step.get("run", "")
    ]
    assert any("engine/tests" in cmd for cmd in pytest_commands)


def test_codeql_workflow_analyzes_actions_js_ts_and_python_with_isolated_categories():
    codeql = _load_workflow(CODEQL_WORKFLOW_PATH)

    assert codeql.get("permissions") == {
        "contents": "read",
        "security-events": "write",
    }

    analyze_job = codeql["jobs"]["analyze"]
    strategy = analyze_job["strategy"]
    assert strategy.get("fail-fast") is False
    assert strategy["matrix"]["language"] == [
        "actions",
        "javascript-typescript",
        "python",
    ]

    steps = analyze_job["steps"]
    init_steps = [
        step
        for step in steps
        if str(step.get("uses", "")).startswith("github/codeql-action/init@")
    ]
    assert len(init_steps) == 1
    assert init_steps[0].get("with") == {
        "languages": "${{ matrix.language }}",
        "queries": "security-extended",
    }

    analyze_steps = [
        step
        for step in steps
        if str(step.get("uses", "")).startswith("github/codeql-action/analyze@")
    ]
    assert len(analyze_steps) == 1
    assert analyze_steps[0].get("with") == {
        "category": "/language:${{ matrix.language }}",
    }


def test_ci_setup_uv_steps_match_dockerfile_pin_and_pyproject_bounds():
    ci = _load_workflow(CI_WORKFLOW_PATH)

    dockerfile_lines = [
        line.strip()
        for line in ENGINE_DOCKERFILE_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert dockerfile_lines, "engine/Dockerfile must not be empty"
    export_from_match = re.fullmatch(
        r"FROM\s+ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)-python3\.12-[^\s@]+@sha256:[0-9a-f]{64}\s+AS\s+export",
        dockerfile_lines[0],
    )
    assert export_from_match is not None, (
        "Expected digest-pinned ghcr.io/astral-sh/uv export stage on line 1, "
        f"got: {dockerfile_lines[0]!r}"
    )
    dockerfile_uv_version = export_from_match.group(1)
    pinned_version = Version(dockerfile_uv_version)

    pyproject = tomllib.loads(ENGINE_PYPROJECT_PATH.read_text(encoding="utf-8"))
    required_version_raw = pyproject.get("tool", {}).get("uv", {}).get("required-version")
    assert isinstance(required_version_raw, str) and required_version_raw.strip(), (
        "engine/pyproject.toml must define [tool.uv].required-version"
    )
    assert required_version_raw == f"~={pinned_version.major}.{pinned_version.minor}.0"

    required_spec = SpecifierSet(required_version_raw)
    assert pinned_version in required_spec
    assert Version(f"{pinned_version.major}.{pinned_version.minor}.0") in required_spec
    assert Version(f"{pinned_version.major}.{pinned_version.minor + 1}.0") not in required_spec

    setup_uv_jobs: dict[str, list[dict]] = {}
    uv_cli_jobs: set[str] = set()
    for job_id, job in ci["jobs"].items():
        steps = job.get("steps", [])
        matches = [
            step
            for step in steps
            if str(step.get("uses", "")).startswith("astral-sh/setup-uv@")
        ]
        if matches:
            setup_uv_jobs[job_id] = matches
        if any(re.search(r"(?:^|\s)uv\s+", step.get("run", "")) for step in steps):
            uv_cli_jobs.add(job_id)

    assert set(setup_uv_jobs) == {"engine", "smoke"}
    assert uv_cli_jobs == set(setup_uv_jobs)

    checksum_values: set[str | None] = set()
    for job_id, steps in setup_uv_jobs.items():
        assert len(steps) == 1
        step = steps[0]
        assert re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", step["uses"]), (
            f"jobs.{job_id} setup-uv action must be pinned to a full commit SHA: {step['uses']!r}"
        )

        step_with = step.get("with")
        assert isinstance(step_with, dict), f"jobs.{job_id} setup-uv step missing 'with' inputs"
        assert step_with.get("version") == dockerfile_uv_version
        step_checksum = step_with.get("checksum")
        if step_checksum is not None:
            assert isinstance(step_checksum, str) and re.fullmatch(
                r"[0-9a-f]{64}", step_checksum
            ), f"jobs.{job_id} setup-uv checksum must be a 64-char hex SHA-256: {step_checksum!r}"
        checksum_values.add(step_checksum)
        assert step_with.get("working-directory") == "engine"
        assert step_with.get("require-checksums") is True
        assert step_with.get("enable-cache") is True
        assert step_with.get("prune-cache") is True

        working_dir = REPO_ROOT / step_with["working-directory"]
        assert (working_dir / "pyproject.toml").is_file()

        cache_glob = step_with.get("cache-dependency-glob")
        assert cache_glob == "uv.lock"
        resolved_lockfiles = sorted(working_dir.glob(cache_glob))
        assert resolved_lockfiles == [REPO_ROOT / "engine" / "uv.lock"]

    assert len(checksum_values) == 1, (
        f"setup-uv checksum inputs drifted across jobs: {sorted(str(v) for v in checksum_values)}"
    )

    agents_doc = AGENTS_DOC_PATH.read_text(encoding="utf-8")
    section_match = re.search(
        r"^## Engine dependencies and lockfiles\n(.*?)(?=^## |\Z)",
        agents_doc,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert section_match is not None, "AGENTS.md missing '## Engine dependencies and lockfiles' section"
    lockfile_section = section_match.group(1)
    assert "required-version" in lockfile_section
    assert required_version_raw in lockfile_section
    assert dockerfile_uv_version in lockfile_section
    assert ".github/workflows/ci.yml" in lockfile_section
    assert "engine/Dockerfile" in lockfile_section


def test_ci_workflow_engine_compiles_all_python_trees_and_verifies_clis():
    ci = _load_workflow(CI_WORKFLOW_PATH)
    agents_md = AGENTS_DOC_PATH.read_text(encoding="utf-8")
    pyproject = tomllib.loads(ENGINE_PYPROJECT_PATH.read_text(encoding="utf-8"))

    # Keep playwright out of engine dependencies while compiling root scripts/.
    declared_deps = [
        *pyproject["project"]["dependencies"],
        *(
            dep
            for group in pyproject["project"].get("optional-dependencies", {}).values()
            for dep in group
        ),
    ]
    assert all("playwright" not in dep.lower() for dep in declared_deps)

    steps_by_name = {
        step["name"]: step["run"]
        for step in ci["jobs"]["engine"]["steps"]
        if "name" in step and "run" in step
    }

    compile_cmd = steps_by_name["Python compilation"].strip()
    expected_targets = ("engine/afterword_engine", "engine/scripts", "engine/tests", "scripts")
    assert compile_cmd == (
        "uv run --project engine python -m compileall -q " + " ".join(expected_targets)
    )
    assert compile_cmd in agents_md

    tracked_py = subprocess.run(
        ["git", "ls-files", "*.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert len(tracked_py) >= 131
    assert "scripts/reflow_overlay_audit.py" in tracked_py
    for rel_path in tracked_py:
        assert any(
            rel_path == target or rel_path.startswith(f"{target}/")
            for target in expected_targets
        ), f"Tracked Python file {rel_path!r} is outside compileall targets {expected_targets}"

    auth_cli_cmd = steps_by_name["Verify auth_admin CLI"].strip()
    assert "python -m afterword_engine.auth_admin --help" in auth_cli_cmd
    assert "list" in auth_cli_cmd
    assert "restore" in auth_cli_cmd
    assert "--confirm" in auth_cli_cmd
    assert "AFTERWORD_DB" in auth_cli_cmd
    assert "AFTERWORD_BACKUP_DIR" in auth_cli_cmd
    assert auth_cli_cmd in agents_md

    scripts_cmd = steps_by_name["Verify engine scripts"].strip()
    assert "importlib.import_module" in scripts_cmd
    assert "ArgumentParser" in scripts_cmd
    assert "--help" in scripts_cmd
    assert "refresh_embedding_representation_private_aggregate.py" in scripts_cmd
    assert scripts_cmd in agents_md

    # Execute the exact CI steps offline against the active interpreter.
    python_bin = shlex.quote(sys.executable)
    for step_name in ("Python compilation", "Verify auth_admin CLI", "Verify engine scripts"):
        raw_script = steps_by_name[step_name]
        offline_script = raw_script.replace("uv run --project engine python", python_bin)
        subprocess.run(
            ["bash", "-euo", "pipefail", "-c", offline_script],
            cwd=REPO_ROOT,
            check=True,
        )


def test_ci_containers_job_runs_full_stack_proxy_smoke_and_checks_lockout_logs():
    ci = _load_workflow(CI_WORKFLOW_PATH)
    container_steps = ci["jobs"]["containers"]["steps"]
    smoke_step = next(
        step for step in container_steps if step.get("name") == "Boot and smoke-test containers"
    )
    run_script = smoke_step["run"]

    assert "openssl rand -hex 32" in run_script
    assert "isolated-smoke-service" not in run_script
    assert "ADDRESS_HEADER=x-forwarded-for" in run_script
    assert "XFF_DEPTH=1" in run_script
    assert "BOOKWARD_SMOKE_FULL_STACK=1" in run_script
    assert "8000:8000" not in run_script

    engine_health_idx = run_script.index("wait_for_healthy bookward-smoke-engine")
    web_health_idx = run_script.index("wait_for_healthy bookward-smoke-web")
    smoke_exec_idx = run_script.index("python /tmp/community_smoke.py")
    log_check_idx = run_script.index("Rate-limited login password verification")
    assert engine_health_idx < web_health_idx < smoke_exec_idx < log_check_idx


def test_dependabot_routes_all_non_runtime_engine_packages_to_engine_tooling():
    pyproject = _load_toml(ENGINE_PYPROJECT_PATH)
    dependabot = _load_workflow(DEPENDABOT_CONFIG_PATH)

    assert _validate_engine_dependabot_groups(pyproject, dependabot) == []

    uv_entry = next(
        entry
        for entry in dependabot["updates"]
        if entry.get("package-ecosystem") == "uv" and entry.get("directory") == "/engine"
    )
    assert "hatchling" in uv_entry["groups"]["engine-runtime"]["exclude-patterns"]
    assert "hatchling" in uv_entry["groups"]["engine-tooling"]["patterns"]


def test_engine_manifests_contain_zero_exact_or_satisfied_overrides():
    pyproject = _load_toml(ENGINE_PYPROJECT_PATH)
    uv_lock = _load_toml(ENGINE_UV_LOCK_PATH)

    assert _validate_engine_overrides(pyproject, uv_lock) == []
    assert "override-dependencies" not in pyproject.get("tool", {}).get("uv", {})
    assert "overrides" not in uv_lock.get("manifest", {})


def test_engine_override_and_dependabot_validators_enforce_lower_bound_and_group_rules():
    class _FakeDist:
        def __init__(self, name: str, requires: list[str]):
            self.metadata = {"Name": name}
            self.requires = requires

    base_pyproject = _load_toml(ENGINE_PYPROJECT_PATH)
    base_dependabot = _load_workflow(DEPENDABOT_CONFIG_PATH)

    drifted_dependabot = yaml.safe_load(DEPENDABOT_CONFIG_PATH.read_text(encoding="utf-8"))
    for entry in drifted_dependabot["updates"]:
        if entry.get("package-ecosystem") == "uv" and entry.get("directory") == "/engine":
            entry["groups"]["engine-runtime"]["exclude-patterns"] = [
                p for p in entry["groups"]["engine-runtime"]["exclude-patterns"] if p != "hatchling"
            ]
            entry["groups"]["engine-tooling"]["patterns"] = [
                p for p in entry["groups"]["engine-tooling"]["patterns"] if p != "hatchling"
            ]
    group_errors = _validate_engine_dependabot_groups(base_pyproject, drifted_dependabot)
    assert any("engine-runtime.exclude-patterns: ['hatchling']" in err for err in group_errors)
    assert any("engine-tooling.patterns: ['hatchling']" in err for err in group_errors)

    mismatched_build_pyproject = {
        **base_pyproject,
        "build-system": {"requires": ["hatchling==1.34.0"], "build-backend": "hatchling.build"},
    }
    assert any(
        "build-system.requires" in err
        for err in _validate_engine_dependabot_groups(mismatched_build_pyproject, base_dependabot)
    )

    locked_pillow = {"package": [{"name": "pillow", "version": "13.0.0"}]}
    blocking_dists = [
        _FakeDist(
            "fastembed",
            ["pillow>=10.3.0,<13.0 ; python_version >= '3.10'"],
        )
    ]
    satisfied_dists = [
        _FakeDist(
            "fastembed",
            ["pillow>=10.3.0,<14.0 ; python_version >= '3.10'"],
        )
    ]

    # Exact pin is rejected even when an installed consumer still blocks the patched version.
    exact_errors = _validate_engine_overrides(
        {**base_pyproject, "tool": {"uv": {"override-dependencies": ["pillow==13.0.0"]}}},
        {**locked_pillow, "manifest": {"overrides": [{"name": "pillow", "specifier": "==13.0.0"}]}},
        distributions=blocking_dists,
    )
    assert len(exact_errors) >= 1
    assert all("lower-bound >=X.Y.Z" in err or "override-dependencies" in err for err in exact_errors)

    # Upper-bounded range is rejected because it blocks future Dependabot major updates.
    upper_bounded_errors = _validate_engine_overrides(
        {**base_pyproject, "tool": {"uv": {"override-dependencies": ["pillow>=13.0.0,<14.0"]}}},
        {**locked_pillow, "manifest": {"overrides": [{"name": "pillow", "specifier": ">=13.0.0, <14.0"}]}},
        distributions=blocking_dists,
    )
    assert any("lower-bound >=X.Y.Z" in err for err in upper_bounded_errors)

    # Stale uv.lock [manifest].overrides is rejected when pyproject.toml removes overrides without relocking.
    stale_lock_errors = _validate_engine_overrides(
        base_pyproject,
        {**locked_pillow, "manifest": {"overrides": [{"name": "pillow", "specifier": ">=13.0.0"}]}},
        distributions=blocking_dists,
    )
    assert any("!= engine/uv.lock [manifest].overrides" in err for err in stale_lock_errors)

    # Lower-bound security override is allowed while at least one installed consumer still blocks X.Y.Z.
    assert (
        _validate_engine_overrides(
            {**base_pyproject, "tool": {"uv": {"override-dependencies": ["pillow>=13.0.0"]}}},
            {**locked_pillow, "manifest": {"overrides": [{"name": "pillow", "specifier": ">=13.0.0"}]}},
            distributions=blocking_dists,
        )
        == []
    )

    # Once all installed consumers allow X.Y.Z, the lower-bound override is rejected as stale.
    satisfied_errors = _validate_engine_overrides(
        {**base_pyproject, "tool": {"uv": {"override-dependencies": ["pillow>=13.0.0"]}}},
        {**locked_pillow, "manifest": {"overrides": [{"name": "pillow", "specifier": ">=13.0.0"}]}},
        distributions=satisfied_dists,
    )
    assert any("stale or unused" in err for err in satisfied_errors)

def test_publish_workflow_serializes_duplicate_tag_runs_and_ghcr_pushes():
    ci = _load_workflow(CI_WORKFLOW_PATH)
    publish = _load_workflow(PUBLISH_WORKFLOW_PATH)

    assert publish.get("permissions") == {"contents": "read"}

    top_concurrency = publish.get("concurrency")
    assert top_concurrency == {
        "group": "publish-${{ github.ref }}",
        "cancel-in-progress": False,
    }

    caller_group = _render_group(
        top_concurrency["group"],
        workflow=publish["name"],
        ref="refs/tags/v1.2.3",
    )
    called_group = _render_group(
        ci["concurrency"]["group"],
        workflow=publish["name"],
        ref="refs/tags/v1.2.3",
    )
    assert caller_group == "publish-refs/tags/v1.2.3"
    assert called_group == "ci-Publish containers-refs/tags/v1.2.3"
    assert caller_group != called_group

    checks_job = publish["jobs"]["checks"]
    assert checks_job.get("needs") == "release-ref"
    assert checks_job.get("uses") == "./.github/workflows/ci.yml"
    assert "concurrency" not in checks_job

    publish_job = publish["jobs"]["publish"]
    assert publish_job.get("needs") == "checks"
    assert publish_job.get("permissions") == {
        "contents": "read",
        "packages": "write",
    }
    assert publish_job.get("concurrency") == {
        "group": "publish-ghcr",
        "cancel-in-progress": False,
        "queue": "max",
    }


def test_publish_job_determines_latest_release_after_lock_with_full_tag_history():
    publish = _load_workflow(PUBLISH_WORKFLOW_PATH)
    steps = publish["jobs"]["publish"]["steps"]

    step_indices = {
        step.get("id") or step.get("name"): idx
        for idx, step in enumerate(steps)
    }

    checkout_idx = step_indices["Check out source"]
    release_idx = step_indices["release"]
    web_meta_idx = step_indices["web-metadata"]
    engine_meta_idx = step_indices["engine-metadata"]
    push_web_idx = step_indices["web-build"]
    push_engine_idx = step_indices["engine-build"]
    promote_idx = step_indices["promote-tags"]

    assert steps[push_web_idx]["name"] == "Publish Bookward image"
    assert steps[push_engine_idx]["name"] == "Publish engine image"
    assert (
        checkout_idx
        < release_idx
        < web_meta_idx
        < push_web_idx
        < push_engine_idx
        < promote_idx
    )
    assert release_idx < engine_meta_idx < push_engine_idx < promote_idx

    for build_idx in (push_web_idx, push_engine_idx):
        build_with = steps[build_idx]["with"]
        assert "tags" not in build_with
        assert "push" not in build_with
        assert build_with["sbom"] is True
        assert "push-by-digest=true" in build_with["outputs"]
        assert "name-canonical=true" in build_with["outputs"]

    checkout_step = steps[checkout_idx]
    assert checkout_step.get("with", {}).get("fetch-depth") == 0

    for meta_idx in (web_meta_idx, engine_meta_idx):
        tags_cfg = steps[meta_idx]["with"]["tags"]
        assert "steps.release.outputs.latest == 'true'" in tags_cfg


@pytest.mark.parametrize(
    ("existing_tags", "candidate_tag", "expected_latest"),
    [
        (["v1.0.0"], "v1.0.0", "true"),
        (["v1.0.0", "v1.2.0", "v1.10.0"], "v1.10.0", "true"),
        (["v1.0.0", "v1.2.0", "v1.10.0"], "v1.2.0", "false"),
        (["v1.0.0", "v1.0.1", "v1.0.2"], "v1.0.0", "false"),
        (["v1.2.0", "v2.0.0-rc.1", "latest"], "v1.2.0", "true"),
    ],
)
def test_determine_latest_release_script_evaluates_highest_semver_tag(
    tmp_path: Path,
    existing_tags: list[str],
    candidate_tag: str,
    expected_latest: str,
):
    publish = _load_workflow(PUBLISH_WORKFLOW_PATH)
    release_script = _release_step(publish)["run"]

    repo_dir = tmp_path / "repo"
    _init_git_repo(repo_dir, existing_tags)

    outputs = _run_determine_latest_release_outputs(
        repo_dir,
        release_script,
        candidate_tag,
        owner="Bookward-Fork",
    )
    assert outputs["owner"] == "bookward-fork"
    assert outputs["latest"] == expected_latest


def test_serialized_publish_orders_always_leave_latest_on_highest_release(tmp_path: Path):
    publish = _load_workflow(PUBLISH_WORKFLOW_PATH)
    assert publish["jobs"]["publish"]["concurrency"] == {
        "group": "publish-ghcr",
        "cancel-in-progress": False,
        "queue": "max",
    }
    release_script = _release_step(publish)["run"]
    tags = ("v1.0.0", "v1.0.1", "v1.0.2")

    # Rapid multi-tag push: all three tags exist in git before jobs.publish runs
    # one at a time in any completion order of CI checks.
    all_tags_repo = tmp_path / "all_tags"
    _init_git_repo(all_tags_repo, tags)
    for order in permutations(tags):
        published_versions: list[str] = []
        ghcr_latest: str | None = None
        for tag in order:
            is_latest = _run_determine_latest_release(all_tags_repo, release_script, tag)
            published_versions.append(tag)
            if is_latest == "true":
                ghcr_latest = tag
        assert published_versions == list(order)
        assert ghcr_latest == "v1.0.2"

    # Sequential tag creation + out-of-order backfill: v1.0.0 publishes first,
    # v1.0.2 is tagged and publishes second, then v1.0.1 is backfilled afterward.
    backfill_repo = tmp_path / "backfill"
    _init_git_repo(backfill_repo)
    ghcr_latest = None
    for tag in ("v1.0.0", "v1.0.2", "v1.0.1"):
        _add_git_tag(backfill_repo, tag)
        if _run_determine_latest_release(backfill_repo, release_script, tag) == "true":
            ghcr_latest = tag
    assert ghcr_latest == "v1.0.2"
