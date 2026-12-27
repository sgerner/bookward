# Does a short description weaken independent rating evidence?

See the [held-out results and deployment scope](sparse-catalog-results.md).

A reader can rate several books by one author even if the next book's
listing has no synopsis. V7 discounts the reader's author preference in
that case, along with the text match. This study tests whether recovering
some of that preference helps the reader find books they will like.

## Comparison fixed before validation

Compare the [v7 local scorer](topic-transfer.md) with one challenger.
Keep the same four public references, exact-word matcher, input books,
embeddings, tie order and variety rules. Disable LLMs and publication-era
adjustments. Use all available history for the reader. No production
ratings or outcomes went into the selection.

V7 defines text confidence as 45% identity confidence, 40% normalized
synopsis length (full at 400 characters) and 15% subject count (full at
four). It pulls the score toward 50. Direct community work estimates
already have their own handling. Leave that path unchanged.

For books without a direct work estimate, use the following rule on
**only the combined author, series, subject, title and reader interest
points**, before the final score cap.

1. Compute the positive part of identity confidence minus text confidence.
   A missing or weaker identity contributes nothing extra.
2. Scale that difference by the number of available ratings divided by
   ten, up to one. Count ratings after any candidate identity exclusions.
3. For positive evidence, halve the recovery. If the author is familiar,
   multiply it again by one minus history size divided by 100, with a
   floor of one half. The existing neighborhood score also rewards
   familiar authors. Keep the stronger warning for negative evidence.
4. Add this recovery to text confidence for these points and their
   explanation thresholds. Leave text similarity, source weights, catalog
   priors and the displayed metadata confidence unchanged.

Development explored full and partial recovery, caps, recovery for
individual features and smaller boosts for familiar authors. Full recovery
found more high ratings but could displace discoveries by unfamiliar
authors, especially on longer histories. Gains even with shuffled stars
suggest that the reader's choice of books matters. The primary test
measures recovery of highly rated choices. A separate check measures
preference among the books each reader rated.

## Readers and inventory

Use the [pinned releases](reader-ranking.md#reproduction). Verify the file
digests before extracting events. As a separate check, the 5-core Books,
unfiltered Books and Kindle files have respectively 776,370, 10,297,355
and 5,646,991 consecutive account groups. In each file the number of
distinct account keys matched the number of groups. Use the existing
hash partitions. Validation and test exclude previously eligible study
accounts using raw counts, before any catalog match.

* **Books and Kindle.** Use 18–48 raw reviews, with fewer than 49 in
  either Books release. Reserve readers with six or more Kindle reviews
  for Kindle. Require at least one event before 2020 and exclude the
  combination of ten or more earlier and eight or more later reviews.
  This excludes the [earlier review windows](reader-model-study.md) and
  the [recent-reader study](recent-discovery.md). After matching, require
  18 distinct works. Split at half the history rounded down or ten works,
  whichever is larger.
* **Long Kindle histories.** Require 49 or more raw Kindle reviews,
  fewer than 49 in both Books releases, and exclude every potential
  earlier participant. Exclude 25 or more before 2022 with 24 or more
  from 2022 onward, or 25 or more before 2020 with eight or more from
  2020 onward. Also exclude earlier and recent readers under the
  [topic protocol](topic-transfer.md#reader-and-inventory-splits). Use
  all but the last 24 distinct works as history, with a minimum of 25.
* **Cold Books and Kindle.** Require exactly five reviews in the category,
  fewer than six in either Books release and, for Books readers, fewer
  than five in Kindle. Require five distinct keys and strictly different
  UTC days for reviews three through five. Keep up to 30,000 by reader
  hash before matching. Require five identifiable distinct works. Use
  three earlier works and two targets.
* **Book-Crossing.** Reserve this external check for test only. Take
  18–48 explicit votes, excluding the previously used readers with 49
  or more. Ignore implicit votes. Use the existing title-and-author
  matches, half the ten-point rating and per-reader key shuffle. Split
  as for Books and Kindle. No dates, descriptions or subject labels are
  present. This measures held-out preference, with no temporal claim.

Order Amazon reviews by timestamp and hashed work key. Keep the earliest
occurrence of each distinct identifiable work. If the primary or long
split divides a UTC day, move the entire day into history. Require at
least eight later choices. Keep all of them, at most 24. Sort readers by
first target date then reader hash (hash order alone for Book-Crossing).
Use complete groups of 16. For each reader add 32 unjudged works sampled
from the group's later choices after excluding known and duplicate
identities. Break score ties by hashed work key.

Cold groups give each of 20 readers the **same 40 books**. Skip a reader
if a target collides with a prior member's history or targets, or an
earlier work collides with a prior member's target. Check identities
again on the final history and pool for every trial.

## Measures and decision

Count high (four or five stars) and low (two or less) in the first eight
after variety swaps. Unknowns count toward neither. Net subtracts low
from high. Report high hits by unfamiliar authors and after restricting
the input to unfamiliar authors and rerunning the variety rules. Also
report the high and low fractions of all judged positions. Measure
within-reader high AUC and avoid-low AUC from scores among known ratings,
giving ties half credit and requiring both classes. Separately rerank
only observed choices and report the first three (one for cold readers).

Take 2,000 paired bootstrap samples of whole inventory groups, including
readers with missing AUC in the resampling and excluding them from that
metric's denominator. Use individual 95% intervals. Check Books and
Kindle separately in validation and then once in test. Keep the rule
fixed. Both main comparisons must pass each criterion.

| Test on challenger minus v7 | Requirement on each primary sample |
| --- | --- |
| Recovery | At least 0.04 additional high hits per eight and positive lower limits on high and net |
| Unfamiliar authors | Positive lower limits for both high counts by unfamiliar authors |
| Low ratings | Upper limit below +0.012 per eight and fewer than one extra low for every ten additional high |
| Judged positions | High fraction lower limit above −0.0035 and low fraction upper limit below +0.0025 |
| Preference | Lower limits above −0.004 for both high and avoid-low AUC |

Use all complete groups for the native samples. For Books and Kindle
also take up to 256 whole groups by fixed random seed 2741. Compare
the same scoring policies when hiding each work's synopsis with 50%
probability by a separate stable hash, rebuilding its inputs for both
arms. Repeat with history subjects hidden and identity confidence 0.85
for all candidates, then separately with all public references disabled.
The ordinary conditions use identity confidence 1. Repeat with stars
shuffled within each history as a diagnostic. Reuse the same subsample
for each comparison. For each cold group add a diagnostic with only the
last prior rating and the same inventory.

The masked, sparse, reference-off, long, cold and external comparisons
can veto promotion. Hold if the interval is wholly adverse and the
point loss exceeds 0.01 high per eight, 0.03 high by unfamiliar authors
on the ordinary mixed page, or 0.01 in either AUC. The separate page
restricted to unfamiliar authors has a gate only on the primary samples.
Also hold if low increases by over 0.01 and
both low count and low fraction have positive lower limits. Require 200
complete groups and 500 readers with each AUC defined on each primary
sample, 50 groups and 50 such readers per safety comparison, and at
least 1,980 usable draws for each required bound. Insufficient support
cannot pass. Never promote on a diagnostic.

## Reproduction and limitations

Run from `2afa33f8` for Amazon and `e7b4e5f1` for Book-Crossing.
The first Book-Crossing invocation stopped before scoring because its
loader omitted the catalog from the return value. The repair returns
the catalog alongside the same trials and counts. It changes no reader,
pool, score or decision rule. Replace the group
with `kindle`, `long`, `cold-books` or `cold-kindle`. Repeat with phase
`test` only after validation passes. Use the Book-Crossing directory for
`--group crossing --phase test`.

```bash
PYTHONHASHSEED=0 uv run --project engine --locked python \
  engine/scripts/evaluate_catalog_confidence.py "$AMAZON" \
  --group books --phase validation --condition native --bootstrap 2000
```

For the primary controls use `--max-blocks 256` and each of `masked`,
`sparse`, `no-reference` and `shuffled`. For the one-rating cold check
use `--condition single`. The script outputs aggregates and the decision
for that comparison. A development result is exploratory.

These inventories are retrospective. Reviews may occur after reading.
Later catalog metadata and lists can contain information unavailable
at the decision time. Eligibility conditions on later activity, and most
observed reviews are positive. A missing review says nothing about
enjoyment. The same title can recur in different groups. Intervals do
not account for that dependence or multiple comparisons. A result here
does not establish the effect on a live feed or on semantic embeddings.

## Validation and proposed rollout

This section records a deployment decision after validation and before
examining any test result. The registered challenger, including its
one- and three-rating comparisons, stays fixed. Every safety comparison
still has veto power.

All required comparisons passed validation. Both primary samples gained
high and low hits. Among judged books the high and avoid-low AUC changes
were small and their intervals included zero.

| Earlier ratings | Catalog | Readers | Extra high in first eight | Extra low | Extra high by unfamiliar authors |
| --- | --- | ---: | ---: | ---: | ---: |
| At least 10 | Books | 6,912 | 518 | 29 | 353 |
| At least 10 | Kindle | 17,120 | 2,391 | 78 | 756 |
| At least 25, long group | Kindle | 2,160 | 260 | 3 | −25 |
| Three | Books | 10,800 | 45 | 2 | 36 |
| Three | Kindle | 20,180 | 163 | 6 | 122 |

For Books with three earlier ratings, high AUC fell by 0.00386
[−0.00675, −0.00105] and avoid-low AUC by 0.00451 [−0.00869, −0.00061].
Both losses were within the safety threshold, but the discovery gain
was only 0.00417 high per page. The study has no direct comparison at
four to nine earlier ratings.

If the test passes, use the change only in the local exact-word scorer
when **at least ten distinct usable ratings remain** after excluding the
candidate. That is the minimum for both primary samples. Keep v7 behavior
for shorter histories. This restriction leaves the evaluated primary,
long and external comparisons intact. The cold results measure what
would have happened had the change been extended to shorter histories.

## Does the change depend on who is reading?

An additional diagnostic, specified after validation, holds each
reader's inventory, ordering of tied inputs and target reviews fixed.
Run with `--condition history-controls --max-blocks 256` for each
primary Amazon group and phase. Take the same 256 blocks as the other
controls, then look for a nonzero cyclic shift of the 16 histories in
each block. Try the 15 shifts in pseudorandom order with seed 2741.
Every borrowed history must end on a UTC day before the reader's first
target. Reject shifts that place an earlier book, including a matching
edition, into that reader's pool. Skip blocks without a compatible shift.
Each history in a retained group appears once in each condition.

Subtract each result with another reader's history from the corresponding
result with the correct history. Repeat with the correct books and
shuffled earlier stars on those retained groups. Report how the difference
changes from v7 to the challenger using 2,000 paired draws of whole blocks.
A history-independent change in hit count contributes zero to the first
comparison. The second asks how much the star assignments contribute
beyond knowing which books someone read. Neither control can promote a
policy. These are the same readers as in the primary comparisons.
