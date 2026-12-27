# How much can four ratings tell us?

A reader has rated four books. A new release has an author and title
but little else. How much should a match with a book this reader liked
count against other books with better descriptions?

This plan precedes validation scoring. The
[comparison](../engine/scripts/evaluate_short_history.py) uses public
readers and the local exact-word matcher. It tests the same rule in
Books and Kindle. It makes no LLM calls and needs no GPU or new model.

## Three policies

Each reader gets exactly the same books, history, catalog, offline
reference, tie order and diversity pass under all three policies.

1. **v8** uses the [current local policy](sparse-catalog-results.md).
   It discounts the whole personal signal on a short listing if the
   library has fewer than ten usable ratings.
2. **Support only** extends the existing recovery of direct author,
   series, subject and interest points to four ratings. It recovers
   the positive gap between identity confidence and text confidence,
   multiplied by the number of ratings divided by ten. On positive
   points use half that amount. For familiar authors with positive
   points also multiply by one minus the number of ratings divided
   by 100. Keep text discounting for the neighborhood and source
   weight.
3. **Confirmation** uses support only plus the following adjustment.
   Assign +1 to a prior work rated at least 3.5 stars, −2 to a work
   rated at most 2.5 and zero otherwise. Weight these signs by the
   existing nonnegative exact-word cosine similarity. Divide the sum
   by one plus the sum of the similarities, including neutral matches.
   Multiply by four. Add 1.5 if this author has a like and subtract
   1.5 for a dislike. Both can apply. Clip this addition to ±5 points
   and multiply by identity confidence. Use full strength at four to
   six ratings, then 75%, 50% and 25% at seven, eight and nine.

Count distinct rated works after removing the candidate in a historical
lookup. Missing identity confidence supplies no extra support. Leave
exact community work matches alone. The comparison holds the algorithm
fixed outside these short histories. It excludes publication year,
which needs at least 24 usable rows, and provider rating averages.
The semantic comparison has its own [plan](semantic-transfer.md).

Any adoption requires the full community reference, reader model,
Open Library catalog and Seattle supplement. In development, forcing
confirmation with those references disabled lifted recovery but reduced
avoid-low AUC by about 0.009 in Books and 0.013 in Kindle. The rating
of the forced first choice fell by about 0.007 stars in each. Leave
reference opt-outs and partially loaded installations on their existing
local policy.

Development explored history length, author, title, subject and word
overlap, and the contribution of confidence alone. Extra title points
and broad familiar-author boosts had uneven effects on discrimination
and unfamiliar-author recovery. We excluded the three-rating case
after seeing small gains and some discrimination losses on development
and in the [prior sparse-catalog study](sparse-catalog-study.md).
All those observations are exploratory.

## Reader and book selection

Use the [pinned public data and reader hash partitions](reader-ranking.md#data-splits-and-limits).
Amazon Reviews 2023 accounts must have a review before 2020. Exclude
anyone with at least five before 2020 and at least one from 2020 on.
Also exclude accounts with 49 or more records in filtered Books or
five or more in the other unfiltered category. These rules reserve
earlier study populations and separate Books and Kindle. Order reviews
by timestamp and break ties by the hashed work key. Retain the first
instance of each identifiable work before splitting.

* **Primary.** Start with seven to nine raw reviews in the unfiltered
  category and require at least seven distinct works. Use the final
  three as judgments. The history therefore has four to six works.
* **Independent extension.** Start with 10–17 reviews, retaining 10–12
  distinct works. Require the fifth and fourth works from the end to
  share a UTC day. This disqualifies the reader from the earlier
  four-target semantic study. Use the final three judgments, leaving
  seven to nine prior works.
* **Repeat-reader check.** Use the other 10–12-work readers whose
  five-from-last and four-from-last works fall on different UTC days.
  Some could have been scored in the semantic study. Keep this check
  separate from the independent samples.

Require a strict UTC-day boundary before the final three works for
every Amazon reader. Sort readers by first judgment time and reader
hash. Form groups of 16 in order. Skip the next reader if any of
their works overlaps a target already in the group, or any of their
targets overlaps a prior history. Drop the incomplete final group.
Everyone in the group sees the same 48 distinct targets in hashed
key order. Include every complete group. Development can cap the
number of eligible raw accounts before the metadata join.

**Book-Crossing** is an external check after validation. Use separate
groups with 7–9 and 10–17 explicit votes, excluding all earlier
samples with 18 or more. Ignore implicit feedback. Halve each score,
shuffle by the existing reader-specific hash, and take at most the
first twelve distinct works. Require at least seven and ten distinct
works respectively. Use the same grouping and final three judgments.
There are no dates, subjects or descriptions. This checks preference
transfer without a chronology claim.

## Controls and outcomes

For each primary population use the same 192 complete groups sampled
without replacement with seed 2712. Run each change separately.

* Hide history subjects and set identity confidence to 0.85.
* Hide descriptions for the existing deterministic half-sample of
  work keys.
* Replace the primary confidence of 1.0 with 0, 0.8, 0.85 or 1.0
  according to the first SHA-256 byte of `identity-v1:` and the work
  key modulo four. The four levels are illustrative.
* Disable the community reference, reader model and library catalogs
  but force the candidate policy on to measure the risk outside the
  proposed deployment. This comparison is diagnostic.
* Shuffle the ratings within each history using the existing seeded
  permutation. Report how much confirmation adds over support alone
  with the original ratings minus the same contrast after shuffling.
  This last comparison is diagnostic.

Count high (at least four stars) and low (at most two stars) judgments
in the first eight after diversification. The other 45 works are
unjudged. Net recovery is high minus low. Also count highs by unfamiliar
authors both on the ordinary page and with the unfamiliar-author
filter. For personal recovery subtract the fraction of the other
15 readers whose pages included each of this reader's high targets.
A page identical for everyone has zero personal recovery.

Among the three actually rated works, measure high AUC and avoid-low
AUC on readers with both classes, counting tied scores as half. For
avoid-low the positive class starts at 2.5 stars. Also measure the
rating of the first choice if restricted to the three judged books.
This is a forced choice. Fractions on the regular page divide total
observed highs or lows by all observed ratings on those pages.

Use paired 95% percentile intervals from 2,000 bootstrap draws of whole
groups within each population. Require at least 1,980 valid draws per
decision metric. Report all three pairwise comparisons. For the
additional high hits from confirmation over support alone, also report
the equally weighted mean across Books and Kindle and the Kindle minus
Books difference. Use the sampling variance of each catalog's group
means, divided by its group count. Sum the two variances for the
difference and divide that sum by four for the mean. Use normal 95%
intervals for these two cross-catalog comparisons.

## Decision fixed before opening validation

Require all primary checks in **both** catalogs, first on validation
and then independently on test. Changes below compare confirmation to
v8 unless stated otherwise. Bounds are the ends of the 95% intervals.

* Use at least 350 complete groups, 800 readers with high AUC and
  250 with avoid-low AUC.
* Require at least 0.01 additional high hits per page. Require positive
  lower bounds for high, net, personal and both unfamiliar-author high
  counts.
* Against support alone require the lower bound for additional high
  hits above −0.005 in each catalog and above +0.0025 for the equal
  mean. A gain in one category cannot excuse a material loss in the
  other.
* Allow at most one additional low hit per ten extra highs and require
  the upper bound for the low increase below 0.007. For judged fractions
  require the high lower bound above −0.007 and low upper bound below
  0.004.
* Require high AUC change at least −0.0025, its lower bound above
  −0.010, and the avoid-low lower bound above −0.017. Require a change
  of at least −0.005 stars for the first judged choice with lower
  bound above −0.02.

For safety comparisons require the lower bounds above −0.01 for high
hits, −0.015 for both unfamiliar-author counts, −0.025 stars for the
first judged choice, −0.02 for high AUC and −0.03 for avoid-low AUC.
The upper bounds for low hits and the judged low fraction must be
below 0.012 and 0.008. Require at least 80 groups in each external
or repeat-reader sample and at least 150 and 60 readers for the two
AUCs in each safety check. Apply these limits to the sparse, masked
and mixed-confidence controls.

The independent extension uses the same safety limits with a minimum
of 16 groups and 30 and 10 readers for the two AUCs. Require positive
lower bounds on both high hits and personal recovery. The repeat-reader
check also needs at least 0.01 extra high hits, positive lower bounds
on high hits and personal recovery, a positive unfamiliar-author hit
change and high AUC change at least −0.005.

Stop if the primary populations or their controls fail validation.
Failure on either extension comparison caps the range at six and keeps
the extension test closed. A failure on test blocks adoption for the
corresponding range. Never switch to a different formula on test.
The intervals do not account for multiple outcomes or the same work
appearing in multiple groups. Future choices determine this retrospective
inventory. Catalog descriptions and references can postdate those
choices. These results cannot establish availability at impression time
or a change in live saves, ratings or precision.
## Reproduce the decision

Use the locked study revision for both phases. Set `AMAZON` and
`BOOKCROSSING` to the [release directories](reader-ranking.md#reproduction)
and `OUT` to an empty directory for aggregate reports. Use Bash. The
runner verifies the datasets. Each report records digests of the code,
protocol and public references and the relevant package versions.

```bash
set -euo pipefail
short_study() {
  UV_PYTHON=3.12 uv run --project engine --locked python \
    engine/scripts/evaluate_short_history.py "$@"
}
for population in books kindle
do
  for suite in initial extension reused
  do
    short_study "$AMAZON" --phase validation --population "$population" \
      --suite "$suite" > "$OUT/validation-$population-$suite.json"
  done
done
validation=("$OUT"/validation-*.json)
short_study --decide --validation "${validation[@]}" > "$OUT/eligibility.json"
limit=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["test_through"])' < "$OUT/eligibility.json")
for population in books kindle crossing
do
  directory=$AMAZON
  if [[ $population == crossing ]]; then directory=$BOOKCROSSING; fi
  for suite in initial extension reused
  do
    if [[ $limit == 6 && $suite != initial ]]; then continue; fi
    if [[ $population == crossing && $suite == reused ]]; then continue; fi
    short_study "$directory" --phase test --population "$population" --suite "$suite" \
      --validation "${validation[@]}" > "$OUT/test-$population-$suite.json"
  done
done
short_study --decide --validation "${validation[@]}" --test "$OUT"/test-*.json
```

The validation-only decision prints the maximum range to test. Each
test run verifies that decision again before loading reviews. A failed
primary gate exits with an error. Check individual reports for the
failed conditions.
