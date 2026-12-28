from collections.abc import Iterable
import copy
import importlib.metadata
from itertools import permutations
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tomllib
from urllib.parse import unquote, urlparse

from packaging.markers import InvalidMarker, Marker
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import Tag, compatible_tags, cpython_tags
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version
import pytest
import yaml


REPO_ROOT = Path(__file__).resolve().parents[2]
GITIGNORE_PATH = REPO_ROOT / ".gitignore"
CI_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "ci.yml"
CODEQL_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "codeql.yml"
DEPENDENCY_REVIEW_WORKFLOW_PATH = (
    REPO_ROOT / ".github" / "workflows" / "dependency-review.yml"
)
PUBLISH_WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "publish.yml"
ENGINE_DOCKERFILE_PATH = REPO_ROOT / "engine" / "Dockerfile"
DEPENDABOT_CONFIG_PATH = REPO_ROOT / ".github" / "dependabot.yml"
ENGINE_PYPROJECT_PATH = REPO_ROOT / "engine" / "pyproject.toml"
ENGINE_UV_LOCK_PATH = REPO_ROOT / "engine" / "uv.lock"
REFLOW_AUDIT_PYPROJECT_PATH = REPO_ROOT / "scripts" / "reflow-audit" / "pyproject.toml"
REFLOW_AUDIT_UV_LOCK_PATH = REPO_ROOT / "scripts" / "reflow-audit" / "uv.lock"

PINNED_EXTERNAL_ACTION_RE = re.compile(
    r"^[a-z0-9-]+/[a-z0-9._-]+(?:/[a-z0-9._-]+)*@[0-9a-f]{40}$"
)
GHA_EXPRESSION_RE = re.compile(r"\$\{\{[\s\S]*?\}\}")
MAX_JOB_TIMEOUT_MINUTES = 60
CI_EXPECTED_PERMISSIONS = {"contents": "read"}
CI_REQUIRED_JOBS = ("web", "engine", "smoke", "containers")
CODEQL_EXPECTED_PERMISSIONS = {"contents": "read", "security-events": "write"}
CODEQL_REQUIRED_JOBS = ("analyze",)
DEPENDENCY_REVIEW_EXPECTED_PERMISSIONS = {"contents": "read"}
DEPENDENCY_REVIEW_REQUIRED_JOBS = ("dependency-review",)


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


EXPECTED_SEMVER_UPDATE_TYPES = (
    "version-update:semver-major",
    "version-update:semver-minor",
    "version-update:semver-patch",
)


def _has_docker_registry_prefix(reference: str) -> bool:
    if "/" not in reference:
        return False
    first_segment = reference.split("/", 1)[0]
    return "." in first_segment or ":" in first_segment or first_segment == "localhost"


def _validate_docker_dependabot_config(dependabot: dict) -> list[str]:
    errors: list[str] = []

    docker_updates = [
        entry
        for entry in dependabot.get("updates", [])
        if isinstance(entry, dict) and entry.get("package-ecosystem") == "docker"
    ]
    if len(docker_updates) != 1:
        return [f"Expected exactly one docker Dependabot rule, found {len(docker_updates)}"]

    docker_entry = docker_updates[0]
    if docker_entry.get("directories") != ["/", "/engine"]:
        errors.append(
            "docker.directories must be ['/', '/engine'], "
            f"got {docker_entry.get('directories')!r}"
        )
    schedule = docker_entry.get("schedule")
    if not isinstance(schedule, dict) or schedule.get("interval") != "weekly":
        errors.append(
            f"docker.schedule.interval must be 'weekly', got {schedule!r}"
        )

    groups = docker_entry.get("groups")
    if not isinstance(groups, dict) or "containers" not in groups:
        errors.append("docker.groups must define 'containers'")
    else:
        for group_name, group_cfg in groups.items():
            if not isinstance(group_cfg, dict):
                errors.append(f"docker.groups.{group_name} must be a mapping")
                continue
            for field in ("patterns", "exclude-patterns"):
                values = group_cfg.get(field, [])
                if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                    errors.append(f"docker.groups.{group_name}.{field} must be a list of strings")
                    continue
                for val in values:
                    if _has_docker_registry_prefix(val):
                        errors.append(
                            f"docker.groups.{group_name}.{field} entry {val!r} must omit "
                            "registry host prefixes such as 'ghcr.io/'"
                        )

        containers_group = groups.get("containers")
        if isinstance(containers_group, dict):
            if containers_group.get("patterns") != ["*"]:
                errors.append(
                    "docker.groups.containers.patterns must be ['*'], "
                    f"got {containers_group.get('patterns')!r}"
                )
            if containers_group.get("exclude-patterns") != ["astral-sh/uv"]:
                errors.append(
                    "docker.groups.containers.exclude-patterns must be ['astral-sh/uv'], "
                    f"got {containers_group.get('exclude-patterns')!r}"
                )

    ignore_entries = docker_entry.get("ignore")
    if not isinstance(ignore_entries, list):
        errors.append("docker.ignore must be a list")
        return errors

    ignore_by_dep: dict[str, dict] = {}
    for idx, item in enumerate(ignore_entries):
        if not isinstance(item, dict):
            errors.append(f"docker.ignore[{idx}] must be a mapping")
            continue
        allowed_keys = {"dependency-name", "versions", "update-types"}
        unknown_keys = sorted(set(item) - allowed_keys)
        if unknown_keys:
            errors.append(f"docker.ignore[{idx}] contains unsupported keys: {unknown_keys}")
        dep_name = item.get("dependency-name")
        if not isinstance(dep_name, str) or not dep_name.strip():
            errors.append(f"docker.ignore[{idx}].dependency-name must be a non-empty string")
            continue
        if _has_docker_registry_prefix(dep_name):
            errors.append(
                f"docker.ignore dependency-name {dep_name!r} must omit "
                "registry host prefixes such as 'ghcr.io/'"
            )
        if dep_name in ignore_by_dep:
            errors.append(f"Duplicate docker.ignore entry for {dep_name!r}")
            continue
        ignore_by_dep[dep_name] = item

    for runtime_image, expected_versions in (
        ("node", [">=25.0.0"]),
        ("python", [">=3.13.0"]),
    ):
        rule = ignore_by_dep.get(runtime_image)
        if rule is None:
            errors.append(f"docker.ignore missing {runtime_image!r} major-version bound")
            continue
        if rule.get("versions") != expected_versions:
            errors.append(
                f"docker.ignore[{runtime_image!r}].versions must be {expected_versions!r}, "
                f"got {rule.get('versions')!r}"
            )
        if "update-types" in rule:
            errors.append(
                f"docker.ignore[{runtime_image!r}] must not ignore update-types so minor/patch/digest updates proceed"
            )

    uv_rule = ignore_by_dep.get("astral-sh/uv")
    if uv_rule is None:
        errors.append("docker.ignore missing 'astral-sh/uv' semver update-types rule")
    else:
        if "versions" in uv_rule:
            errors.append(
                "docker.ignore['astral-sh/uv'] must use update-types instead of versions so same-version digest rebuilds still proceed"
            )
        raw_update_types = uv_rule.get("update-types")
        if not isinstance(raw_update_types, list) or not all(
            isinstance(t, str) for t in raw_update_types
        ):
            errors.append("docker.ignore['astral-sh/uv'].update-types must be a list of strings")
        else:
            if len(raw_update_types) != len(set(raw_update_types)):
                errors.append("docker.ignore['astral-sh/uv'].update-types must not contain duplicates")
            if set(raw_update_types) != set(EXPECTED_SEMVER_UPDATE_TYPES):
                errors.append(
                    "docker.ignore['astral-sh/uv'].update-types must ignore "
                    f"{list(EXPECTED_SEMVER_UPDATE_TYPES)!r}, got {raw_update_types!r}"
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


def _trigger_defines_pull_request_target(triggers: object) -> bool:
    if isinstance(triggers, str):
        return triggers == "pull_request_target"
    if isinstance(triggers, list):
        return "pull_request_target" in triggers
    if isinstance(triggers, dict):
        return "pull_request_target" in triggers
    return False


def _validate_workflow_security_policy(
    workflow: dict,
    *,
    workflow_name: str,
    expected_permissions: dict[str, str],
    required_jobs: tuple[str, ...],
) -> list[str]:
    errors: list[str] = []
    if not isinstance(workflow, dict):
        return [f"{workflow_name} workflow must parse to a mapping"]

    trigger_configs = [
        value for key, value in workflow.items() if key == "on" or key is True
    ]
    if not trigger_configs:
        errors.append(f"{workflow_name} must define workflow triggers")
    else:
        for triggers in trigger_configs:
            if not isinstance(triggers, (str, list, dict)):
                errors.append(
                    f"{workflow_name} triggers must be a string, list, or mapping"
                )
                continue
            if _trigger_defines_pull_request_target(triggers):
                errors.append(
                    f"{workflow_name} must not use pull_request_target trigger"
                )

    root_permissions = workflow.get("permissions")
    if (
        not isinstance(root_permissions, dict)
        or root_permissions != expected_permissions
    ):
        errors.append(
            f"{workflow_name} root permissions must be {expected_permissions!r}, "
            f"got {root_permissions!r}"
        )

    jobs = workflow.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        errors.append(f"{workflow_name} must define a non-empty jobs mapping")
        return errors

    for required_job in required_jobs:
        if required_job not in jobs:
            errors.append(f"{workflow_name} must define job {required_job!r}")

    for job_id, job in jobs.items():
        if not isinstance(job, dict):
            errors.append(f"{workflow_name} jobs.{job_id} must be a mapping")
            continue

        effective_permissions = job.get("permissions", root_permissions)
        if (
            not isinstance(effective_permissions, dict)
            or effective_permissions != expected_permissions
        ):
            errors.append(
                f"{workflow_name} jobs.{job_id} effective permissions must be "
                f"{expected_permissions!r}, got {effective_permissions!r}"
            )

        timeout_minutes = job.get("timeout-minutes")
        if (
            isinstance(timeout_minutes, bool)
            or not isinstance(timeout_minutes, int)
            or not (1 <= timeout_minutes <= MAX_JOB_TIMEOUT_MINUTES)
        ):
            errors.append(
                f"{workflow_name} jobs.{job_id} timeout-minutes must be an integer "
                f"from 1 to {MAX_JOB_TIMEOUT_MINUTES}, got {timeout_minutes!r}"
            )

        if "uses" in job:
            errors.append(
                f"{workflow_name} jobs.{job_id} must run steps directly rather than calling a reusable workflow"
            )

        steps = job.get("steps")
        if not isinstance(steps, list) or not steps:
            errors.append(f"{workflow_name} jobs.{job_id} must define a non-empty steps list")
            continue

        for idx, step in enumerate(steps):
            if not isinstance(step, dict):
                errors.append(
                    f"{workflow_name} jobs.{job_id} step #{idx + 1} must be a mapping"
                )
                continue

            step_label = str(step.get("id") or step.get("name") or f"#{idx + 1}")
            if "uses" in step:
                uses = step.get("uses")
                if not isinstance(uses, str) or not uses.strip():
                    errors.append(
                        f"{workflow_name} jobs.{job_id} step {step_label!r} uses must be a non-empty string"
                    )
                elif not uses.startswith("./") and (
                    PINNED_EXTERNAL_ACTION_RE.fullmatch(uses) is None
                ):
                    errors.append(
                        f"{workflow_name} jobs.{job_id} step {step_label!r} external action "
                        f"{uses!r} must be pinned to a 40-char commit SHA"
                    )

            if "run" in step:
                run_script = step.get("run")
                if not isinstance(run_script, str) or not run_script.strip():
                    errors.append(
                        f"{workflow_name} jobs.{job_id} step {step_label!r} run must be a non-empty string"
                    )
                elif GHA_EXPRESSION_RE.search(run_script) is not None:
                    errors.append(
                        f"{workflow_name} jobs.{job_id} step {step_label!r} run script "
                        "must not interpolate ${{ ... }} expressions"
                    )

    return errors


def _validate_ci_workflow_policy(ci: dict) -> list[str]:
    return _validate_workflow_security_policy(
        ci,
        workflow_name="ci.yml",
        expected_permissions=CI_EXPECTED_PERMISSIONS,
        required_jobs=CI_REQUIRED_JOBS,
    )


def _validate_codeql_workflow_policy(codeql: dict) -> list[str]:
    return _validate_workflow_security_policy(
        codeql,
        workflow_name="codeql.yml",
        expected_permissions=CODEQL_EXPECTED_PERMISSIONS,
        required_jobs=CODEQL_REQUIRED_JOBS,
    )


def _validate_dependency_review_workflow_policy(
    dependency_review: dict,
) -> list[str]:
    return _validate_workflow_security_policy(
        dependency_review,
        workflow_name="dependency-review.yml",
        expected_permissions=DEPENDENCY_REVIEW_EXPECTED_PERMISSIONS,
        required_jobs=DEPENDENCY_REVIEW_REQUIRED_JOBS,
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


def test_ci_workflow_isolates_event_loop_offload_timing_tests_from_xdist():
    ci = _load_workflow(CI_WORKFLOW_PATH)
    engine_steps = ci["jobs"]["engine"]["steps"]
    engine_test_steps = [
        step for step in engine_steps if step.get("name") == "Engine tests"
    ]
    assert len(engine_test_steps) == 1

    run_script = engine_test_steps[0].get("run", "")
    assert isinstance(run_script, str)

    match = re.search(r"timing_tests=\(\s*(.*?)\s*\)", run_script, re.DOTALL)
    assert match is not None, "Engine tests step must define timing_tests array"

    timing_tests = shlex.split(match.group(1), comments=True)
    assert len(timing_tests) == len(set(timing_tests)), (
        f"Duplicate entries in timing_tests: {timing_tests}"
    )

    expected_timing_tests = {
        "engine/tests/test_source_parse_worker_offload.py",
        "engine/tests/test_quality_worker_offload.py",
        "engine/tests/test_scoring_worker_offload.py",
        "engine/tests/test_association_offload.py",
    }
    assert expected_timing_tests.issubset(timing_tests), (
        f"Missing offload timing tests in ci.yml: "
        f"{sorted(expected_timing_tests - set(timing_tests))}"
    )

    for timing_test in timing_tests:
        assert not Path(timing_test).is_absolute(), timing_test
        assert timing_test.startswith("engine/tests/"), timing_test
        assert (REPO_ROOT / timing_test).is_file(), (
            f"timing_tests entry does not exist: {timing_test}"
        )

    serial_cmd = 'uv run --project engine pytest -q "${timing_tests[@]}"'
    ignore_loop = 'for timing_test in "${timing_tests[@]}"; do'
    ignore_append = 'ignore_args+=(--ignore="$timing_test")'
    xdist_cmd = (
        'uv run --project engine pytest -q -n auto --dist worksteal '
        'engine/tests "${ignore_args[@]}"'
    )

    assert serial_cmd in run_script
    assert ignore_loop in run_script
    assert ignore_append in run_script
    assert xdist_cmd in run_script
    assert run_script.index(serial_cmd) < run_script.index(xdist_cmd)
    assert run_script.index(ignore_loop) < run_script.index(ignore_append)
    assert run_script.index(ignore_append) < run_script.index(xdist_cmd)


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
    checkout_steps = [
        step
        for step in steps
        if isinstance(step.get("uses"), str)
        and re.fullmatch(r"actions/checkout@[0-9a-f]{40}", step["uses"])
    ]
    assert len(checkout_steps) == 1

    init_steps = [
        step
        for step in steps
        if isinstance(step.get("uses"), str)
        and re.fullmatch(r"github/codeql-action/init@[0-9a-f]{40}", step["uses"])
    ]
    assert len(init_steps) == 1
    assert init_steps[0].get("with") == {
        "languages": "${{ matrix.language }}",
        "queries": "security-extended",
    }

    analyze_steps = [
        step
        for step in steps
        if isinstance(step.get("uses"), str)
        and re.fullmatch(r"github/codeql-action/analyze@[0-9a-f]{40}", step["uses"])
    ]
    assert len(analyze_steps) == 1
    assert analyze_steps[0].get("with") == {
        "category": "/language:${{ matrix.language }}",
    }
    assert steps == [checkout_steps[0], init_steps[0], analyze_steps[0]]


def _rotate_action_shas(workflow_text: str) -> str:
    return re.sub(
        r"@([0-9a-f]{40})",
        lambda match: "@" + "".join("b" if ch == "a" else "a" for ch in match.group(1)),
        workflow_text,
    )


def test_ci_and_codeql_workflows_enforce_security_policy_and_allow_dependabot_sha_rotations():
    ci_raw = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    codeql_raw = CODEQL_WORKFLOW_PATH.read_text(encoding="utf-8")
    dependency_review_raw = DEPENDENCY_REVIEW_WORKFLOW_PATH.read_text(encoding="utf-8")
    ci = _load_workflow(CI_WORKFLOW_PATH)
    codeql = _load_workflow(CODEQL_WORKFLOW_PATH)
    dependency_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)

    assert _validate_ci_workflow_policy(ci) == []
    assert _validate_codeql_workflow_policy(codeql) == []
    assert _validate_dependency_review_workflow_policy(dependency_review) == []

    # Verify Docker Go templates in ci.yml containers job remain intact and allowed.
    containers_runs = "\n".join(
        step.get("run", "") for step in ci["jobs"]["containers"]["steps"]
    )
    assert "{{if .State.Health}}" in containers_runs
    assert "{{.State.Running}}" in containers_runs

    # Weekly Dependabot github-actions updates rotate 40-char lowercase hex SHAs.
    rotated_ci_raw = _rotate_action_shas(ci_raw)
    rotated_codeql_raw = _rotate_action_shas(codeql_raw)
    rotated_dependency_review_raw = _rotate_action_shas(dependency_review_raw)
    assert rotated_ci_raw != ci_raw
    assert rotated_codeql_raw != codeql_raw
    assert rotated_dependency_review_raw != dependency_review_raw
    assert _validate_ci_workflow_policy(yaml.safe_load(rotated_ci_raw)) == []
    assert _validate_codeql_workflow_policy(yaml.safe_load(rotated_codeql_raw)) == []
    assert (
        _validate_dependency_review_workflow_policy(
            yaml.safe_load(rotated_dependency_review_raw)
        )
        == []
    )

    # Local ./ actions and boundary timeout-minutes (1 and 60) with matching explicit
    # job-level permissions are accepted.
    local_action_ci = copy.deepcopy(ci)
    local_action_ci["jobs"]["web"]["timeout-minutes"] = 1
    local_action_ci["jobs"]["containers"]["timeout-minutes"] = 60
    local_action_ci["jobs"]["web"]["permissions"] = {"contents": "read"}
    local_action_ci["jobs"]["web"]["steps"].append(
        {"name": "Local helper", "uses": "./.github/actions/local-helper"}
    )
    assert _validate_ci_workflow_policy(local_action_ci) == []

    explicit_perm_codeql = copy.deepcopy(codeql)
    explicit_perm_codeql["jobs"]["analyze"]["permissions"] = {
        "contents": "read",
        "security-events": "write",
    }
    assert _validate_codeql_workflow_policy(explicit_perm_codeql) == []

    local_action_dep_review = copy.deepcopy(dependency_review)
    local_action_dep_review["jobs"]["dependency-review"]["timeout-minutes"] = 60
    local_action_dep_review["jobs"]["dependency-review"]["permissions"] = {
        "contents": "read"
    }
    local_action_dep_review["jobs"]["dependency-review"]["steps"].append(
        {"name": "Local helper", "uses": "./.github/actions/local-helper"}
    )
    assert _validate_dependency_review_workflow_policy(local_action_dep_review) == []


@pytest.mark.parametrize(
    "bad_uses",
    [
        "actions/checkout@v7",
        "actions/upload-artifact@v7.0.2",
        "github/codeql-action/init@v4.39.5",
        "github/codeql-action/analyze@main",
        f"actions/checkout@{'a' * 39}",
        f"actions/checkout@{'a' * 41}",
        f"actions/checkout@{'A' * 40}",
        f"github/codeql-action/init@{'g' * 40}",
        "docker://alpine:3.20",
    ],
)
def test_ci_and_codeql_policy_rejects_mutable_tags_and_invalid_action_shas(
    bad_uses: str,
):
    ci = _load_workflow(CI_WORKFLOW_PATH)
    ci["jobs"]["web"]["steps"][0]["uses"] = bad_uses
    ci_errors = _validate_ci_workflow_policy(ci)
    assert any("must be pinned to a 40-char commit SHA" in err for err in ci_errors)

    codeql = _load_workflow(CODEQL_WORKFLOW_PATH)
    codeql["jobs"]["analyze"]["steps"][1]["uses"] = bad_uses
    codeql_errors = _validate_codeql_workflow_policy(codeql)
    assert any("must be pinned to a 40-char commit SHA" in err for err in codeql_errors)

    dep_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)
    dep_review["jobs"]["dependency-review"]["steps"][0]["uses"] = bad_uses
    dep_review_errors = _validate_dependency_review_workflow_policy(dep_review)
    assert any(
        "must be pinned to a 40-char commit SHA" in err for err in dep_review_errors
    )

    extra_job_dep_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)
    extra_job_dep_review["jobs"]["extra"] = {
        "runs-on": "ubuntu-latest",
        "timeout-minutes": 5,
        "steps": [{"name": "Unpinned extra step", "uses": bad_uses}],
    }
    extra_job_errors = _validate_dependency_review_workflow_policy(extra_job_dep_review)
    assert any(
        "dependency-review.yml jobs.extra" in err
        and "must be pinned to a 40-char commit SHA" in err
        for err in extra_job_errors
    )


def test_ci_and_codeql_policy_rejects_altered_permissions_and_privileged_triggers():
    base_ci = _load_workflow(CI_WORKFLOW_PATH)
    base_codeql = _load_workflow(CODEQL_WORKFLOW_PATH)
    base_dep_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)

    # CI root and job permissions mutations.
    for bad_ci_perms in (
        None,
        "write-all",
        "read-all",
        {},
        {"contents": "write"},
        {"contents": "read", "packages": "write"},
    ):
        mutated_root = copy.deepcopy(base_ci)
        if bad_ci_perms is None:
            mutated_root.pop("permissions", None)
        else:
            mutated_root["permissions"] = copy.deepcopy(bad_ci_perms)
        root_errors = _validate_ci_workflow_policy(mutated_root)
        assert any("ci.yml root permissions" in err for err in root_errors)
        assert any("effective permissions" in err for err in root_errors)

        for job_id in CI_REQUIRED_JOBS:
            mutated_job = copy.deepcopy(base_ci)
            mutated_job["jobs"][job_id]["permissions"] = copy.deepcopy(bad_ci_perms)
            job_errors = _validate_ci_workflow_policy(mutated_job)
            assert any(
                f"ci.yml jobs.{job_id} effective permissions" in err
                for err in job_errors
            )

        mutated_dep_root = copy.deepcopy(base_dep_review)
        if bad_ci_perms is None:
            mutated_dep_root.pop("permissions", None)
        else:
            mutated_dep_root["permissions"] = copy.deepcopy(bad_ci_perms)
        dep_root_errors = _validate_dependency_review_workflow_policy(mutated_dep_root)
        assert any(
            "dependency-review.yml root permissions" in err for err in dep_root_errors
        )
        assert any(
            "dependency-review.yml jobs.dependency-review effective permissions" in err
            for err in dep_root_errors
        )

        mutated_dep_job = copy.deepcopy(base_dep_review)
        mutated_dep_job["jobs"]["dependency-review"]["permissions"] = copy.deepcopy(
            bad_ci_perms
        )
        dep_job_errors = _validate_dependency_review_workflow_policy(mutated_dep_job)
        assert any(
            "dependency-review.yml jobs.dependency-review effective permissions" in err
            for err in dep_job_errors
        )

    missing_ci_job = copy.deepcopy(base_ci)
    missing_ci_job["jobs"].pop("smoke", None)
    assert "ci.yml must define job 'smoke'" in _validate_ci_workflow_policy(
        missing_ci_job
    )

    missing_codeql_job = copy.deepcopy(base_codeql)
    missing_codeql_job["jobs"].pop("analyze", None)
    assert [
        "codeql.yml must define a non-empty jobs mapping"
    ] == _validate_codeql_workflow_policy(missing_codeql_job)

    missing_dep_review_job = copy.deepcopy(base_dep_review)
    missing_dep_review_job["jobs"].pop("dependency-review", None)
    assert [
        "dependency-review.yml must define a non-empty jobs mapping"
    ] == _validate_dependency_review_workflow_policy(missing_dep_review_job)

    extra_job_escalated = copy.deepcopy(base_dep_review)
    extra_job_escalated["jobs"]["extra"] = {
        "runs-on": "ubuntu-latest",
        "timeout-minutes": 5,
        "permissions": {"contents": "write"},
        "steps": [{"name": "Safe step", "run": "echo ok"}],
    }
    assert any(
        "dependency-review.yml jobs.extra effective permissions" in err
        for err in _validate_dependency_review_workflow_policy(extra_job_escalated)
    )

    reusable_job_dep_review = copy.deepcopy(base_dep_review)
    reusable_job_dep_review["jobs"]["extra"] = {
        "uses": "org/repo/.github/workflows/reusable.yml@main",
        "timeout-minutes": 5,
        "steps": [{"name": "Placeholder", "run": "echo ok"}],
    }
    assert any(
        "dependency-review.yml jobs.extra must run steps directly rather than calling a reusable workflow"
        in err
        for err in _validate_dependency_review_workflow_policy(reusable_job_dep_review)
    )

    # CodeQL root and analyze job permissions mutations.
    for bad_codeql_perms in (
        None,
        "write-all",
        {"contents": "read"},
        {"contents": "write", "security-events": "write"},
        {"contents": "read", "security-events": "read"},
        {"contents": "read", "security-events": "write", "packages": "write"},
    ):
        mutated_root = copy.deepcopy(base_codeql)
        if bad_codeql_perms is None:
            mutated_root.pop("permissions", None)
        else:
            mutated_root["permissions"] = copy.deepcopy(bad_codeql_perms)
        root_errors = _validate_codeql_workflow_policy(mutated_root)
        assert any("codeql.yml root permissions" in err for err in root_errors)
        assert any(
            "codeql.yml jobs.analyze effective permissions" in err
            for err in root_errors
        )

        mutated_job = copy.deepcopy(base_codeql)
        mutated_job["jobs"]["analyze"]["permissions"] = copy.deepcopy(bad_codeql_perms)
        job_errors = _validate_codeql_workflow_policy(mutated_job)
        assert any(
            "codeql.yml jobs.analyze effective permissions" in err
            for err in job_errors
        )

    # Reject pull_request_target under both yaml.safe_load True key and quoted "on" key.
    prt_true_ci = copy.deepcopy(base_ci)
    prt_true_ci[True]["pull_request_target"] = None
    assert (
        "ci.yml must not use pull_request_target trigger"
        in _validate_ci_workflow_policy(prt_true_ci)
    )

    prt_str_ci = copy.deepcopy(base_ci)
    prt_str_ci.pop(True, None)
    prt_str_ci["on"] = ["push", "pull_request_target"]
    assert (
        "ci.yml must not use pull_request_target trigger"
        in _validate_ci_workflow_policy(prt_str_ci)
    )

    prt_scalar_codeql = copy.deepcopy(base_codeql)
    prt_scalar_codeql.pop(True, None)
    prt_scalar_codeql["on"] = "pull_request_target"
    assert (
        "codeql.yml must not use pull_request_target trigger"
        in _validate_codeql_workflow_policy(prt_scalar_codeql)
    )

    prt_dep_review = copy.deepcopy(base_dep_review)
    prt_dep_review[True]["pull_request_target"] = None
    assert (
        "dependency-review.yml must not use pull_request_target trigger"
        in _validate_dependency_review_workflow_policy(prt_dep_review)
    )


@pytest.mark.parametrize(
    "bad_timeout",
    [
        None,
        True,
        False,
        0,
        -5,
        61,
        360,
        "15",
        15.5,
    ],
)
def test_ci_and_codeql_policy_rejects_missing_boolean_and_unbounded_timeouts(
    bad_timeout: object,
):
    ci = _load_workflow(CI_WORKFLOW_PATH)
    if bad_timeout is None:
        ci["jobs"]["smoke"].pop("timeout-minutes", None)
    else:
        ci["jobs"]["smoke"]["timeout-minutes"] = bad_timeout
    ci_errors = _validate_ci_workflow_policy(ci)
    assert any(
        "ci.yml jobs.smoke timeout-minutes must be an integer from 1 to 60" in err
        for err in ci_errors
    )

    codeql = _load_workflow(CODEQL_WORKFLOW_PATH)
    if bad_timeout is None:
        codeql["jobs"]["analyze"].pop("timeout-minutes", None)
    else:
        codeql["jobs"]["analyze"]["timeout-minutes"] = bad_timeout
    codeql_errors = _validate_codeql_workflow_policy(codeql)
    assert any(
        "codeql.yml jobs.analyze timeout-minutes must be an integer from 1 to 60" in err
        for err in codeql_errors
    )

    dep_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)
    if bad_timeout is None:
        dep_review["jobs"]["dependency-review"].pop("timeout-minutes", None)
    else:
        dep_review["jobs"]["dependency-review"]["timeout-minutes"] = bad_timeout
    dep_review_errors = _validate_dependency_review_workflow_policy(dep_review)
    assert any(
        "dependency-review.yml jobs.dependency-review timeout-minutes must be an integer from 1 to 60"
        in err
        for err in dep_review_errors
    )

    extra_job_dep_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)
    extra_job: dict[str, object] = {
        "runs-on": "ubuntu-latest",
        "steps": [{"name": "Safe step", "run": "echo ok"}],
    }
    if bad_timeout is not None:
        extra_job["timeout-minutes"] = bad_timeout
    extra_job_dep_review["jobs"]["extra"] = extra_job
    extra_errors = _validate_dependency_review_workflow_policy(extra_job_dep_review)
    assert any(
        "dependency-review.yml jobs.extra timeout-minutes must be an integer from 1 to 60"
        in err
        for err in extra_errors
    )


@pytest.mark.parametrize(
    "injected_script",
    [
        'echo "${{ github.event.pull_request.title }}"',
        "printf '%s\\n' '${{\n  github.head_ref\n}}'",
    ],
)
def test_ci_and_codeql_policy_rejects_gha_expressions_in_run_scripts(
    injected_script: str,
):
    ci = _load_workflow(CI_WORKFLOW_PATH)
    ci["jobs"]["engine"]["steps"].append(
        {"name": "Unsafe script", "run": injected_script}
    )
    ci_errors = _validate_ci_workflow_policy(ci)
    assert any(
        "must not interpolate ${{ ... }} expressions" in err for err in ci_errors
    )

    codeql = _load_workflow(CODEQL_WORKFLOW_PATH)
    codeql["jobs"]["analyze"]["steps"].append(
        {"name": "Unsafe script", "run": injected_script}
    )
    codeql_errors = _validate_codeql_workflow_policy(codeql)
    assert any(
        "must not interpolate ${{ ... }} expressions" in err for err in codeql_errors
    )

    dep_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)
    dep_review["jobs"]["dependency-review"]["steps"].append(
        {"name": "Unsafe script", "run": injected_script}
    )
    dep_review_errors = _validate_dependency_review_workflow_policy(dep_review)
    assert any(
        "must not interpolate ${{ ... }} expressions" in err
        for err in dep_review_errors
    )

    extra_job_dep_review = _load_workflow(DEPENDENCY_REVIEW_WORKFLOW_PATH)
    extra_job_dep_review["jobs"]["extra"] = {
        "runs-on": "ubuntu-latest",
        "timeout-minutes": 5,
        "steps": [{"name": "Unsafe extra script", "run": injected_script}],
    }
    extra_errors = _validate_dependency_review_workflow_policy(extra_job_dep_review)
    assert any(
        "dependency-review.yml jobs.extra" in err
        and "must not interpolate ${{ ... }} expressions" in err
        for err in extra_errors
    )


def _validate_uv_pin_parity(
    *,
    ci: dict,
    dockerfile_text: str,
    pyproject: dict,
) -> list[str]:
    errors: list[str] = []

    dockerfile_lines = [
        line.strip()
        for line in dockerfile_text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not dockerfile_lines:
        return ["engine/Dockerfile must not be empty"]

    export_from_match = re.fullmatch(
        r"FROM\s+(?:--platform=\$BUILDPLATFORM\s+)?ghcr\.io/astral-sh/uv:(\d+\.\d+\.\d+)-python3\.12-[^\s@]+@sha256:[0-9a-f]{64}\s+AS\s+export",
        dockerfile_lines[0],
    )
    if export_from_match is None:
        return [
            "Expected digest-pinned ghcr.io/astral-sh/uv export stage on line 1, "
            f"got: {dockerfile_lines[0]!r}"
        ]

    dockerfile_uv_version = export_from_match.group(1)
    pinned_version = Version(dockerfile_uv_version)

    required_version_raw = pyproject.get("tool", {}).get("uv", {}).get("required-version")
    if not isinstance(required_version_raw, str) or not required_version_raw.strip():
        errors.append("engine/pyproject.toml must define [tool.uv].required-version")
    else:
        expected_required = f"~={pinned_version.major}.{pinned_version.minor}.0"
        if required_version_raw != expected_required:
            errors.append(
                f"engine/pyproject.toml [tool.uv].required-version ({required_version_raw!r}) "
                f"must equal {expected_required!r}"
            )
        required_spec = SpecifierSet(required_version_raw)
        if pinned_version not in required_spec:
            errors.append(f"Pinned uv {pinned_version} not in {required_version_raw}")
        if Version(f"{pinned_version.major}.{pinned_version.minor}.0") not in required_spec:
            errors.append(f"Base minor uv not in {required_version_raw}")
        if Version(f"{pinned_version.major}.{pinned_version.minor + 1}.0") in required_spec:
            errors.append(f"Next minor uv unexpectedly allowed by {required_version_raw}")

    setup_uv_jobs: dict[str, list[dict]] = {}
    uv_cli_jobs: set[str] = set()
    for job_id, job in ci.get("jobs", {}).items():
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

    if set(setup_uv_jobs) != {"engine", "smoke"}:
        errors.append(f"Expected setup-uv in {{'engine', 'smoke'}}, got {sorted(setup_uv_jobs)}")
    if uv_cli_jobs != set(setup_uv_jobs):
        errors.append(
            f"uv CLI jobs ({sorted(uv_cli_jobs)}) != setup-uv jobs ({sorted(setup_uv_jobs)})"
        )

    checksum_values: set[str | None] = set()
    for job_id, steps in setup_uv_jobs.items():
        if len(steps) != 1:
            errors.append(f"jobs.{job_id} must define exactly one setup-uv step, got {len(steps)}")
            continue
        step = steps[0]
        if not re.fullmatch(r"astral-sh/setup-uv@[0-9a-f]{40}", str(step.get("uses", ""))):
            errors.append(
                f"jobs.{job_id} setup-uv action must be pinned to a full commit SHA: {step.get('uses')!r}"
            )

        step_with = step.get("with")
        if not isinstance(step_with, dict):
            errors.append(f"jobs.{job_id} setup-uv step missing 'with' inputs")
            continue
        if step_with.get("version") != dockerfile_uv_version:
            errors.append(
                f"jobs.{job_id} setup-uv version ({step_with.get('version')!r}) "
                f"!= engine/Dockerfile uv version ({dockerfile_uv_version!r})"
            )
        step_checksum = step_with.get("checksum")
        if step_checksum is not None and not (
            isinstance(step_checksum, str) and re.fullmatch(r"[0-9a-f]{64}", step_checksum)
        ):
            errors.append(
                f"jobs.{job_id} setup-uv checksum must be a 64-char hex SHA-256: {step_checksum!r}"
            )
        checksum_values.add(step_checksum)
        if step_with.get("working-directory") != "engine":
            errors.append(
                f"jobs.{job_id} setup-uv working-directory must be 'engine', got {step_with.get('working-directory')!r}"
            )
        if step_with.get("require-checksums") is not True:
            errors.append(f"jobs.{job_id} setup-uv require-checksums must be True")
        if step_with.get("enable-cache") is not True:
            errors.append(f"jobs.{job_id} setup-uv enable-cache must be True")
        if step_with.get("prune-cache") is not True:
            errors.append(f"jobs.{job_id} setup-uv prune-cache must be True")

        working_dir = REPO_ROOT / str(step_with.get("working-directory", ""))
        if not (working_dir / "pyproject.toml").is_file():
            errors.append(f"jobs.{job_id} setup-uv working-directory missing pyproject.toml")

        cache_glob = step_with.get("cache-dependency-glob")
        if cache_glob != "uv.lock":
            errors.append(
                f"jobs.{job_id} setup-uv cache-dependency-glob must be 'uv.lock', got {cache_glob!r}"
            )
        else:
            resolved_lockfiles = sorted(working_dir.glob(cache_glob))
            if resolved_lockfiles != [REPO_ROOT / "engine" / "uv.lock"]:
                errors.append(
                    f"jobs.{job_id} setup-uv cache-dependency-glob resolved {resolved_lockfiles!r}"
                )

    if len(checksum_values) != 1:
        errors.append(
            f"setup-uv checksum inputs drifted across jobs: {sorted(str(v) for v in checksum_values)}"
        )

    return errors


def test_ci_setup_uv_steps_match_dockerfile_pin_and_pyproject_bounds():
    ci = _load_workflow(CI_WORKFLOW_PATH)
    dockerfile_text = ENGINE_DOCKERFILE_PATH.read_text(encoding="utf-8")
    pyproject = tomllib.loads(ENGINE_PYPROJECT_PATH.read_text(encoding="utf-8"))

    assert (
        _validate_uv_pin_parity(
            ci=ci,
            dockerfile_text=dockerfile_text,
            pyproject=pyproject,
        )
        == []
    )


def test_ci_workflow_engine_compiles_all_python_trees_and_verifies_clis():
    ci = _load_workflow(CI_WORKFLOW_PATH)
    agents_md = (REPO_ROOT / "docs/agent-verification.md").read_text(encoding="utf-8")
    pyproject = tomllib.loads(ENGINE_PYPROJECT_PATH.read_text(encoding="utf-8"))

    # Keep playwright out of engine dependencies while compiling and importing root scripts/.
    declared_deps = [
        *pyproject["project"]["dependencies"],
        *(
            dep
            for group in pyproject["project"].get("optional-dependencies", {}).values()
            for dep in group
        ),
        *(
            dep
            for group in pyproject.get("dependency-groups", {}).values()
            for dep in group
            if isinstance(dep, str)
        ),
    ]
    assert all("playwright" not in dep.lower() for dep in declared_deps)

    steps_by_name = {
        step["name"]: step["run"]
        for step in ci["jobs"]["engine"]["steps"]
        if "name" in step and "run" in step
    }

    expected_targets = ("engine/afterword_engine", "engine/scripts", "engine/tests", "scripts")

    lint_cmd = steps_by_name["Python lint"].strip()
    assert lint_cmd == (
        "uv run --project engine ruff check --config engine/pyproject.toml "
        + " ".join(expected_targets)
    )
    assert lint_cmd in agents_md

    compile_cmd = steps_by_name["Python compilation"].strip()
    assert compile_cmd == (
        "uv run --project engine python -m compileall -q " + " ".join(expected_targets)
    )
    assert compile_cmd in agents_md

    mypy_step = next(
        (step for step in ci["jobs"]["engine"]["steps"] if step.get("name") == "Python type check"),
        None,
    )
    assert mypy_step is not None
    assert not mypy_step.get("continue-on-error", False)
    mypy_cmd = mypy_step["run"].strip()
    assert mypy_cmd == (
        "uv run --project engine mypy --config-file engine/pyproject.toml engine/afterword_engine"
    )
    assert mypy_cmd in agents_md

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
    assert "len(set(stems))" in scripts_cmd
    assert "ArgumentParser" in scripts_cmd
    assert "--help" in scripts_cmd
    assert "refresh_embedding_representation_private_aggregate.py" in scripts_cmd
    assert "community_smoke.py" in scripts_cmd
    assert "reflow_overlay_audit.py" in scripts_cmd
    assert '"playwright" not in sys.modules' in scripts_cmd
    assert scripts_cmd in agents_md
    assert 'name = "playwright"' not in ENGINE_UV_LOCK_PATH.read_text(encoding="utf-8").lower()

    # Execute the exact CI steps offline against the active interpreter.
    python_bin = shlex.quote(sys.executable)
    ruff_bin = shlex.quote(str(Path(sys.executable).with_name("ruff")))
    for step_name in (
        "Python lint",
        "Python compilation",
        "Verify auth_admin CLI",
        "Verify engine scripts",
    ):
        raw_script = steps_by_name[step_name]
        offline_script = raw_script.replace("uv run --project engine python", python_bin).replace(
            "uv run --project engine ruff", ruff_bin
        )
        subprocess.run(
            ["bash", "-euo", "pipefail", "-c", offline_script],
            cwd=REPO_ROOT,
            check=True,
        )


def test_ci_smoke_job_runs_locked_reflow_audit_and_matches_agents_and_dependabot():
    ci = _load_workflow(CI_WORKFLOW_PATH)
    agents_md = (REPO_ROOT / "docs/agent-verification.md").read_text(encoding="utf-8")
    dependabot = _load_workflow(DEPENDABOT_CONFIG_PATH)
    engine_pyproject = _load_toml(ENGINE_PYPROJECT_PATH)
    reflow_pyproject = _load_toml(REFLOW_AUDIT_PYPROJECT_PATH)
    reflow_uv_lock_text = REFLOW_AUDIT_UV_LOCK_PATH.read_text(encoding="utf-8")

    reflow_deps = reflow_pyproject["project"]["dependencies"]
    playwright_reqs = [
        Requirement(dep)
        for dep in reflow_deps
        if canonicalize_name(Requirement(dep).name) == "playwright"
    ]
    assert len(playwright_reqs) == 1
    assert any(spec.operator == "==" for spec in playwright_reqs[0].specifier)
    assert reflow_pyproject["tool"]["uv"]["package"] is False
    assert (
        reflow_pyproject["tool"]["uv"]["required-version"]
        == engine_pyproject["tool"]["uv"]["required-version"]
    )
    assert 'name = "playwright"' in reflow_uv_lock_text.lower()

    expected_cmd = (
        "uv run --project scripts/reflow-audit --locked python scripts/reflow_overlay_audit.py"
    )
    assert expected_cmd in agents_md

    smoke_steps = ci["jobs"]["smoke"]["steps"]
    community_idx = next(
        idx
        for idx, step in enumerate(smoke_steps)
        if "scripts/community_smoke.py" in step.get("run", "")
    )
    reflow_idx = next(
        idx
        for idx, step in enumerate(smoke_steps)
        if "scripts/reflow_overlay_audit.py" in step.get("run", "")
    )
    assert community_idx < reflow_idx

    reflow_step = smoke_steps[reflow_idx]
    reflow_run = reflow_step["run"]
    assert expected_cmd in reflow_run
    assert "--screenshots-dir" in reflow_run
    assert "playwright install" not in reflow_run.lower()
    assert reflow_step.get("env", {}).get("DBUS_SESSION_BUS_ADDRESS") == "/dev/null"
    assert reflow_step.get("env", {}).get("DBUS_SYSTEM_BUS_ADDRESS") == "/dev/null"

    reflow_step_id = reflow_step.get("id")
    assert isinstance(reflow_step_id, str) and reflow_step_id

    screenshots_match = re.search(r"--screenshots-dir\s+(\S+)", reflow_run)
    assert screenshots_match is not None
    screenshots_dir = screenshots_match.group(1)

    upload_steps = [
        step
        for step in smoke_steps[reflow_idx + 1 :]
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
        and step.get("with", {}).get("name") == "reflow-audit-screenshots"
    ]
    assert len(upload_steps) == 1
    upload_step = upload_steps[0]
    upload_if = str(upload_step.get("if", ""))
    assert "failure()" in upload_if
    assert f"steps.{reflow_step_id}.outcome == 'failure'" in upload_if
    assert upload_step["with"]["path"] == screenshots_dir
    retention_days = upload_step["with"].get("retention-days")
    assert isinstance(retention_days, int) and 1 <= retention_days <= 30

    reflow_dependabot = [
        entry
        for entry in dependabot.get("updates", [])
        if isinstance(entry, dict)
        and entry.get("package-ecosystem") == "uv"
        and entry.get("directory") == "/scripts/reflow-audit"
    ]
    assert len(reflow_dependabot) == 1
    assert reflow_dependabot[0].get("schedule") == {"interval": "weekly"}


def test_reflow_audit_launch_chromium_honors_chrome_bin_and_dbus_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    scripts_dir = str(REPO_ROOT / "scripts")
    if scripts_dir not in sys.path:
        monkeypatch.syspath_prepend(scripts_dir)

    import reflow_overlay_audit

    class FakePlaywrightError(Exception):
        pass

    calls: list[dict] = []

    class FakeChromium:
        def __init__(self, fail_default: bool = False) -> None:
            self.fail_default = fail_default

        def launch(self, **kwargs):
            calls.append(kwargs)
            if self.fail_default and "executable_path" not in kwargs:
                raise FakePlaywrightError("bundled browser missing")
            return {"launched": kwargs}

    class FakePlaywright:
        def __init__(self, fail_default: bool = False) -> None:
            self.chromium = FakeChromium(fail_default=fail_default)

    fake_chrome = tmp_path / "fake-chrome"
    fake_chrome.write_text("#!/bin/sh\n", encoding="utf-8")

    monkeypatch.setenv("CHROME_BIN", str(fake_chrome))
    result = reflow_overlay_audit._launch_chromium(FakePlaywright(), FakePlaywrightError)
    assert result["launched"]["executable_path"] == str(fake_chrome)
    assert result["launched"]["env"]["DBUS_SESSION_BUS_ADDRESS"] == "/dev/null"
    assert result["launched"]["env"]["DBUS_SYSTEM_BUS_ADDRESS"] == "/dev/null"
    assert len(calls) == 1

    monkeypatch.setenv("CHROME_BIN", str(tmp_path / "missing-chrome"))
    with pytest.raises(FileNotFoundError, match="CHROME_BIN"):
        reflow_overlay_audit._launch_chromium(FakePlaywright(), FakePlaywrightError)

    calls.clear()
    monkeypatch.delenv("CHROME_BIN", raising=False)
    monkeypatch.setattr(
        reflow_overlay_audit.shutil,
        "which",
        lambda name: "/usr/bin/google-chrome" if name == "google-chrome" else None,
    )
    fallback = reflow_overlay_audit._launch_chromium(
        FakePlaywright(fail_default=True), FakePlaywrightError
    )
    assert fallback["launched"]["executable_path"] == "/usr/bin/google-chrome"
    assert fallback["launched"]["env"]["DBUS_SESSION_BUS_ADDRESS"] == "/dev/null"
    assert fallback["launched"]["env"]["DBUS_SYSTEM_BUS_ADDRESS"] == "/dev/null"
    assert len(calls) == 2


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


def test_dependabot_isolates_uv_docker_updates_without_registry_prefix_and_preserves_parity_guardrails():
    dependabot = _load_workflow(DEPENDABOT_CONFIG_PATH)
    assert _validate_docker_dependabot_config(dependabot) == []

    actions_updates = [
        entry
        for entry in dependabot["updates"]
        if entry.get("package-ecosystem") == "github-actions" and entry.get("directory") == "/"
    ]
    assert len(actions_updates) == 1
    assert actions_updates[0].get("schedule") == {"interval": "weekly"}
    assert actions_updates[0].get("groups") == {"actions": {"patterns": ["*"]}}

    # Reject registry-prefixed patterns or ignore entries such as ghcr.io/astral-sh/uv.
    registry_prefixed = yaml.safe_load(DEPENDABOT_CONFIG_PATH.read_text(encoding="utf-8"))
    for entry in registry_prefixed["updates"]:
        if entry.get("package-ecosystem") == "docker":
            entry["groups"]["containers"]["exclude-patterns"] = ["ghcr.io/astral-sh/uv"]
            for ignore_item in entry["ignore"]:
                if ignore_item.get("dependency-name") == "astral-sh/uv":
                    ignore_item["dependency-name"] = "ghcr.io/astral-sh/uv"
    prefixed_errors = _validate_docker_dependabot_config(registry_prefixed)
    assert (
        "docker.groups.containers.exclude-patterns entry 'ghcr.io/astral-sh/uv' "
        "must omit registry host prefixes such as 'ghcr.io/'"
    ) in prefixed_errors
    assert (
        "docker.ignore dependency-name 'ghcr.io/astral-sh/uv' "
        "must omit registry host prefixes such as 'ghcr.io/'"
    ) in prefixed_errors

    # Reject missing semver update-types or missing containers exclusion on astral-sh/uv.
    unisolated = yaml.safe_load(DEPENDABOT_CONFIG_PATH.read_text(encoding="utf-8"))
    for entry in unisolated["updates"]:
        if entry.get("package-ecosystem") == "docker":
            entry["groups"]["containers"].pop("exclude-patterns", None)
            for ignore_item in entry["ignore"]:
                if ignore_item.get("dependency-name") == "astral-sh/uv":
                    ignore_item["update-types"] = [
                        "version-update:semver-major",
                        "version-update:semver-minor",
                    ]
    unisolated_errors = _validate_docker_dependabot_config(unisolated)
    assert any("exclude-patterns must be ['astral-sh/uv']" in err for err in unisolated_errors)
    assert any("version-update:semver-patch" in err for err in unisolated_errors)

    # Reject versions-based ignore on astral-sh/uv so same-version digest rebuilds stay enabled.
    versions_blocked = yaml.safe_load(DEPENDABOT_CONFIG_PATH.read_text(encoding="utf-8"))
    for entry in versions_blocked["updates"]:
        if entry.get("package-ecosystem") == "docker":
            for ignore_item in entry["ignore"]:
                if ignore_item.get("dependency-name") == "astral-sh/uv":
                    ignore_item["versions"] = [">=0.0.0"]
    assert any(
        "same-version digest rebuilds" in err
        for err in _validate_docker_dependabot_config(versions_blocked)
    )

    # Verify same-version SHA-256 digest rebuilds of engine/Dockerfile line 1 and rotated
    # 40-hex setup-uv commit SHAs pass, while unaligned uv semver bumps or mutable tags fail.
    ci_raw = CI_WORKFLOW_PATH.read_text(encoding="utf-8")
    dockerfile_raw = ENGINE_DOCKERFILE_PATH.read_text(encoding="utf-8")
    pyproject = _load_toml(ENGINE_PYPROJECT_PATH)

    alt_digest = "b" * 64 if f"@sha256:{'a' * 64}" in dockerfile_raw else "a" * 64
    rebuilt_digest_dockerfile = re.sub(
        r"(FROM\s+(?:--platform=\$BUILDPLATFORM\s+)?ghcr\.io/astral-sh/uv:\d+\.\d+\.\d+-python3\.12-[^\s@]+@sha256:)[0-9a-f]{64}",
        rf"\g<1>{alt_digest}",
        dockerfile_raw,
        count=1,
    )
    assert rebuilt_digest_dockerfile != dockerfile_raw
    assert (
        _validate_uv_pin_parity(
            ci=_load_workflow(CI_WORKFLOW_PATH),
            dockerfile_text=rebuilt_digest_dockerfile,
            pyproject=pyproject,
        )
        == []
    )

    drifted_uv_dockerfile = re.sub(
        r"(FROM\s+(?:--platform=\$BUILDPLATFORM\s+)?ghcr\.io/astral-sh/uv:\d+\.\d+\.)(\d+)(-python3\.12-)",
        lambda m: f"{m.group(1)}{int(m.group(2)) + 1}{m.group(3)}",
        dockerfile_raw,
        count=1,
    )
    assert drifted_uv_dockerfile != dockerfile_raw
    drifted_uv_errors = _validate_uv_pin_parity(
        ci=_load_workflow(CI_WORKFLOW_PATH),
        dockerfile_text=drifted_uv_dockerfile,
        pyproject=pyproject,
    )
    assert any("!= engine/Dockerfile uv version" in err for err in drifted_uv_errors)

    alt_action_sha = "b" * 40 if f"astral-sh/setup-uv@{'a' * 40}" in ci_raw else "a" * 40
    rotated_ci_raw = re.sub(
        r"astral-sh/setup-uv@[0-9a-f]{40}",
        f"astral-sh/setup-uv@{alt_action_sha}",
        ci_raw,
    )
    assert rotated_ci_raw != ci_raw
    assert (
        _validate_uv_pin_parity(
            ci=yaml.safe_load(rotated_ci_raw),
            dockerfile_text=dockerfile_raw,
            pyproject=pyproject,
        )
        == []
    )

    tag_ci_raw = re.sub(
        r"astral-sh/setup-uv@[0-9a-f]{40}",
        "astral-sh/setup-uv@v10.4.0",
        ci_raw,
    )
    assert tag_ci_raw != ci_raw
    tag_ci_errors = _validate_uv_pin_parity(
        ci=yaml.safe_load(tag_ci_raw),
        dockerfile_text=dockerfile_raw,
        pyproject=pyproject,
    )
    assert any(
        "setup-uv action must be pinned to a full commit SHA" in err
        for err in tag_ci_errors
    )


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


def _validate_publish_oci_annotations(publish: dict) -> list[str]:
    errors: list[str] = []
    steps = publish.get("jobs", {}).get("publish", {}).get("steps", [])
    steps_by_id = {
        step["id"]: step
        for step in steps
        if isinstance(step, dict) and isinstance(step.get("id"), str)
    }

    expected_pairs = (
        ("web-metadata", "web-build", "bookward"),
        ("engine-metadata", "engine-build", "bookward-engine"),
    )
    for meta_id, build_id, image_title in expected_pairs:
        meta_step = steps_by_id.get(meta_id)
        if not isinstance(meta_step, dict):
            errors.append(f"Missing metadata step {meta_id!r}")
            continue

        meta_env = meta_step.get("env")
        levels_raw = (
            meta_env.get("DOCKER_METADATA_ANNOTATIONS_LEVELS", "")
            if isinstance(meta_env, dict)
            else ""
        )
        levels = [part.strip() for part in str(levels_raw).split(",") if part.strip()]
        if len(levels) != 2 or set(levels) != {"manifest", "index"}:
            errors.append(
                f"{meta_id} must set env.DOCKER_METADATA_ANNOTATIONS_LEVELS to manifest,index"
            )

        meta_with = meta_step.get("with")
        if not isinstance(meta_with, dict):
            errors.append(f"{meta_id} missing with inputs")
            continue

        expected_title = f"org.opencontainers.image.title={image_title}"
        label_lines = [
            line.strip()
            for line in str(meta_with.get("labels", "")).splitlines()
            if line.strip()
        ]
        if expected_title not in label_lines:
            errors.append(f"{meta_id} with.labels must include {expected_title}")

        annotation_lines = [
            line.strip()
            for line in str(meta_with.get("annotations", "")).splitlines()
            if line.strip()
        ]
        if expected_title not in annotation_lines:
            errors.append(f"{meta_id} with.annotations must include {expected_title}")

        build_step = steps_by_id.get(build_id)
        if not isinstance(build_step, dict):
            errors.append(f"Missing build step {build_id!r}")
            continue

        build_with = build_step.get("with")
        if not isinstance(build_with, dict):
            errors.append(f"{build_id} missing with inputs")
            continue

        expected_labels = f"${{{{ steps.{meta_id}.outputs.labels }}}}"
        if build_with.get("labels") != expected_labels:
            errors.append(f"{build_id} must set labels to {expected_labels}")

        expected_annotations = f"${{{{ steps.{meta_id}.outputs.annotations }}}}"
        if build_with.get("annotations") != expected_annotations:
            errors.append(f"{build_id} must set annotations to {expected_annotations}")

        if "provenance" in build_with:
            errors.append(f"{build_id} must leave provenance unset for default public attestations")

    return errors


def _parse_csv_kv(raw: object) -> dict[str, str]:
    entries: dict[str, str] = {}
    for part in str(raw or "").split(","):
        trimmed = part.strip()
        if not trimmed:
            continue
        if "=" not in trimmed:
            entries[trimmed] = ""
            continue
        key, val = trimmed.split("=", 1)
        entries[key.strip()] = val.strip()
    return entries


def _validate_publish_multiplatform_policy(publish: dict) -> list[str]:
    errors: list[str] = []
    publish_job = publish.get("jobs", {}).get("publish", {})
    if not isinstance(publish_job, dict):
        return ["publish.yml missing jobs.publish mapping"]

    timeout_minutes = publish_job.get("timeout-minutes")
    if (
        isinstance(timeout_minutes, bool)
        or not isinstance(timeout_minutes, int)
        or not (45 <= timeout_minutes <= MAX_JOB_TIMEOUT_MINUTES)
    ):
        errors.append(
            "publish.yml jobs.publish timeout-minutes must be an integer "
            f"from 45 to {MAX_JOB_TIMEOUT_MINUTES}, got {timeout_minutes!r}"
        )

    steps = publish_job.get("steps", [])
    if not isinstance(steps, list):
        return [*errors, "publish.yml jobs.publish.steps must be a list"]

    external_steps = [
        step
        for step in steps
        if isinstance(step, dict)
        and isinstance(step.get("uses"), str)
        and not step["uses"].startswith("./")
    ]
    if len(external_steps) != 8:
        errors.append(
            f"Expected 8 external action steps in jobs.publish, found {len(external_steps)}"
        )
    for step in external_steps:
        uses = step["uses"]
        if PINNED_EXTERNAL_ACTION_RE.fullmatch(uses) is None:
            errors.append(
                f"External action {uses!r} in jobs.publish must be pinned to a 40-char commit SHA"
            )

    qemu_indices = [
        idx
        for idx, step in enumerate(steps)
        if isinstance(step, dict)
        and str(step.get("uses", "")).startswith("docker/setup-qemu-action@")
    ]
    buildx_indices = [
        idx
        for idx, step in enumerate(steps)
        if isinstance(step, dict)
        and str(step.get("uses", "")).startswith("docker/setup-buildx-action@")
    ]
    if len(qemu_indices) != 1:
        errors.append("jobs.publish must define exactly one docker/setup-qemu-action step")
    if len(buildx_indices) != 1:
        errors.append("jobs.publish must define exactly one docker/setup-buildx-action step")

    step_index_by_id = {
        step["id"]: idx
        for idx, step in enumerate(steps)
        if isinstance(step, dict) and isinstance(step.get("id"), str)
    }

    if len(qemu_indices) == 1 and len(buildx_indices) == 1:
        qemu_idx = qemu_indices[0]
        buildx_idx = buildx_indices[0]
        if not (qemu_idx < buildx_idx):
            errors.append("docker/setup-qemu-action must run before docker/setup-buildx-action")
        for build_id in ("web-build", "engine-build", "promote-tags"):
            if build_id in step_index_by_id and not (buildx_idx < step_index_by_id[build_id]):
                errors.append(f"docker/setup-buildx-action must run before {build_id}")

        qemu_with = steps[qemu_idx].get("with")
        raw_qemu_platforms = (
            qemu_with.get("platforms") if isinstance(qemu_with, dict) else None
        )
        qemu_platforms = [
            part.strip()
            for part in str("all" if raw_qemu_platforms is None else raw_qemu_platforms).split(",")
            if part.strip()
        ]
        if (raw_qemu_platforms is not None and not qemu_platforms) or not (
            {"all", "arm64", "linux/arm64"} & set(qemu_platforms)
        ):
            errors.append("docker/setup-qemu-action must enable arm64 emulation")

    for build_id, ci_scope, release_scope in (
        ("web-build", "bookward", "bookward-release"),
        ("engine-build", "bookward-engine", "bookward-engine-release"),
    ):
        if build_id not in step_index_by_id:
            errors.append(f"Missing build step {build_id!r}")
            continue
        build_with = steps[step_index_by_id[build_id]].get("with")
        if not isinstance(build_with, dict):
            errors.append(f"{build_id} missing with inputs")
            continue

        platforms = [
            part.strip()
            for part in str(build_with.get("platforms", "")).split(",")
            if part.strip()
        ]
        if len(platforms) != 2 or set(platforms) != {"linux/amd64", "linux/arm64"}:
            errors.append(f"{build_id} must set platforms to linux/amd64,linux/arm64")

        cache_from_entries = [
            _parse_csv_kv(line)
            for line in str(build_with.get("cache-from", "")).splitlines()
            if line.strip()
        ]
        has_ci_cache = any(
            entry.get("type") == "gha" and entry.get("scope") == ci_scope
            for entry in cache_from_entries
        )
        has_release_cache = any(
            entry.get("type") == "gha" and entry.get("scope") == release_scope
            for entry in cache_from_entries
        )
        if not (has_ci_cache and has_release_cache):
            errors.append(
                f"{build_id} cache-from must include type=gha scopes {ci_scope!r} and {release_scope!r}"
            )

        cache_to = _parse_csv_kv(build_with.get("cache-to", ""))
        if (
            cache_to.get("type") != "gha"
            or cache_to.get("mode") != "max"
            or cache_to.get("scope") != release_scope
        ):
            errors.append(
                f"{build_id} cache-to must export type=gha,mode=max,scope={release_scope}"
            )

    return errors


def _validate_publish_attestation_policy(publish: dict) -> list[str]:
    errors: list[str] = []
    jobs = publish.get("jobs", {})
    if not isinstance(jobs, dict):
        return ["publish.yml missing jobs mapping"]

    publish_job = jobs.get("publish")
    if not isinstance(publish_job, dict):
        errors.append("publish.yml missing jobs.publish mapping")
    else:
        outputs = publish_job.get("outputs")
        expected_outputs = {
            "owner": "${{ steps.release.outputs.owner }}",
            "web_digest": "${{ steps.web-build.outputs.digest }}",
            "engine_digest": "${{ steps.engine-build.outputs.digest }}",
        }
        if not isinstance(outputs, dict):
            errors.append("jobs.publish must define outputs for owner, web_digest, and engine_digest")
        else:
            for key, expected_expr in expected_outputs.items():
                if outputs.get(key) != expected_expr:
                    errors.append(f"jobs.publish.outputs.{key} must be {expected_expr}")

    attest_job = jobs.get("attest")
    if not isinstance(attest_job, dict):
        return [*errors, "publish.yml missing jobs.attest mapping"]

    if "uses" in attest_job:
        errors.append("jobs.attest must run attestation steps directly")

    needs = attest_job.get("needs")
    if needs != "publish" and needs != ["publish"]:
        errors.append(f"jobs.attest must set needs: publish, got {needs!r}")

    if attest_job.get("runs-on") != "ubuntu-latest":
        errors.append(
            f"jobs.attest must set runs-on: ubuntu-latest, got {attest_job.get('runs-on')!r}"
        )

    timeout_minutes = attest_job.get("timeout-minutes")
    if (
        isinstance(timeout_minutes, bool)
        or not isinstance(timeout_minutes, int)
        or not (1 <= timeout_minutes <= MAX_JOB_TIMEOUT_MINUTES)
    ):
        errors.append(
            "jobs.attest timeout-minutes must be an integer "
            f"from 1 to {MAX_JOB_TIMEOUT_MINUTES}, got {timeout_minutes!r}"
        )

    expected_permissions = {
        "id-token": "write",
        "attestations": "write",
        "packages": "read",
    }
    permissions = attest_job.get("permissions")
    if isinstance(permissions, dict) and permissions.get("packages") == "write":
        errors.append("jobs.attest must not grant packages: write")
    if isinstance(permissions, dict) and permissions.get("contents") == "write":
        errors.append("jobs.attest must not grant contents: write")
    if permissions != expected_permissions:
        errors.append(
            f"jobs.attest permissions must be {expected_permissions!r}, got {permissions!r}"
        )

    steps = attest_job.get("steps")
    if not isinstance(steps, list):
        return [*errors, "jobs.attest.steps must be a list"]

    for step in steps:
        if not isinstance(step, dict):
            continue
        uses = step.get("uses")
        if isinstance(uses, str) and uses.startswith("actions/checkout@"):
            errors.append("jobs.attest must not run actions/checkout")
        if "run" in step:
            errors.append("jobs.attest must not define shell run steps")
        if isinstance(uses, str) and not uses.startswith("./"):
            if PINNED_EXTERNAL_ACTION_RE.fullmatch(uses) is None:
                errors.append(
                    f"External action {uses!r} in jobs.attest must be pinned to a 40-char commit SHA"
                )

    attest_steps = [
        step
        for step in steps
        if isinstance(step, dict)
        and isinstance(step.get("uses"), str)
        and step["uses"].startswith("actions/attest-build-provenance@")
    ]
    if len(steps) != 2 or len(attest_steps) != 2:
        errors.append(
            f"jobs.attest must define exactly 2 actions/attest-build-provenance steps, found {len(attest_steps)} of {len(steps)}"
        )

    for step in attest_steps:
        step_with = step.get("with")
        if not isinstance(step_with, dict):
            errors.append(f"attest step {step.get('name')!r} missing with inputs")
            continue
        if "push-to-registry" in step_with:
            errors.append(
                f"attest step {step.get('name')!r} must leave push-to-registry unset"
            )

    expected_targets = (
        (
            "bookward",
            "ghcr.io/${{ needs.publish.outputs.owner }}/bookward",
            "${{ needs.publish.outputs.web_digest }}",
        ),
        (
            "bookward-engine",
            "ghcr.io/${{ needs.publish.outputs.owner }}/bookward-engine",
            "${{ needs.publish.outputs.engine_digest }}",
        ),
    )
    for label, subject_name, subject_digest in expected_targets:
        matching = [
            step
            for step in attest_steps
            if isinstance(step.get("with"), dict)
            and step["with"].get("subject-name") == subject_name
        ]
        if len(matching) != 1:
            errors.append(f"jobs.attest must attest subject-name {subject_name}")
        elif matching[0]["with"].get("subject-digest") != subject_digest:
            errors.append(
                f"attest step for {label} must set subject-digest to {subject_digest}"
            )

    return errors


def test_publish_job_determines_latest_release_after_lock_with_full_tag_history():
    publish = _load_workflow(PUBLISH_WORKFLOW_PATH)
    assert _validate_publish_oci_annotations(publish) == []
    assert _validate_publish_multiplatform_policy(publish) == []
    steps = publish["jobs"]["publish"]["steps"]

    step_indices = {
        step.get("id") or step.get("name"): idx
        for idx, step in enumerate(steps)
    }

    checkout_idx = step_indices["Check out source"]
    release_idx = step_indices["release"]
    qemu_idx = step_indices["Set up QEMU"]
    buildx_idx = step_indices["Set up Buildx"]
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
    assert qemu_idx < buildx_idx < push_web_idx < push_engine_idx < promote_idx
    assert release_idx < engine_meta_idx < push_engine_idx < promote_idx

    for build_idx, meta_id in (
        (push_web_idx, "web-metadata"),
        (push_engine_idx, "engine-metadata"),
    ):
        build_with = steps[build_idx]["with"]
        assert "tags" not in build_with
        assert "push" not in build_with
        assert "provenance" not in build_with
        assert build_with["platforms"] == "linux/amd64,linux/arm64"
        assert build_with["sbom"] is True
        assert build_with["labels"] == f"${{{{ steps.{meta_id}.outputs.labels }}}}"
        assert build_with["annotations"] == f"${{{{ steps.{meta_id}.outputs.annotations }}}}"
        assert "push-by-digest=true" in build_with["outputs"]
        assert "name-canonical=true" in build_with["outputs"]

    checkout_step = steps[checkout_idx]
    assert checkout_step.get("with", {}).get("fetch-depth") == 0

    for meta_idx, expected_title in (
        (web_meta_idx, "bookward"),
        (engine_meta_idx, "bookward-engine"),
    ):
        meta_step = steps[meta_idx]
        assert meta_step["env"]["DOCKER_METADATA_ANNOTATIONS_LEVELS"] == "manifest,index"
        tags_cfg = meta_step["with"]["tags"]
        assert "steps.release.outputs.latest == 'true'" in tags_cfg
        assert meta_step["with"]["labels"].strip() == f"org.opencontainers.image.title={expected_title}"
        assert meta_step["with"]["annotations"].strip() == (
            f"org.opencontainers.image.title={expected_title}"
        )

    manifest_only = _load_workflow(PUBLISH_WORKFLOW_PATH)
    manifest_only["jobs"]["publish"]["steps"][web_meta_idx]["env"][
        "DOCKER_METADATA_ANNOTATIONS_LEVELS"
    ] = "manifest"
    assert (
        "web-metadata must set env.DOCKER_METADATA_ANNOTATIONS_LEVELS to manifest,index"
        in _validate_publish_oci_annotations(manifest_only)
    )

    missing_engine_title = _load_workflow(PUBLISH_WORKFLOW_PATH)
    missing_engine_title["jobs"]["publish"]["steps"][engine_meta_idx]["with"][
        "annotations"
    ] = "org.opencontainers.image.title=bookward\n"
    assert (
        "engine-metadata with.annotations must include org.opencontainers.image.title=bookward-engine"
        in _validate_publish_oci_annotations(missing_engine_title)
    )

    missing_build_annotations = _load_workflow(PUBLISH_WORKFLOW_PATH)
    missing_build_annotations["jobs"]["publish"]["steps"][push_web_idx]["with"].pop(
        "annotations", None
    )
    assert (
        "web-build must set annotations to ${{ steps.web-metadata.outputs.annotations }}"
        in _validate_publish_oci_annotations(missing_build_annotations)
    )


def test_publish_workflow_enforces_qemu_multiplatform_builds_and_ci_cache_alignment():
    publish_raw = PUBLISH_WORKFLOW_PATH.read_text(encoding="utf-8")
    publish = _load_workflow(PUBLISH_WORKFLOW_PATH)
    ci = _load_workflow(CI_WORKFLOW_PATH)

    assert publish["jobs"]["publish"]["timeout-minutes"] == 45
    assert _validate_publish_multiplatform_policy(publish) == []

    # Weekly Dependabot 40-char SHA rotations remain valid.
    rotated_publish_raw = _rotate_action_shas(publish_raw)
    assert rotated_publish_raw != publish_raw
    assert _validate_publish_multiplatform_policy(yaml.safe_load(rotated_publish_raw)) == []

    # Verify ci.yml containers job stays single-platform (load: true) and exports the
    # warm Linux x64 GHA cache scopes read by publish.yml.
    ci_build_steps = [
        step
        for step in ci["jobs"]["containers"]["steps"]
        if str(step.get("uses", "")).startswith("docker/build-push-action@")
    ]
    assert len(ci_build_steps) == 2
    expected_ci_scopes = {"bookward", "bookward-engine"}
    observed_ci_scopes: set[str] = set()
    for ci_step in ci_build_steps:
        ci_with = ci_step["with"]
        assert ci_with.get("load") is True
        assert ci_with.get("push") is False
        assert "platforms" not in ci_with
        ci_cache_to = _parse_csv_kv(ci_with.get("cache-to", ""))
        assert ci_cache_to.get("type") == "gha"
        assert ci_cache_to.get("mode") == "max"
        observed_ci_scopes.add(ci_cache_to.get("scope", ""))
    assert observed_ci_scopes == expected_ci_scopes

    # Reject omitted QEMU setup.
    no_qemu = copy.deepcopy(publish)
    no_qemu["jobs"]["publish"]["steps"] = [
        step
        for step in no_qemu["jobs"]["publish"]["steps"]
        if not str(step.get("uses", "")).startswith("docker/setup-qemu-action@")
    ]
    no_qemu_errors = _validate_publish_multiplatform_policy(no_qemu)
    assert "jobs.publish must define exactly one docker/setup-qemu-action step" in no_qemu_errors

    # Reject QEMU registered after Buildx.
    swapped_order = copy.deepcopy(publish)
    steps = swapped_order["jobs"]["publish"]["steps"]
    qemu_idx = next(
        idx
        for idx, s in enumerate(steps)
        if str(s.get("uses", "")).startswith("docker/setup-qemu-action@")
    )
    buildx_idx = next(
        idx
        for idx, s in enumerate(steps)
        if str(s.get("uses", "")).startswith("docker/setup-buildx-action@")
    )
    steps[qemu_idx], steps[buildx_idx] = steps[buildx_idx], steps[qemu_idx]
    assert (
        "docker/setup-qemu-action must run before docker/setup-buildx-action"
        in _validate_publish_multiplatform_policy(swapped_order)
    )

    # Reject QEMU platforms omitting arm64.
    qemu_no_arm64 = copy.deepcopy(publish)
    qemu_no_arm64["jobs"]["publish"]["steps"][qemu_idx]["with"] = {"platforms": "amd64"}
    assert (
        "docker/setup-qemu-action must enable arm64 emulation"
        in _validate_publish_multiplatform_policy(qemu_no_arm64)
    )

    # Reject missing linux/arm64 on either image build.
    for build_id in ("web-build", "engine-build"):
        single_arch = copy.deepcopy(publish)
        for step in single_arch["jobs"]["publish"]["steps"]:
            if step.get("id") == build_id:
                step["with"]["platforms"] = "linux/amd64"
        assert (
            f"{build_id} must set platforms to linux/amd64,linux/arm64"
            in _validate_publish_multiplatform_policy(single_arch)
        )

    # Reject missing multi-arch cache export or missing warm CI cache import.
    missing_cache_to = copy.deepcopy(publish)
    for step in missing_cache_to["jobs"]["publish"]["steps"]:
        if step.get("id") == "web-build":
            step["with"].pop("cache-to", None)
    assert (
        "web-build cache-to must export type=gha,mode=max,scope=bookward-release"
        in _validate_publish_multiplatform_policy(missing_cache_to)
    )

    missing_ci_cache = copy.deepcopy(publish)
    for step in missing_ci_cache["jobs"]["publish"]["steps"]:
        if step.get("id") == "engine-build":
            step["with"]["cache-from"] = "type=gha,scope=bookward-engine-release"
    assert (
        "engine-build cache-from must include type=gha scopes 'bookward-engine' and 'bookward-engine-release'"
        in _validate_publish_multiplatform_policy(missing_ci_cache)
    )

    # Reject timeout below 45 minutes.
    short_timeout = copy.deepcopy(publish)
    short_timeout["jobs"]["publish"]["timeout-minutes"] = 30
    assert any(
        "timeout-minutes must be an integer from 45 to 60" in err
        for err in _validate_publish_multiplatform_policy(short_timeout)
    )


def test_publish_workflow_attests_promoted_digests_with_least_privilege_oidc():
    publish_raw = PUBLISH_WORKFLOW_PATH.read_text(encoding="utf-8")
    publish = _load_workflow(PUBLISH_WORKFLOW_PATH)

    assert publish["jobs"]["publish"]["permissions"] == {
        "contents": "read",
        "packages": "write",
    }
    assert publish["jobs"]["publish"]["outputs"] == {
        "owner": "${{ steps.release.outputs.owner }}",
        "web_digest": "${{ steps.web-build.outputs.digest }}",
        "engine_digest": "${{ steps.engine-build.outputs.digest }}",
    }

    attest_job = publish["jobs"]["attest"]
    assert attest_job["needs"] == "publish"
    assert attest_job["runs-on"] == "ubuntu-latest"
    assert attest_job["timeout-minutes"] == 10
    assert attest_job["permissions"] == {
        "id-token": "write",
        "attestations": "write",
        "packages": "read",
    }
    assert len(attest_job["steps"]) == 2
    assert _validate_publish_attestation_policy(publish) == []

    # Weekly Dependabot 40-char SHA rotations remain valid for jobs.attest too.
    rotated_publish_raw = _rotate_action_shas(publish_raw)
    assert rotated_publish_raw != publish_raw
    assert _validate_publish_attestation_policy(yaml.safe_load(rotated_publish_raw)) == []

    # Reject missing attest job.
    missing_attest = copy.deepcopy(publish)
    missing_attest["jobs"].pop("attest")
    assert "publish.yml missing jobs.attest mapping" in _validate_publish_attestation_policy(
        missing_attest
    )

    # Reject missing publish output.
    missing_output = copy.deepcopy(publish)
    missing_output["jobs"]["publish"]["outputs"].pop("engine_digest")
    assert (
        "jobs.publish.outputs.engine_digest must be ${{ steps.engine-build.outputs.digest }}"
        in _validate_publish_attestation_policy(missing_output)
    )

    # Reject wrong needs.
    wrong_needs = copy.deepcopy(publish)
    wrong_needs["jobs"]["attest"]["needs"] = "checks"
    assert any(
        "jobs.attest must set needs: publish" in err
        for err in _validate_publish_attestation_policy(wrong_needs)
    )

    # Reject invalid timeout.
    bad_timeout = copy.deepcopy(publish)
    bad_timeout["jobs"]["attest"]["timeout-minutes"] = 0
    assert any(
        "jobs.attest timeout-minutes must be an integer from 1 to 60" in err
        for err in _validate_publish_attestation_policy(bad_timeout)
    )

    # Reject broadened permissions (packages: write or contents: write).
    packages_write = copy.deepcopy(publish)
    packages_write["jobs"]["attest"]["permissions"]["packages"] = "write"
    packages_write_errors = _validate_publish_attestation_policy(packages_write)
    assert "jobs.attest must not grant packages: write" in packages_write_errors

    contents_write = copy.deepcopy(publish)
    contents_write["jobs"]["attest"]["permissions"]["contents"] = "write"
    contents_write_errors = _validate_publish_attestation_policy(contents_write)
    assert "jobs.attest must not grant contents: write" in contents_write_errors

    # Reject unpinned action ref.
    unpinned = copy.deepcopy(publish)
    unpinned["jobs"]["attest"]["steps"][0]["uses"] = "actions/attest-build-provenance@v4"
    assert (
        "External action 'actions/attest-build-provenance@v4' in jobs.attest must be pinned to a 40-char commit SHA"
        in _validate_publish_attestation_policy(unpinned)
    )

    # Reject swapped subject-digest wiring.
    swapped_digest = copy.deepcopy(publish)
    swapped_digest["jobs"]["attest"]["steps"][1]["with"]["subject-digest"] = (
        "${{ needs.publish.outputs.web_digest }}"
    )
    assert (
        "attest step for bookward-engine must set subject-digest to ${{ needs.publish.outputs.engine_digest }}"
        in _validate_publish_attestation_policy(swapped_digest)
    )

    # Reject explicit push-to-registry.
    push_to_registry = copy.deepcopy(publish)
    push_to_registry["jobs"]["attest"]["steps"][0]["with"]["push-to-registry"] = True
    assert (
        "attest step 'Attest Bookward image' must leave push-to-registry unset"
        in _validate_publish_attestation_policy(push_to_registry)
    )

    # Reject actions/checkout or shell run step in jobs.attest.
    with_checkout = copy.deepcopy(publish)
    with_checkout["jobs"]["attest"]["steps"].insert(
        0,
        {
            "name": "Check out source",
            "uses": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
        },
    )
    checkout_errors = _validate_publish_attestation_policy(with_checkout)
    assert "jobs.attest must not run actions/checkout" in checkout_errors

    with_run = copy.deepcopy(publish)
    with_run["jobs"]["attest"]["steps"].append({"name": "Debug", "run": "echo hi"})
    assert "jobs.attest must not define shell run steps" in _validate_publish_attestation_policy(
        with_run
    )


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


def test_gitignore_excludes_runtime_secrets_databases_and_backups_without_hiding_tracked_routes(
    tmp_path: Path,
):
    repo_dir = tmp_path / "gitignore_repo"
    _init_git_repo(repo_dir)
    (repo_dir / ".gitignore").write_text(
        GITIGNORE_PATH.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    def _check_ignored(paths: list[str]) -> set[str]:
        result = subprocess.run(
            [
                "git",
                "-c",
                "core.excludesFile=/dev/null",
                "check-ignore",
                "--no-index",
                *paths,
            ],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode in (0, 1), result.stderr
        return set(result.stdout.splitlines())

    ignored_runtime_paths = [
        ".env",
        ".env.local",
        ".env.test",
        "src/.env.test",
        "engine/.env",
        "data/afterword.db",
        "data/afterword.db-wal",
        "data/afterword.db-shm",
        "data/afterword.db.auth.sqlite3",
        "data/afterword.db.auth.sqlite3-wal",
        "data/afterword.db.auth.sqlite3-shm",
        "data/secret.key",
        "data/auth_registry.secret.key",
        "data/profiles/test-profile.sqlite3",
        "data/profiles/test-profile.sqlite3-wal",
        "data/profiles/test-profile.sqlite3-shm",
        "data/profiles/test-profile.sqlite3.secret.key",
        "data/.afterword.bookward-restore-in-progress.json",
        "data/.afterword.bookward-restore-in-progress.json.key",
        "data/.bookward-restore-in-progress.json.key",
        "backups/bookward-20260101T000000Z-12345678.sqlite3",
        "backups/bookward-20260101T000000Z-12345678.secret.key",
        "backups/bookward-20260101T000000Z-12345678.manifest.json",
        "engine/backups/bookward-20260101T000000Z-12345678.sqlite3",
        "data/backups/bookward-20260101T000000Z-12345678.sqlite3",
        "bookward-20260101T000000Z-12345678.manifest.json",
        "secret.key",
        "auth_registry.secret.key",
        "bookward-20260101T000000Z-12345678.secret.key",
    ]
    ignored = _check_ignored(ignored_runtime_paths)
    missing_ignores = [path for path in ignored_runtime_paths if path not in ignored]
    assert missing_ignores == [], f"Expected runtime paths to be ignored: {missing_ignores}"

    unignored_tracked_paths = [
        ".env.example",
        "src/routes/api/backups/+server.ts",
        "src/lib/backup-status.ts",
        "engine/afterword_engine/backups.py",
        "engine/afterword_engine/secrets.py",
        "engine/afterword_engine/registry_keys.py",
        "engine/tests/test_backups.py",
    ]
    unexpectedly_ignored = sorted(_check_ignored(unignored_tracked_paths))
    assert (
        unexpectedly_ignored == []
    ), f"Tracked paths must not be ignored by .gitignore: {unexpectedly_ignored}"


def test_git_tracked_files_match_no_gitignore_rules_and_only_env_example_for_sensitive_globs():
    tracked_ignored = subprocess.run(
        [
            "git",
            "-c",
            "core.excludesFile=/dev/null",
            "ls-files",
            "-ci",
            "--exclude-standard",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert (
        tracked_ignored == []
    ), f"Tracked files must not match .gitignore rules: {tracked_ignored}"

    sensitive_globs = [
        ":(glob)**/.env*",
        ":(glob)**/*.db*",
        ":(glob)**/*.sqlite*",
        ":(glob)**/*secret.key",
        ":(glob)**/*.bookward-restore-in-progress.json*",
        ":(glob)**/bookward-*.manifest.json",
        "backups/",
        "engine/backups/",
        "data/backups/",
        "data/profiles/",
    ]
    tracked_sensitive = subprocess.run(
        ["git", "ls-files", "--", *sensitive_globs],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert tracked_sensitive == [".env.example"]


TARGET_LINUX_ARCHITECTURES = ("x86_64", "aarch64")
ENGINE_CONTAINER_PYTHON_VERSION = (3, 12)
ENGINE_CONTAINER_GLIBC_VERSION = (2, 41)  # Debian Trixie in python:3.12-slim
WHEEL_SHA256_HASH_RE = re.compile(r"^sha256:[0-9a-fA-F]{64}$")


def _linux_cp312_marker_environment(arch: str) -> dict[str, str]:
    py_major, py_minor = ENGINE_CONTAINER_PYTHON_VERSION
    py_ver = f"{py_major}.{py_minor}"
    return {
        "os_name": "posix",
        "sys_platform": "linux",
        "platform_machine": arch,
        "platform_python_implementation": "CPython",
        "platform_release": "6.6.0",
        "platform_system": "Linux",
        "platform_version": "#1 SMP",
        "python_version": py_ver,
        "python_full_version": f"{py_ver}.0",
        "implementation_name": "cpython",
        "implementation_version": f"{py_ver}.0",
    }


def _linux_cp312_compatible_tags(
    arch: str,
    *,
    python_version: tuple[int, int] = ENGINE_CONTAINER_PYTHON_VERSION,
    glibc_version: tuple[int, int] = ENGINE_CONTAINER_GLIBC_VERSION,
) -> frozenset[Tag]:
    glibc_major, glibc_minor = glibc_version
    platforms = [
        f"manylinux_{glibc_major}_{minor}_{arch}" for minor in range(glibc_minor, 4, -1)
    ]
    if glibc_version >= (2, 17):
        platforms.append(f"manylinux2014_{arch}")
    if arch == "x86_64":
        if glibc_version >= (2, 12):
            platforms.append("manylinux2010_x86_64")
        if glibc_version >= (2, 5):
            platforms.append("manylinux1_x86_64")
    platforms.append(f"linux_{arch}")

    py_major, py_minor = python_version
    abi = f"cp{py_major}{py_minor}"
    tags = set(cpython_tags(python_version, abis=[abi], platforms=platforms))
    tags.update(compatible_tags(python_version, interpreter=abi, platforms=platforms))
    return frozenset(tags)


def _evaluate_uv_lock_marker(
    raw_marker: object,
    env: dict[str, str],
    *,
    context: str,
    errors: list[str],
) -> bool:
    if raw_marker is None:
        return True
    if not isinstance(raw_marker, str):
        errors.append(f"Invalid marker on {context}: expected string, got {raw_marker!r}")
        return False
    try:
        return Marker(raw_marker).evaluate(env)
    except InvalidMarker as exc:
        errors.append(f"Invalid PEP 508 marker on {context}: {raw_marker!r} ({exc})")
        return False


def _collect_engine_container_closure(
    uv_lock: dict,
    *,
    arch: str,
    root_name: str = "bookward-engine",
) -> tuple[list[dict], list[str]]:
    errors: list[str] = []
    packages = uv_lock.get("package")
    if not isinstance(packages, list):
        return [], ["engine/uv.lock must define a [[package]] list"]

    by_name: dict[str, list[tuple[int, dict]]] = {}
    for idx, pkg in enumerate(packages):
        if isinstance(pkg, dict) and isinstance(pkg.get("name"), str):
            by_name.setdefault(canonicalize_name(pkg["name"]), []).append((idx, pkg))

    canonical_root = canonicalize_name(root_name)
    root_entries = by_name.get(canonical_root, [])
    if not root_entries:
        return [], [f"engine/uv.lock is missing root package {root_name!r}"]

    root_idx, root_pkg = root_entries[0]
    build_deps = root_pkg.get("dev-dependencies", {}).get("build")
    if not isinstance(build_deps, list) or not build_deps:
        errors.append(
            f"engine/uv.lock root package {root_name!r} must define non-empty dev-dependencies.build"
        )
        build_deps = []

    runtime_deps = root_pkg.get("dependencies", [])
    if not isinstance(runtime_deps, list):
        errors.append(f"engine/uv.lock root package {root_name!r} dependencies must be a list")
        runtime_deps = []

    env = _linux_cp312_marker_environment(arch)
    visited_pkgs: set[int] = set()
    visited_extras: set[tuple[int, str]] = set()
    queue: list[tuple[str, dict]] = [
        (f"{root_name} runtime dependency", dep) for dep in runtime_deps if isinstance(dep, dict)
    ]
    queue.extend(
        (f"{root_name} build dependency", dep) for dep in build_deps if isinstance(dep, dict)
    )

    while queue:
        origin, dep = queue.pop(0)
        dep_raw_name = dep.get("name")
        if not isinstance(dep_raw_name, str) or not dep_raw_name:
            errors.append(f"Invalid dependency entry under {origin} for linux_{arch}: {dep!r}")
            continue
        if not _evaluate_uv_lock_marker(
            dep.get("marker"),
            env,
            context=f"{origin} -> {dep_raw_name} (linux_{arch})",
            errors=errors,
        ):
            continue

        dep_name = canonicalize_name(dep_raw_name)
        candidates = by_name.get(dep_name, [])
        if not candidates:
            errors.append(
                f"Dependency {dep_raw_name!r} referenced by {origin} is missing from engine/uv.lock for linux_{arch}"
            )
            continue

        raw_extras = dep.get("extra", [])
        if isinstance(raw_extras, str):
            extras = [raw_extras]
        elif isinstance(raw_extras, list):
            extras = [extra for extra in raw_extras if isinstance(extra, str)]
        else:
            extras = []

        matched_any = False
        for idx, pkg in candidates:
            if "version" in dep and pkg.get("version") != dep["version"]:
                continue
            if "source" in dep and pkg.get("source") != dep["source"]:
                continue
            if not _evaluate_uv_lock_marker(
                pkg.get("marker"),
                env,
                context=f"package {pkg.get('name')}=={pkg.get('version')} (linux_{arch})",
                errors=errors,
            ):
                continue

            matched_any = True
            if idx == root_idx:
                continue

            if idx not in visited_pkgs:
                visited_pkgs.add(idx)
                for child in pkg.get("dependencies", []):
                    if isinstance(child, dict):
                        queue.append((f"{pkg['name']}=={pkg.get('version', '?')}", child))

            opt_deps = pkg.get("optional-dependencies", {})
            if isinstance(opt_deps, dict):
                normalized_opt_deps = {
                    canonicalize_name(k): v
                    for k, v in opt_deps.items()
                    if isinstance(k, str) and isinstance(v, list)
                }
                for extra in extras:
                    norm_extra = canonicalize_name(extra)
                    if (idx, norm_extra) not in visited_extras:
                        visited_extras.add((idx, norm_extra))
                        for child in normalized_opt_deps.get(norm_extra, []):
                            if isinstance(child, dict):
                                queue.append(
                                    (
                                        f"{pkg['name']}[{extra}]=={pkg.get('version', '?')}",
                                        child,
                                    )
                                )

        if not matched_any:
            errors.append(
                f"Dependency {dep_raw_name!r} referenced by {origin} matched no engine/uv.lock package for linux_{arch}"
            )

    closure = [packages[idx] for idx in sorted(visited_pkgs)]
    return closure, errors


def _validate_engine_uv_lock_wheels(
    uv_lock: dict,
    *,
    root_name: str = "bookward-engine",
    architectures: tuple[str, ...] = TARGET_LINUX_ARCHITECTURES,
) -> list[str]:
    errors: list[str] = []
    for arch in architectures:
        closure, closure_errors = _collect_engine_container_closure(
            uv_lock,
            arch=arch,
            root_name=root_name,
        )
        errors.extend(closure_errors)
        compatible_tags_set = _linux_cp312_compatible_tags(arch)

        for pkg in closure:
            pkg_name = str(pkg.get("name", "<unknown>"))
            pkg_version = str(pkg.get("version", "<unknown>"))
            wheels = pkg.get("wheels")
            if not isinstance(wheels, list) or not wheels:
                errors.append(
                    f"{pkg_name}=={pkg_version} in engine/uv.lock has no binary wheels (sdist-only) for linux_{arch}"
                )
                continue

            has_compatible_tag = False
            has_hashed_compatible_wheel = False
            for wheel in wheels:
                if not isinstance(wheel, dict):
                    continue
                raw_ref = wheel.get("filename") or wheel.get("url") or ""
                if not isinstance(raw_ref, str) or not raw_ref:
                    continue
                wheel_filename = unquote(urlparse(raw_ref).path.rsplit("/", 1)[-1])
                try:
                    _, _, _, wheel_tags = parse_wheel_filename(wheel_filename)
                except InvalidWheelFilename:
                    continue
                if not (wheel_tags & compatible_tags_set):
                    continue
                has_compatible_tag = True
                raw_hash = wheel.get("hash")
                if isinstance(raw_hash, str) and WHEEL_SHA256_HASH_RE.match(raw_hash):
                    has_hashed_compatible_wheel = True
                    break

            if not has_hashed_compatible_wheel:
                if has_compatible_tag:
                    errors.append(
                        f"{pkg_name}=={pkg_version} in engine/uv.lock lacks a valid sha256 hash on its compatible CPython 3.12 linux_{arch} wheel"
                    )
                else:
                    errors.append(
                        f"{pkg_name}=={pkg_version} in engine/uv.lock lacks a compatible CPython 3.12 glibc linux_{arch} wheel"
                    )

    return errors


def test_engine_uv_lock_provides_linux_x86_64_and_aarch64_container_wheels():
    pyproject = _load_toml(ENGINE_PYPROJECT_PATH)
    uv_lock = _load_toml(ENGINE_UV_LOCK_PATH)
    root_name = pyproject["project"]["name"]

    assert _validate_engine_uv_lock_wheels(uv_lock, root_name=root_name) == []

    for arch in TARGET_LINUX_ARCHITECTURES:
        closure, errors = _collect_engine_container_closure(
            uv_lock,
            arch=arch,
            root_name=root_name,
        )
        assert errors == []
        names = {canonicalize_name(pkg["name"]) for pkg in closure}
        # Runtime compiled + extra-activated + build-group packages are included.
        assert {
            "argon2-cffi-bindings",
            "cffi",
            "cryptography",
            "hatchling",
            "hf-xet",
            "numpy",
            "trove-classifiers",
            "uvloop",
        } <= names
        # Windows-only and non-container optional dependencies are excluded.
        assert "colorama" not in names
        assert "win32-setctime" not in names
        assert "pytest" not in names
        assert "sentence-transformers" not in names


def test_engine_uv_lock_wheel_validator_rejects_incompatible_and_unhashed_wheels():
    base_lock = _load_toml(ENGINE_UV_LOCK_PATH)

    def _find_pkg(lock: dict, name: str) -> dict:
        canonical = canonicalize_name(name)
        return next(
            pkg for pkg in lock["package"] if canonicalize_name(pkg["name"]) == canonical
        )

    # 1. Missing aarch64 wheel on a compiled runtime dependency.
    missing_arm64 = copy.deepcopy(base_lock)
    cffi_pkg = _find_pkg(missing_arm64, "cffi")
    cffi_pkg["wheels"] = [
        w for w in cffi_pkg["wheels"] if "aarch64" not in w.get("url", "")
    ]
    missing_arm64_errors = _validate_engine_uv_lock_wheels(missing_arm64)
    assert any(
        "cffi==" in err and "linux_aarch64" in err for err in missing_arm64_errors
    ), missing_arm64_errors
    assert not any("linux_x86_64" in err for err in missing_arm64_errors)

    # 2. musllinux-only wheels for aarch64.
    musl_only = copy.deepcopy(base_lock)
    cffi_musl = _find_pkg(musl_only, "cffi")
    cffi_musl["wheels"] = [
        w
        for w in cffi_musl["wheels"]
        if "aarch64" not in w.get("url", "") or "musllinux" in w.get("url", "")
    ]
    musl_errors = _validate_engine_uv_lock_wheels(musl_only)
    assert any(
        "cffi==" in err and "linux_aarch64" in err for err in musl_errors
    ), musl_errors

    # 3. Incompatible Python ABI tag only (e.g. cp314t free-threaded wheel on aarch64).
    cp314t_only = copy.deepcopy(base_lock)
    argon2_pkg = _find_pkg(cp314t_only, "argon2-cffi-bindings")
    argon2_pkg["wheels"] = [
        w
        for w in argon2_pkg["wheels"]
        if "aarch64" not in w.get("url", "") or "cp314-cp314t" in w.get("url", "")
    ]
    cp314t_errors = _validate_engine_uv_lock_wheels(cp314t_only)
    assert any(
        "argon2-cffi-bindings==" in err and "linux_aarch64" in err
        for err in cp314t_errors
    ), cp314t_errors

    # 4. manylinux glibc tag above python:3.12-slim ceiling.
    future_glibc = copy.deepcopy(base_lock)
    cffi_glibc = _find_pkg(future_glibc, "cffi")
    cffi_glibc["wheels"] = [
        w for w in cffi_glibc["wheels"] if "aarch64" not in w.get("url", "")
    ] + [
        {
            "url": f"https://files.pythonhosted.org/packages/xx/cffi-{cffi_glibc['version']}-cp312-cp312-manylinux_2_99_aarch64.whl",
            "hash": f"sha256:{'a' * 64}",
        }
    ]
    glibc_errors = _validate_engine_uv_lock_wheels(future_glibc)
    assert any(
        "cffi==" in err and "linux_aarch64" in err for err in glibc_errors
    ), glibc_errors

    # 5. Sdist-only package (empty wheels list) on runtime or build-group dependency.
    sdist_only = copy.deepcopy(base_lock)
    hatchling_pkg = _find_pkg(sdist_only, "hatchling")
    hatchling_pkg["wheels"] = []
    sdist_errors = _validate_engine_uv_lock_wheels(sdist_only)
    assert any(
        "hatchling==" in err and "sdist-only" in err and "linux_x86_64" in err
        for err in sdist_errors
    ), sdist_errors
    assert any(
        "hatchling==" in err and "sdist-only" in err and "linux_aarch64" in err
        for err in sdist_errors
    ), sdist_errors

    # 6. Missing or empty sha256 hash on the only compatible aarch64 wheel.
    missing_hash = copy.deepcopy(base_lock)
    cffi_unhashed = _find_pkg(missing_hash, "cffi")
    for wheel in cffi_unhashed["wheels"]:
        if "aarch64" in wheel.get("url", ""):
            wheel["hash"] = ""
    hash_errors = _validate_engine_uv_lock_wheels(missing_hash)
    assert any(
        "cffi==" in err and "sha256" in err and "linux_aarch64" in err
        for err in hash_errors
    ), hash_errors

    # 7. Windows-only and non-container optional packages do not cause false failures.
    non_container_mutated = copy.deepcopy(base_lock)
    for excluded_name in ("colorama", "sentence-transformers"):
        _find_pkg(non_container_mutated, excluded_name)["wheels"] = []
    assert _validate_engine_uv_lock_wheels(non_container_mutated) == []

