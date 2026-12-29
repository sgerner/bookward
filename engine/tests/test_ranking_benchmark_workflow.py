"""Keep the expensive comparison scoped and unprivileged."""

from fnmatch import fnmatchcase
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"


def test_benchmark_paths_and_permissions():
    benchmark = yaml.load((WORKFLOWS / "ranking-benchmark.yml").read_text(), Loader=yaml.BaseLoader)
    publisher = yaml.load((WORKFLOWS / "ranking-comment.yml").read_text(), Loader=yaml.BaseLoader)
    assert publisher["on"]["workflow_run"]["workflows"] == [benchmark["name"]]
    assert list(benchmark["on"]) == ["pull_request"]
    trigger = benchmark["on"]["pull_request"]
    assert trigger["branches"] == ["main"]

    def included(path):
        return any(fnmatchcase(path, pattern) for pattern in trigger["paths"])

    for module in ("ranking", "scoring", "read_profile", "reader_model", "discovery_slate", "identity"):
        assert included(f"engine/afterword_engine/{module}.py")
    assert included("benchmarks/ranking/goodbooks.json.gz")
    assert included("engine/scripts/benchmark_ranking.py")
    assert included("engine/afterword_engine/reference/choice-v1.npz")
    for path in ("README.md", "src/routes/+page.svelte", "engine/afterword_engine/backups.py",
                 "engine/tests/test_ranking.py", "benchmarks/ranking/README.md"):
        assert not included(path)

    assert benchmark["permissions"] == {"contents": "read"}
    job = benchmark["jobs"]["compare"]
    assert "permissions" not in job
    checkout = job["steps"][0]["with"]
    assert checkout["ref"] == "${{ github.event.pull_request.head.sha }}"
    assert checkout["persist-credentials"] == "false"
    assert checkout["fetch-depth"] == "0"
    assert job["steps"][-2]["with"]["name"] == publisher["jobs"]["comment"]["steps"][1]["with"]["name"]
    assert "regression" in job["steps"][-1]["if"]
    assert "exit 1" in job["steps"][-1]["run"]
