# Do recommendations depend on the reader?

A book with broad appeal can place highly on everyone's list. This additional
check asks whether an observed choice reaches the first eight more often for
its own reader than for other readers offered **exactly the same 40 books**.
It tests v6 on books only recently observed in public reviews. It does not
measure when a book was published or how often a reader would save it.

## Design

Use [Amazon Books and Kindle Store](reader-model-study.md#reader-partitions-and-evidence)
and the same reader hash split and file checks as the other evaluations.
In each category take readers with 6–48 raw events whose first event in that
category is in 2020 or later. Exclude anyone with 49 or more reviews in either
unfiltered category or the filtered Books release. Reserve anyone with six or
more Kindle events for Kindle. For people with 6–17 Kindle events, also
exclude anyone with 18 or more Books reviews to prevent overlap with the
[ten-review comparison](reader-model-study.md#locked-confirmation-plan).
The earlier five-review study requires pre-2020 history, and the long-history
Kindle study requires over 100 reviews.

For each quarter starting in January 2021, identify books whose first
recorded review in the full category predates the quarter by **at most 180 days**
(measured in milliseconds, excluding the boundary itself). Include the
partial third quarter of 2023. Use the earliest qualifying quarter for each
reader. Keep the last five distinct identifiable books from before its start
and the first qualifying distinct review during the quarter. Break time ties
with a stable hash of the catalog key. No star rating determines eligibility.

Form groups of 40 in reader hash order within each quarter. Skip a reader
whose target duplicates another target or whose addition would put a
previously reviewed book in anyone's pool. Check all identifiable earlier
reviews, including editions, other works with the same timestamp as the
target and reviews earlier in that quarter. Drop incomplete groups. Shuffle
the targets once for each group with seed 7123 and the groups with seed 9187.
Every reader in a group sees the same 40 books in the same initial order.

After ranking and diversification, record whether the target is in its own
reader's first eight. Subtract the proportion of the 39 other lists that
include it. A fixed ranking independent of history always has zero difference,
even when all eight books receive five stars. The difference between v6 and
v5 on this measure separates extra personalization from a change in which
books tend to appear on everybody's list.

## Analysis fixed before opening test results

Use the policy from [the main study](reader-model-study.md#locked-confirmation-plan),
the default local text matcher, no external predictions and all complete test
groups, up to 19,200 readers per category. Evaluate native subjects first,
then with prior subjects withheld. Keep the two catalogs separate. On
development and validation verify integrity, counts, performance and controls.
This is a follow-up after seeing the main study. We will keep those results
separate from this check.

The primary diagnostic is the change in the own-versus-other difference
for **observed four- and five-star books**, per reader including those with
lower ratings. Report paired 95% percentile intervals from 2,000 samples
of whole groups. Check the same contrast for one- and two-star books, the
net difference, the overall rate of recovering the observed book and the
pooled low fraction among recovered books. Also report a shuffled-ratings
control and uniform four-star history. Require a positive lower bound on
the main diagnostic and on its net counterpart in both categories to claim
stronger personalization across these samples. A single rating per reader
does not support within-reader AUC.

The titles and categories can have changed since the review. The other
39 works are future choices by comparable readers. Conflicts and incomplete
groups may disproportionately remove series and popular titles. Restricting
review counts conditions on future activity. The study cannot establish
availability at recommendation time, prospective utility, or how much
readers would like the unjudged books.

## Reproduction

Use the same verified [public file layout](reader-ranking.md) as the
ten-review study. The commands write aggregate reports. No reader ID or
book-level event is exported.

```bash
for category in books kindle
do
  for tags in native sparse
  do
    args=()
    if [ "$tags" = sparse ]; then args+=(--no-read-subjects); fi
    uv run --project engine --locked python engine/scripts/evaluate_reader_model.py \
      "$category" "$AMAZON" --phase test --inventory recent --readers 19200 \
      --controls --bootstrap 2000 "${args[@]}" > "$OUT/$category-$tags.json"
  done
done
```
