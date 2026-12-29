"""Publish fixed-format numbers from the unprivileged ranking workflow."""

import json
import math
import os
from pathlib import Path
import re
import subprocess

MARKER = "<!-- bookward-ranking-panel -->"
METRICS = {
    "hits": "High hits ↑",
    "low": "Low hits ↓",
    "new_author_hits": "Unfamiliar-author high hits ↑",
    "judged": "Judged picks",
    "auc": "High-rating AUC ↑",
    "avoid_low_auc": "Low-avoidance AUC ↑",
}
MODES = {"default": (True, False), "opt-out": (False, False), "rotated": (True, True)}


def read(folder, name):
    path = folder / name
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 65536:
        raise ValueError("Invalid report file")
    return json.loads(path.read_text())


def table(groups, histories):
    rows = ["| History | Measure | Readers | Base | PR | Change | Paired 95% interval |",
            "|---|---|---:|---:|---:|---:|---:|"]
    for history in histories:
        size = 384 if history == "all" else 128
        for key, label in METRICS.items():
            m = groups[history][key]
            n = m["n"]
            limit = 1 if key.endswith("auc") else 8
            if type(n) is not int or not 0 < n <= size or (limit == 8 and n != size):
                raise ValueError("Invalid reader count")
            base, head, delta = m["base"], m["head"], m["delta"]
            lo, hi = m["ci95"]
            if not all(type(x) in (int, float) and math.isfinite(x) and abs(x) <= limit
                       for x in (base, head, delta, lo, hi)):
                raise ValueError("Invalid measurement")
            if min(base, head) < 0 or lo > hi or abs(head - base - delta) > 1e-8:
                raise ValueError("Inconsistent measurement")
            rows.append(f"| {history} | {label} | {n} | {base:.5f} | {head:.5f} | "
                        f"{delta:+.5f} | [{lo:+.5f}, {hi:+.5f}] |")
    return "\n".join(rows)


def render(folder, base, head, url):
    lines = [MARKER, "### Discover ranking · 384 readers",
             f"Base `{base[:8]}` → PR `{head[:8]}` · [Benchmark run]({url})",
             "Mean counts in the first eight and raw-score AUC. Changes are PR minus base. "
             "Arrows show the preferred direction. Unrated books are unjudged."]
    failures = []
    digest = None
    for mode, (references, rotate) in MODES.items():
        report = read(folder, mode + ".json")
        if (report["base"] != base or report["head"] != head or report["dirty"] is not False
                or report["quick"] is not False or report["rotate"] is not rotate
                or report["references"] is not references):
            raise ValueError("Unexpected benchmark revision or mode")
        digest = digest or report["fixture_sha256"]
        if not re.fullmatch("[0-9a-f]{64}", digest) or report["fixture_sha256"] != digest:
            raise ValueError("Invalid or inconsistent fixture")
        if mode != "rotated":
            for key, label in METRICS.items():
                if key == "judged":
                    continue
                metric = report["groups"]["all"][key]
                p = metric["adjusted_p"]
                if type(p) not in (float, int) or not 0 < p <= 1:
                    raise ValueError("Invalid adjusted probability")
                if p <= .05:
                    failures.append(f"- {mode} · {label} {metric['delta']:+.5f} (adjusted p={p:.5f})")
        if mode == "default":
            lines.append(table(report["groups"], ["all"]))
        title = {"default": "Default by history length", "opt-out": "Community references disabled",
                 "rotated": "History ratings rotated"}[mode]
        histories = ["5", "25", "100"] if mode == "default" else ["all", "5", "25", "100"]
        lines.extend([f"<details><summary>{title}</summary>", table(report["groups"], histories), "</details>"])
    summary = ("**Significant regression detected**\n\n" + "\n".join(failures)
               if failures else "**No significant regression detected** across the ten quality checks.")
    lines.insert(3, summary)
    lines.append(f"Goodbooks panel `{digest[:12]}`. PR-generated regression evidence only. "
                 "[How to interpret results](https://github.com/"
                 + os.environ["GITHUB_REPOSITORY"] + "/blob/main/docs/contributing-ranking.md)")
    return "\n\n".join(lines)


def api(path, method="GET", body=None):
    args = ["gh", "api", "repos/" + os.environ["GITHUB_REPOSITORY"] + path, "-X", method]
    if body is not None:
        args.extend(["--input", "-"])
    return json.loads(subprocess.check_output(args, input=json.dumps({"body": body}).encode() if body else None))


def publish(run, folder):
    number = read(folder, "number")
    if type(number) is not int or number <= 0:
        raise ValueError("Invalid pull request")
    # The PR number is a hint only. Bind it to GitHub's run, including for forks.
    pr = api(f"/pulls/{number}")
    head = pr["head"]
    if (pr["state"] != "open" or pr["base"]["ref"] != "main" or not head["repo"]
            or head["sha"] != run["head_sha"] or head["ref"] != run["head_branch"]
            or head["repo"]["id"] != run["head_repository"]["id"]):
        print("Skipping closed, unrelated or superseded pull request")
        return
    body = render(folder, pr["base"]["sha"], head["sha"], run["html_url"])
    path = f"/issues/{number}/comments"
    page = 1
    while True:
        comments = api(f"{path}?per_page=100&page={page}")
        for item in comments:
            if item["user"]["login"] == "github-actions[bot]" and item["body"].startswith(MARKER):
                api(f"/issues/comments/{item['id']}", "PATCH", body)
                return
        if len(comments) < 100:
            break
        page += 1
    api(path, "POST", body)


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    publish(event["workflow_run"], Path(os.environ["RUNNER_TEMP"]) / "panel")
