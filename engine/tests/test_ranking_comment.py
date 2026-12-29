"""Test the trusted publisher without GitHub credentials or network."""

from importlib.util import module_from_spec, spec_from_file_location
import json
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

GITHUB = Path(__file__).resolve().parents[2] / ".github"
spec = spec_from_file_location("ranking_comment", GITHUB.parent / "scripts/ranking_comment.py")
publisher = module_from_spec(spec)
spec.loader.exec_module(publisher)
RUN = {"head_sha": "b" * 40, "head_branch": "topic", "head_repository": {"id": 23},
       "html_url": "https://github.com/example/project/actions/runs/12"}


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/project")
    pr = {"state": "open", "base": {"ref": "main", "sha": "a" * 40},
          "head": {"sha": RUN["head_sha"], "ref": "topic", "repo": {"id": 23}}}
    (tmp_path / "number").write_text("42")
    for mode, (refs, rotate) in publisher.MODES.items():
        groups = {}
        for group in ("all", "5", "25", "100"):
            row = {"n": 384 if group == "all" else 128, "base": .5, "head": .6,
                   "delta": .1, "adjusted_p": 1., "ci95": [-.01, .22]}
            groups[group] = dict.fromkeys(publisher.METRICS, row)
        report = {"base": pr["base"]["sha"], "head": RUN["head_sha"], "fixture_sha256": "d" * 64,
                  "references": refs, "rotate": rotate, "quick": False, "dirty": False,
                  "groups": groups, "markdown": "@everyone"}
        (tmp_path / (mode + ".json")).write_text(json.dumps(report))
    return pr


def test_create_and_update_only_own_comment(tmp_path, monkeypatch, context):
    other = {"user": {"login": "someone"}, "body": publisher.MARKER, "id": 9}
    api = Mock(side_effect=[context, [other], {}])
    monkeypatch.setattr(publisher, "api", api)
    publisher.publish(RUN, tmp_path)
    path, method, body = api.call_args.args
    assert (path, method) == ("/issues/42/comments", "POST")
    assert body.startswith(publisher.MARKER)
    assert "@everyone" not in body
    assert body.count("High hits ↑") == 12
    assert "+0.10000" in body
    own = {"user": {"login": "github-actions[bot]"}, "body": body, "id": 10}
    api.side_effect = [context, [other] * 100, [own], {}]
    publisher.publish(RUN, tmp_path)
    assert api.call_args.args == ("/issues/comments/10", "PATCH", body)


@pytest.mark.parametrize("change", [{"sha": "c" * 40}, {"repo": {"id": 99}}, {"ref": "different"}])
def test_unrelated_or_superseded_pr(tmp_path, monkeypatch, context, change):
    context["head"].update(change)
    api = Mock(return_value=context)
    monkeypatch.setattr(publisher, "api", api)
    publisher.publish(RUN, tmp_path)
    api.assert_called_once_with("/pulls/42")


@pytest.mark.parametrize("field,value", [("head", "c" * 40), ("quick", True), ("rotate", True),
                                         ("fixture_sha256", "@user"), ("delta", "injection"), ("n", True)])
def test_invalid_artifacts_cannot_post(tmp_path, monkeypatch, context, field, value):
    path = tmp_path / "opt-out.json"
    report = json.loads(path.read_text())
    target = report if field in report else report["groups"]["5"]["hits"]
    target[field] = value
    path.write_text(json.dumps(report))
    api = Mock(return_value=context)
    monkeypatch.setattr(publisher, "api", api)
    with pytest.raises(ValueError):
        publisher.publish(RUN, tmp_path)
    api.assert_called_once_with("/pulls/42")


def test_publisher_uses_default_branch_and_originating_run_only():
    workflow = yaml.load((GITHUB / "workflows/ranking-comment.yml").read_text(), Loader=yaml.BaseLoader)
    assert workflow["permissions"] == {"actions": "read", "contents": "read", "pull-requests": "write"}
    assert list(workflow["on"]) == ["workflow_run"]
    job = workflow["jobs"]["comment"]
    assert "event == 'pull_request'" in job["if"] and "success" in job["if"] and "failure" in job["if"]
    checkout, download, publish = job["steps"]
    assert checkout["with"]["ref"] == "${{ github.sha }}"
    assert checkout["with"]["persist-credentials"] == "false"
    assert download["with"]["run-id"] == "${{ github.event.workflow_run.id }}"
    assert publish["run"] == "python3 -I scripts/ranking_comment.py"


def test_comment_explains_loss_in_opt_out(tmp_path, context):
    path = tmp_path / "opt-out.json"
    report = json.loads(path.read_text())
    report["groups"]["all"]["low"]["adjusted_p"] = .003
    path.write_text(json.dumps(report))
    body = publisher.render(tmp_path, context["base"]["sha"], RUN["head_sha"], RUN["html_url"])
    assert "Significant regression detected" in body
    assert "opt-out · Low hits ↑" not in body
    assert "opt-out · Low hits ↓ +0.10000 (adjusted p=0.00300)" in body
