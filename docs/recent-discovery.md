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

## Results on the new test groups

Personalization improved on both samples, including after subtracting
observed low ratings. With history subjects available, the gap between
the reader's own list and the other 39 lists grew by **1.94 percentage
points for Books and 11.63 for Kindle**. With those subjects withheld
the gains were 2.88 and 1.68 points. The same readers appear in each
pair of rows. Do not count them twice.

In each table a unit is one observed hit per reader. High means four or
five stars and low means one or two. “Own high” is the fraction of all
readers whose target both earned a high rating and reached their own first
eight. “Other high” weights the same target by its frequency on the other
39 lists. The gap subtracts other from own. Sparse hides subjects from
the five prior reviews. Changes subtract v5 from v6 and brackets give
paired 95% intervals.

| Category | Readers (groups) | v6 own high | v6 other high | High gap, v5 → v6 | Δ gap [95% interval] |
| --- | ---: | ---: | ---: | ---: | ---: |
| Books | 2,040 (51) | 0.5235 | 0.1673 | 0.3368 → 0.3562 | +0.0194 [+0.0101, +0.0292] |
| Books sparse | 2,040 (51) | 0.4294 | 0.1690 | 0.2316 → 0.2604 | +0.0288 [+0.0179, +0.0398] |
| Kindle | 10,560 (264) | 0.4609 | 0.1681 | 0.1765 → 0.2927 | +0.1163 [+0.1093, +0.1234] |
| Kindle sparse | 10,560 (264) | 0.4079 | 0.1706 | 0.2204 → 0.2373 | +0.0168 [+0.0128, +0.0206] |

The net gap subtracts the low gap from the high gap. The observed gap
counts every rating, including three stars. The lower bounds for the high
and net changes cleared zero in both categories with both histories.

| Category | Δ low gap [95% interval] | Δ net gap [95% interval] | Δ observed gap [95% interval] |
| --- | ---: | ---: | ---: |
| Books | +0.0018 [−0.0015, +0.0052] | +0.0175 [+0.0068, +0.0282] | +0.0211 [+0.0106, +0.0322] |
| Books sparse | +0.0022 [+0.0001, +0.0046] | +0.0266 [+0.0156, +0.0379] | +0.0317 [+0.0191, +0.0433] |
| Kindle | +0.0031 [+0.0015, +0.0049] | +0.1131 [+0.1056, +0.1207] | +0.1249 [+0.1177, +0.1324] |
| Kindle sparse | +0.0007 [−0.0004, +0.0017] | +0.0161 [+0.0124, +0.0201] | +0.0190 [+0.0148, +0.0233] |

For the reader's own list alone, v6 recovered about 122 more Kindle
reviews per 1,000 readers with subjects available, including four more
one- or two-star books. The low fraction uses only recovered reviews as
its denominator. All four intervals for its change include zero.

| Category | Any observed, v5 → v6 | Low, v5 → v6 | Low fraction, v5 → v6 | Δ low fraction [95% interval] |
| --- | ---: | ---: | ---: | ---: |
| Books | 0.5623 → 0.5828 | 0.0250 → 0.0265 | 0.0445 → 0.0454 | +0.0010 [−0.0042, +0.0065] |
| Books sparse | 0.4490 → 0.4799 | 0.0196 → 0.0216 | 0.0437 → 0.0449 | +0.0013 [−0.0031, +0.0060] |
| Kindle | 0.3811 → 0.5028 | 0.0108 → 0.0148 | 0.0283 → 0.0294 | +0.0010 [−0.0025, +0.0047] |
| Kindle sparse | 0.4265 → 0.4451 | 0.0118 → 0.0127 | 0.0278 → 0.0285 | +0.0008 [−0.0014, +0.0031] |

### Ratings controls

These differences compare the reader's own v6 list against replacing
their earlier ratings with shuffled ratings, then with a uniform four.
The history books and candidate pool stay fixed. The control results use
own hits alone. They do not subtract the other 39 lists.

| Category | High vs shuffled | Low vs shuffled | High vs all fours | Low vs all fours |
| --- | ---: | ---: | ---: | ---: |
| Books | +0.0049 | +0.0034 | −0.0328 | −0.0088 |
| Books sparse | +0.0123 | +0.0029 | −0.0230 | −0.0083 |
| Kindle | +0.0035 | −0.0009 | −0.0165 | −0.0075 |
| Kindle sparse | +0.0033 | −0.0010 | −0.0205 | −0.0067 |

Uniform ratings recovered more high-rated books and more low-rated ones.
Shuffling ratings moved the high counts much less than the main Kindle
gain. In short histories, which books a reader chose and how the engine
uses their subjects can explain substantial personalization. This check
does not isolate a gain in predicting enjoyment from the exact star values.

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
