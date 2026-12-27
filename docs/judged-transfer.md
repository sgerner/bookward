# Ordering books readers chose

This follow-up separates two effects in the [main comparison](reader-model-results.md).
A model can find more later reviews in a mixed pool without distinguishing
books the reader enjoyed from books they rated poorly. Here **every candidate
has a later rating from that reader**. The engine sees neither the rating nor
the target order.

## Protocol fixed before testing

Use the pinned [Amazon Reviews 2023 files](reader-ranking.md#reproduction),
the existing hash split and the [v6 policy and v5 comparator](reader-model-study.md#locked-confirmation-plan).
Use the default local text matcher and no LLMs, live lookups, private data,
shelf state or year adjustments. No parameter fitting uses these readers.

* Exclude accounts with 49 or more reviews in either release of Books. Use
  accounts with at least 49 raw Kindle events, 25–99 before 2020, at least
  eight from 2020 on and fewer than 24 from 2022 on. These conditions
  exclude participants in earlier short, long, recent and fixed-inventory
  evaluations. The count restrictions condition on later activity.
* Sort reviews by time, breaking ties by a hash of the work key. Resolve
  duplicate works before splitting, keeping the earliest occurrence.
  Require at least 25 identifiable prior works and eight later ones. Use
  all identifiable pre-2020 history. Take the first 24 distinct later
  choices, or all if fewer, and order the pool by key hash. No rating
  determines eligibility.
* Use one paired observation per reader and 2,000 paired bootstrap samples
  with seed 2612. Evaluate development and validation to check the code and
  coverage. Use all **7,327** remaining test histories once. Do not choose
  a new policy from these results. The estimates condition on the reader's
  eventual choices, still available metadata and a retrospective catalog.

The primary diagnostic is **high AUC**, the chance that the scorer puts a
four- or five-star book ahead of a lower-rated book from the same reader.
Average within reader first, counting ties as half a win. Exclude readers
without both classes from that statistic. Require a positive lower bound
on the 95% interval for v6 minus v5 with native subjects to claim improved
discrimination in this group. Separately flag an upper bound below −0.005
or an increase of more than 0.01 low hits in the first three with a positive
lower bound for review. A small or uncertain change is inconclusive.

Also report discrimination for avoiding one- and two-star ratings, for
five-star ratings, for familiar and unfamiliar authors separately, and
within pairs by the same primary author. For the latter, average the
comparisons across all qualifying pairs for each reader. Use raw scores
for discrimination and the first three after diversification for mean
stars and high and low counts. Intervals are individual diagnostics.

Repeat with prior subjects hidden, then compare v6 to controls that
shuffle each reader's history ratings or set them all to four. In both
metadata conditions also compare v6 and v5 with the same simulated catalog
signal. Only Kindle reviewers with fewer than 49 records can supply that
average. Keep their latest pre-2020 vote for each exact item key. Ties
retain the first record. Require five distinct accounts and omit direct
Goodbooks work matches. Apply the existing 4.4-centered adjustment as
in the earlier simulator. The evidence here comes from prior Amazon
reviews. The size of an effect for a live catalog provider remains unknown.

## Reproduction

The [evaluation script](../engine/scripts/evaluate_judged_transfer.py)
checks the public file digests, then reports only aggregates. The study
reused the same parsed histories and prior aggregates across arms. Supply
a directory containing the original compressed releases and a separate
output directory.

```bash
for phase in development validation test
do
  for tags in native sparse
  do
    args=()
    if [ "$tags" = sparse ]; then args+=(--no-read-subjects); fi
    uv run --project engine --locked python engine/scripts/evaluate_judged_transfer.py \
      "$AMAZON" --phase "$phase" "${args[@]}" > "$OUT/ratings-$phase-$tags.json"
  done
done
```
