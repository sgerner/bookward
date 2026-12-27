# Can a shared topic become too common to help?

A reader who gives many high ratings can accumulate positive evidence for
almost any broad category. In [the earlier preference test](judged-transfer.md),
the base reader model recovered more favorites among other readers' choices
but lost some discrimination among books a reader actually rated. This
follow-up tests a single rule on additional readers. No personal libraries
or production outcomes were used to choose it.

## Fixed comparison

Keep the released v5 comparator and the [frozen v6 scorer](reader-model-results.md).
Compare the challenger with v6. Score the same candidates, apply the same
variety policy, and use no LLM or publication-era adjustment.

For books outside the exact community matches and histories over ten,
partly replace broad positive support with evidence from **the same earlier
book**. Require both a distinctive title word and a shared topic drawn
directly from the two sets of catalog labels. Exclude the candidate's own
history entries. Each earlier match contributes one or two shared words
times its rating direction. Normalize by total word support plus 0.2, scale
by four, and discount positive matches for known authors to 40%. Keep the
stronger warning if both signals are negative. Also add twelve times the
sum of the author's rating deviations from this reader's mean, divided by
the number of ratings for that author plus two. Keep the existing joint
18-point cap and semantic caution rule. The weight on these changes rises
linearly from zero at ten books to one at forty, then fades above fifty by
the square root of fifty divided by history size.

This is a development selection. Simpler changes, including suppressing all
broad support, lost some discoveries by unfamiliar authors. After trying
multiple rules, the selected version recovered 0.080, 0.194 and 0.076 more
high-rated books per eight on the three development samples. Those numbers
are exploratory. Keep all weights fixed for validation and test.

## Reader and inventory splits

Use the [same verified public releases and hash split](reader-model-study.md#reader-partitions-and-evidence).
Require at least 49 raw Kindle events and fewer than 49 in **each** Books
file. Apply these further exclusions before resolving any works.

* **Active** readers have at least 25 events before 2022 and 24 from 2022 on.
  Exclude anyone with at least 24 later events on titles reviewed by anyone
  in 2021. That was a necessary condition for the v5 Kindle pool.
* Among the rest, exclude anyone with 25 or more events before 2020 and at
  least eight from 2020 on. This removes possible participants in the long
  and judged comparisons.
* Use January 2017 for **earlier** readers with fewer than eight events
  from 2020 on. Use January 2021 for the remaining **recent** group.
  The active boundary is January 2022. All boundaries are UTC.

Keep the first occurrence of each identifiable work, with ties ordered by
work hash. Require 25 distinct earlier and eight later books. Score the
most recent 250 prior books at most. Use the entire earlier history to
exclude repeats and identify authors. Sort readers within each group by
first eligible later date and then reader hash. Drop incomplete final blocks.
For each reader, mix the first 24 later works (or all if fewer) with 32
other works sampled at their frequency among those targets in a disjoint
block of 16 readers. Shuffle by a stable work hash. Ratings play no role
in sampling. Use a separate sensitivity check for reviews beyond the
target window that also occur in the pool.

This retrospective design conditions on future activity, metadata coverage
and an inventory of later choices. It measures recovery of observed
favorites under these conditions. It cannot tell whether an unseen
alternative would have been good. Dates of reviews can differ from reading
dates. Public catalog descriptions, categories and the offline references
can postdate the decisions.

## Decision rule set before validation

Use the default text matcher and available catalog subjects. Pool the three
groups in their observed proportions, one vote per reader. The primary
endpoint is the change in the count of later four- and five-star books
in the first eight. Low means one or two stars. Net subtracts low from high.
Count neither unknowns nor neutral ratings as low. Calculate high AUC on
the original scores among judged targets for readers with both classes,
giving ties half credit. Also report changes for unfamiliar authors and
the first three results after restricting the pool to observed targets.

* On **2,928 validation readers**, require at least +0.02 high, at most
  +0.01 low, at least −0.005 high AUC and at least −0.03 high by new
  authors, all as pooled point estimates. Stop if this fails.
* Use all **8,832 fresh test readers** once. Require at least +0.04 high
  (one more favorite per 25 pages of eight), positive lower 95% limits
  for both high and net, a high AUC lower limit above −0.005, a low upper
  limit below +0.01 and a new-author high lower limit above −0.025.
  Veto a clear subgroup loss if a cohort's upper limit is below zero for
  high or below −0.01 for AUC, or its low lower limit exceeds +0.02.
* Repeat with history subjects hidden. Veto an overall clear loss of
  favorites or an increase in lows above +0.01 supported by the entire
  interval. Keep the same rule across readers. Never use the controls
  to retune the weights or select accounts.
* Use 2,000 paired bootstrap draws of whole blocks, seed 2612. Omit a
  reader only for metrics undefined on that reader. Intervals condition
  on these books and blocks. They do not account for all prior model
  selection or for the same book appearing across groups.

BGE-small and, if local inference time permits, the existing Qwen 4B
embedding model are secondary transfer checks on 16 seeded complete
blocks per cohort. These smaller diagnostics cannot authorize changing
the semantic default.

## Reproduce

Use the Amazon data directory described in the [reader study](reader-model-study.md).
Run each phase separately. Add `--no-read-subjects` to hide history tags.
For semantic checks add `--max-blocks 16` and either
`--bge-cache "$BGE_CACHE"` or `--local-qwen`.

```sh
uv run --project engine --locked python engine/scripts/evaluate_topic_transfer.py \
  "$AMAZON_DIR" --phase validation
```
