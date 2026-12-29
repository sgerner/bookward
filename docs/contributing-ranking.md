# Contributing to Bookward ranking

**Start with one reader outcome.** For example, can readers with five
ratings discover more books they will rate four or five stars by unfamiliar
authors, without seeing more one- or two-star books?

## 1. Compare your branch with main

Use Python 3.12, Git and the repository's pinned uv version. Run in the
repository root. The command runs code from both revisions, so use trusted
revisions and an isolated checkout without credentials.

```bash
git fetch origin main
BASE=$(git rev-parse origin/main)
uv sync --project engine --extra dev --locked
bench() { uv run --project engine --locked python engine/scripts/benchmark_ranking.py --base "$BASE" "$@"; }
bench --quick --markdown
```

The quick run uses 12 readers and checks wiring only. On an unchanged
ranker every change and interval should be zero. Change one thing, write a
regression test, commit it, then run the full comparison in the same shell.

```bash
OUT=$(mktemp -d)
bench --markdown > "$OUT/default.md"
bench --no-reference --markdown > "$OUT/opt-out.md"
bench --rotate --markdown > "$OUT/rotated.md"
cat "$OUT/default.md"
```

Omit `--markdown` for aggregate JSON. Save reports outside the checkout.
The script extracts the base engine to a temporary directory, runs each
engine in a separate interpreter and uses the same working-tree evaluator,
fixture and dependencies for both. It scores the working tree, including
uncommitted edits. Attach clean runs with `dirty=False` and both commit IDs.
If main moved, merge it into your branch and rerun against the new base.
For a historical comparison, replace `BASE` with the recorded base SHA and
check out the recorded head. A shallow clone needs both commits locally.

## Automatic PR comparison

For a PR into `main`, [Ranking benchmark](../.github/workflows/ranking-benchmark.yml)
runs the three full comparisons above when the diff touches a listed
ranking input, public fixture, evaluator or benchmark workflow. Web-only,
documentation-only and unrelated engine changes skip the job. The filter
uses the whole PR diff, so a follow-up documentation commit on a ranking
PR still refreshes the comparison. When adding an input in a new module,
check the path list and its [coverage test](../engine/tests/test_ranking_benchmark_workflow.py).
Run locally if the change falls outside this list. Keep this path-filtered
check optional in branch protection.

After all reports finish, even on a significant regression, GitHub Actions
posts or updates one **Discover
ranking** comment. Check the base and PR commits at the top before using
it. Expand the tables for all three history lengths and the opt-out and
rotation controls. Aggregate JSON is available for seven days in the
`ranking-panel` artifact linked from the run. If a run stops before upload or is
cancelled, a previous comment can still describe an older commit.
Inspect the Actions logs and rerun on the current code.

The comparison runs with read-only repository access. A separate
[comment workflow](../.github/workflows/ranking-comment.yml) runs trusted
code from the default branch and formats numeric fields from the report.
The report is produced by the PR and can change with the evaluator.
Review those changes and reproduce surprising results before adopting a
new default. A green check means no significant loss was detected on this
panel. Small losses can go undetected. Use the adoption criteria below
before claiming an improvement.

### When the benchmark fails

The check fails if **any** of these outcomes gets significantly worse
across the full reader panel, with community references either on or off.

| Outcome | Worse means |
| --- | --- |
| Four- or five-star books in the first eight | Fewer |
| One- or two-star books in the first eight | More |
| Four- or five-star books by unfamiliar authors in the first eight | Fewer |
| High-rating AUC | Lower |
| Low-rating avoidance AUC | Lower |

We compare the same readers on both revisions. Under the null we assume
the labels “base” and “PR” can be swapped independently within each reader.
We count how often 19,999 random permutations (seed 2612) produce at
least as much average harm as observed. We include the observed assignment
in both the count and denominator, then multiply the one-sided p-value by
ten (Bonferroni, five outcomes across two settings, capped at one).
An **adjusted p-value ≤ 0.05** fails the check. Improvements and ties pass.

The local command prints the report before exiting with code 3 on a
regression. In a shell with `set -e`, run each comparison separately.
The 95% bootstrap intervals describe uncertainty for individual metrics.
They do not determine the check. History-length breakdowns, judged
coverage, quick runs and rotated histories are diagnostic only.

If the check fails, reproduce the reported commits, inspect the affected
history lengths and isolate the change that hurt readers. Include the
result in your PR. Repeatedly tuning on this public panel can overfit it.
The correction covers one comparison of two revisions.

## 2. Know what you are changing

| Change | Where to start | Additional evidence |
| --- | --- | --- |
| Profile, rating response, book score | [Read profile](../engine/afterword_engine/read_profile.py), [ranker](../engine/afterword_engine/ranking.py), [serving flags](../engine/afterword_engine/scoring.py) | Full panel, opt-out and rotated ratings |
| Diversity and first page | [Slate](../engine/afterword_engine/discovery_slate.py) | Check duplicate authors, series, score loss and [served decisions](recommendation-decision-evidence.md) |
| Retrieval and Find Similar | [Similarity](../engine/afterword_engine/similar_books.py) | [Retrieval protocol](semantic-retrieval.md), reciprocal rank, empty results and low hits by model |
| Source coverage, filtering or eligibility | [Filters](../engine/afterword_engine/recommendation_filters.py) | Measure reachable targets before ranking and rejections after filters |
| Feedback, LLMs or prompts | [Experiments](recommendation-experiments.md), [prompt evaluation](reader-prompt-evaluation.md) | As-shown evidence, abstentions, cache misses, latency and cost per reader |

The bundled benchmark covers **local exact-word Discover scores and the
diversified first eight**. It holds inventory fixed and omits live source
selection, publication era, personal feedback, LLMs, exploration and
pagination. A zero change can mean your path never ran. Show a test that
exercises it. If you add a serving flag, make sure the evaluator invokes
the intended policy in each arm. Review evaluator changes separately from
the ranking experiment. Old engines with incompatible APIs or dependencies
need their own pinned reproduction environment.

## 3. Read the report

The [checked-in panel](../benchmarks/ranking/README.md) has 128 readers
at each of 5, 25 and 100 prior ratings. Each sees the same 120 candidates
in both arms. Only 24 have target ratings. Unknown books count as neither
good nor bad. The first four measures are mean counts per reader in the
first eight after diversification. The AUCs use **raw scores** on all
judged candidates, with half credit for ties.

| Metric | Better | Question |
| --- | --- | --- |
| `hits` | Higher | How many four- or five-star books reach the page? |
| `low` | Lower | How many one- or two-star books reach it? |
| `new_author_hits` | Higher | How many high hits have no author match in this history? |
| `judged` | Context | How many picks have any target rating? |
| `auc` | Higher | Does a four- or five-star book outrank a one- to three-star book? |
| `avoid_low_auc` | Higher | Does a three- to five-star book outrank a one- or two-star book? |

`delta` is head minus base. Each interval resamples paired readers
2,000 times with a fixed seed. AUC excludes readers lacking either class.
Report its own support. The combined row weights all readers equally
among those supporting each metric. It is a balanced experiment, not an
estimate of Bookward's user mix. Intervals omit uncertainty from shared
titles, repeated experiments and tuning.

For example, at `13a8ac24` with references on, the default panel averaged
2.99740 high hits, 0.06510 low hits and 1.71354 unfamiliar-author high
hits per reader. High AUC was 0.68811 across 363 readers and low-avoidance
AUC was 0.72192 across 254. These numbers help verify setup. Compare
against your actual base for each PR.

* **Check all three lengths.** A larger average can hide a regression in a
  short history. Report the intended group and other groups separately.
* **Check the tradeoff.** A gain of 0.05 high hits means five more per
  100 pages. If low hits rise by 0.03, that also costs three more poor
  matches. More judged books alone may reflect popularity or exposure.
* **Check attribution.** Opt-out disables the four community references.
  Rotation moves each reader's history ratings one position while retaining
  titles and target labels. Compare head-minus-base effects across runs.
  Similar gains after rotation weaken a claim about individual star values.
  They may still support better retrieval of books a reader would choose.

## 4. Decide whether the evidence supports a change

Before examining outcomes, write down the population, primary metric,
smallest worthwhile gain, safety limits and stopping rule. Use development
data for tuning. Freeze one challenger and the evaluator before validation.
The shared panel is public and reused. A successful command means the
comparison ran. It never grants automatic approval.

An example plan might require at least +0.04 high hits per reader with
a positive lower bound, at most +0.01 low hits at the upper bound and no
drop in unfamiliar-author hits. Set limits suited to the feature before
looking. For that plan, +0.06 [−0.01, +0.12] is inconclusive. +0.06
[+0.02, +0.10] with a +0.03 upper bound on extra lows fails safety.
Do not move a threshold after seeing results.

For a default change, confirm on independent readers or a prospective
as-shown experiment. Split readers before fitting anything. Deduplicate
editions across history and targets, respect strict day cutoffs where
dates exist, and keep target labels out of features and tie order.
Use the same candidate pool and eligibility rules across arms. Resample
whole groups when readers share a constructed inventory. Stop on failed
validation. Record reused populations and leave unused tests closed.
If evidence is insufficient, keep the existing default and report the
negative or uncertain result. See [short histories](dual-format-results.md)
and [longer histories](mature-study-results.md) for worked decisions.

### Where to get more data

* The [fixture recipe](../benchmarks/ranking/README.md) includes exact
  downloads, hashes, selection and license. The [runtime references](../engine/afterword_engine/reference/NOTICE.md)
  already ship in Git. They are model inputs, not evaluation labels.
* [Full reproduction](reader-ranking.md#reproduction) lists Goodbooks,
  Amazon Books and Kindle, Book-Crossing, required filenames and commands.
  Use those studies for their stated tasks and revisions. Their published
  partitions have already informed decisions. Check usage terms before
  downloading or redistributing. Keep raw releases outside Git.
* For live feedback, use [decision replay](recommendation-decision-evidence.md)
  or [historical ratings](recommendation-historical-replay.md) locally.
  Preserve as-shown metadata, report coverage and selection bias, and
  never treat an unclicked book as a rejection. Share aggregate results
  only. Never upload personal exports, database files or prompts.

## 5. Make the PR reviewable

Add tests for the behavior and fallbacks. Check exclusion of the book
being scored, duplicate editions, missing metadata and community opt-out.
If serving scores change, review the policy version, freshness and rescore
paths in [scoring evidence](../engine/afterword_engine/scoring_evidence.py)
and [decision evidence](../engine/afterword_engine/decision_evidence.py).
Test replay of both old and new snapshots. Run the
[repository checks](agent-verification.md) before submitting.

```bash
uv run --project engine --locked pytest -q engine/tests/test_benchmark_ranking.py \
  engine/tests/test_ranking.py engine/tests/test_discovery_slate.py engine/tests/test_scoring_evidence.py
```

Copy this into the PR and attach the aggregate tables. For a bug fix,
include a failing example and the expected invariant. Distinguish a
correctness fix from a measured quality gain.

```markdown
### Ranking evidence
- Reader problem, intended population and changed code path
- Base and head SHAs, fixture hash, backend, reference settings and commands
- Primary metric, minimum effect and safety limits chosen before evaluation
- Paired results with intervals and support, overall and by history size
- Opt-out and rotation results, regressions and missing coverage
- Independent confirmation or why the feature stays experimental
- Runtime, memory, provider cost and privacy implications
- Tests, replay compatibility, rollout and rollback
- Recommendation to adopt, retain the default or collect more evidence
```
