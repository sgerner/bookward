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
book**. Require both a shared title term and a shared topic drawn
directly from the two sets of catalog labels. A title or subtitle can
repeat a genre name such as “cozy mystery”, so these signals can overlap.
Exclude the candidate's own history entries. Each earlier match contributes one or two shared words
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
  interval. Without direct history subjects only the extra author
  adjustment can fire. This is a check for incomplete metadata.
  Keep the same rule across readers. Never use the controls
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

Use revision `085691e0` and the Amazon data directory described in the
[reader study](reader-model-study.md). Check validation before opening test
results. The script reports paired effects and leaves the decision to the
reader.
Run each phase separately. Add `--no-read-subjects` to hide history tags.
For semantic checks add `--max-blocks 16` and either
`--bge-cache "$BGE_CACHE"` or `--local-qwen`.

```sh
uv run --project engine --locked python engine/scripts/evaluate_topic_transfer.py \
  "$AMAZON_DIR" --phase validation
```

## Additional check outside Kindle

While the locked Kindle test was running, we specified a separate transfer
check on **Books**, with the same weights, metrics, 32 alternatives and
block bootstrap. It cannot overturn a failed adoption criterion. A clear
loss of high hits or gain of more than 0.01 low hits across Books, supported
by the full respective interval, is a reason to hold a change even if
Kindle passes. Report both complete and hidden history subjects. Measure
the new and original reader models against v5 as well.

Use `--books` in the command above on a revision with the additional data
loader. Take all eligible readers in the test partition once. The
development and validation partitions are checks on the same procedure.
Require at least 49 unfiltered Books reviews, fewer than 49 filtered Books
reviews and fewer than 24 unfiltered reviews from 2018 on. Previous
unfiltered Books comparisons required 24 targets from 2018 on. The Kindle
and shorter-history evaluations excluded readers with 49 Books reviews.

Use a reader-specific date boundary for this group because their active
years vary widely. Keep up to the last 24 distinct works for outcomes,
retaining at least 25 earlier works for history. Move a UTC day crossing
the boundary entirely into history. Require eight remaining targets and
match blocks by first target date, as in the Kindle design. This sample
deliberately includes older reviews. The retrospective references and
metadata are especially important limitations here.

## Kindle results

**The challenger recovered 679 more high-rated books across 8,832 first
pages, including 179 more by authors new to those readers.** It also
recovered 20 more low-rated books. The increase in lows was small enough
to pass the specified limit. There was little change in discrimination
among the books readers actually rated. These estimates use the local
text matcher.

The [fixed protocol](#decision-rule-set-before-validation) was committed
at `085691e0`. Rebuilding the development comparison directly from the
public files reproduced all 45 checked group, metric and policy means.
Validation gave +0.0840 high, +0.0003 low, +0.0304 high by new authors and
−0.0027 high AUC. All four checks passed. The table reports the subsequent
test results. Intervals and changes compare the challenger with v6.

| Cohort | Readers | High, v5 → v6 → challenger | Change in high [95% interval] | Change in low | Change in high by new authors |
| --- | ---: | ---: | ---: | ---: | ---: |
| Earlier | 4,544 | 4.9747 → 5.0548 → 5.1032 | +0.0484 [+0.0288, +0.0682] | +0.0024 | +0.0088 |
| Recent | 1,408 | 5.2848 → 5.3722 → 5.5085 | +0.1364 [+0.0994, +0.1740] | +0.0028 | +0.0028 |
| Active | 2,880 | 6.1576 → 6.2385 → 6.3313 | +0.0927 [+0.0688, +0.1167] | +0.0017 | +0.0469 |
| Pooled | 8,832 | 5.4099 → 5.4914 → 5.5683 | +0.0769 [+0.0628, +0.0915] | +0.0023 | +0.0203 |
| Hidden history subjects | 8,832 | 5.5607 → 5.5902 → 5.5957 | +0.0054 [−0.0003, +0.0114] | +0.0010 | −0.0037 |

With subjects available, 1,558 readers gained at least one high hit,
1,047 lost at least one, and 6,227 had the same count. The change in net
hits was +0.0746 [+0.0599, +0.0893], the change in low hits was +0.0023
[−0.0009, +0.0053] and the change in high hits for new authors was +0.0203
[+0.0072, +0.0327]. Applying the new-author filter before diversification
gave +0.0908 [+0.0750, +0.1068] high hits. Adding the 113 further ratings
left the high-hit change at +0.0769. No subgroup triggered a veto.

The comparison with **v5** matters for existing installations. With
subjects, the complete change recovered 1,399 additional high ratings
and 73 additional low ratings. The latter increase was measurable
(+0.0083 per page [+0.0034, +0.0135]). With history subjects hidden there
were 309 additional high ratings and 14 fewer low ratings. These are
different presentations of the same readers and cannot be added.

### Preference and incomplete metadata

The number of judged books in the first eight rose from 51,843 to 52,576.
The fraction rated highly stayed close to 93.5% (−0.013 percentage points
[−0.107, +0.076]). Among 4,300 readers with both rating classes, high AUC
changed from 0.59773 to 0.59757 (−0.00016 [−0.00194, +0.00158]). On the
observed books alone, changes in high and low ratings among the first three
were −0.0019 [−0.0053, +0.0015] and −0.0008 [−0.0029, +0.0011]. The main
benefit was finding more of a reader's later choices.

Without direct history subjects the extra author term alone gave no
clear overall gain. High hits by new authors fell by 0.0037 per page
[−0.0077, −0.0001] and avoid-low AUC fell by 0.00112 [−0.00191, −0.00027]
relative to v6. The unfamiliar-author-only ordering was unchanged. This
diagnostic is sensitive to displacement by known authors. The rule passed
both predefined sparse checks, but the results give little reason to
expect gains for a reader with missing tags.

## Books results

The independent check at `92034ce7` passed. On 4,512 readers with 91,849
observed targets among 236,233 candidates, the challenger found 177 more
high ratings, including 15 by unfamiliar authors, and nine fewer low
ratings than v6. Validation and development gains with subjects were
+0.0206 and +0.0292 high hits. Use `--books` to reproduce the test.

| History inputs | Metric | v5 | v6 | Challenger | Change from v6 [95% interval] |
| --- | --- | ---: | ---: | ---: | ---: |
| With subjects | High | 4.6237 | 4.7766 | 4.8158 | +0.0392 [+0.0215, +0.0559] |
| With subjects | Low | 0.2808 | 0.2888 | 0.2868 | −0.0020 [−0.0082, +0.0040] |
| With subjects | High by new authors | 3.1585 | 3.3992 | 3.4025 | +0.0033 [−0.0146, +0.0206] |
| With subjects | High AUC | 0.56664 | 0.56665 | 0.56766 | +0.00101 [−0.00070, +0.00264] |
| Hidden subjects | High | 4.3090 | 4.4792 | 4.4765 | −0.0027 [−0.0062, +0.0011] |
| Hidden subjects | Low | 0.2547 | 0.2664 | 0.2673 | +0.0009 [−0.0009, +0.0027] |

High AUC used 3,321 readers. With subjects, the net change was +0.0412
[+0.0224, +0.0612]. The high-hit change in the first three among observed
targets was +0.0022 [−0.0042, +0.0091]. As on Kindle, the evidence for
benefit is clearest when earlier books have catalog subjects and the task
includes finding likely choices.

## Checking full libraries

The app uses all eligible ratings. A follow-up at `eee7c6f7` repeated
the Kindle comparison with `--full-history`, both with and without
`--no-read-subjects`. This is a sensitivity analysis on the same
readers. The original decision used the 250-book cap.

Across all 8,832 pages with history subjects, the change from v6 was
+0.0765 high [+0.0626, +0.0909], +0.0023 low [−0.0009, +0.0053] and
+0.0206 high by new authors [+0.0076, +0.0333]. With history subjects
hidden it was +0.0063 high [+0.0008, +0.0121] and +0.0010 low
[−0.0002, +0.0024].

Only **424 readers** had more than 250 earlier books. The longest
history contained 1,238. With subjects available, v7 recovered five
more high-rated books overall and 21 more high-rated books by new
authors in this group. The number of low-rated books was unchanged.
The two AUC metrics use only readers with both classes.

| Full histories above 250, with subjects | Readers | Change from v6 [95% interval] |
| --- | ---: | ---: |
| High per eight | 424 | +0.0118 [−0.0157, +0.0402] |
| Low per eight | 424 | 0.0000 [−0.0067, +0.0072] |
| High by new authors per eight | 424 | +0.0495 [+0.0239, +0.0775] |
| High AUC | 167 | −0.0020 [−0.0073, +0.0034] |
| Avoid-low AUC | 58 | −0.0070 [−0.0131, −0.0020] |

Among the 58 readers with both low and higher ratings, discrimination
against low ratings weakened even with subjects hidden (−0.0036
[−0.0075, −0.0002]). With hidden subjects those 424 pages gained one
high and one low hit. These small subgroups and the number of diagnostics
make it hard to generalize. In particular, the overall result gives
little assurance that v7 can flag disappointments in a large library.

## What ships

The [v8 confidence rule](sparse-catalog-results.md) retains this v7
change and separately handles short or missing book descriptions.

**V7 applies the fixed rule only to the local exact-word scorer.** It uses
the same four bundled files. Direct ratings, titles and verified subjects
still work with the community reference disabled. The rule uses all usable
history in the app.

On BGE-small the change in high hits was +0.0625 on 768 validation
readers. It was +0.0417 [−0.0052, +0.0847] on 768 test readers, with
no change in low hits and −0.0065 [−0.0469, +0.0313] high hits by
unfamiliar authors. These smaller, equal-sized cohort samples weight
the cohorts differently from the primary result. They do not establish
that semantic matching benefits from the change. The local cache used
`Qdrant/bge-small-en-v1.5-onnx-Q` at
`aa8f8b060edb00e03bfdd08813a2949946c8ba55`. The optimized ONNX file had
SHA-256 `51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431`.

For regression checks on previously evaluated pools, add `--compare-v7`
to the [reader-model commands](reader-model-results.md#reproduction) at
`aab0ab60`. On 2,332 Goodbooks readers the v6 and v7 mean counts were
identical for high, low and unfamiliar-author high, including after adding
later ratings. On 1,205 Book-Crossing readers, high increased from 3.1568
to 3.1660 and low stayed at 0.0349. These reruns cannot supply additional
independent confirmation.
