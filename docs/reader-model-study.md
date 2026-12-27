# Reader model study

This plan separates the next set of ranking changes from the v5 evaluations in
[Reader ranking](reader-ranking.md). The comparator is Bookward at
`dd6249ae` with the community reference enabled. Keep the embeddings fixed
within every comparison. No personal Bookward account supplies training
examples or model-selection labels.

See the [results and reproduction commands](reader-model-results.md) for
the completed comparison and the [identical-inventory study](recent-discovery.md)
for a separate test of how much the list depends on the reader.

## Reader partitions and evidence

* Fit the collaborative reference only on the existing Goodbooks training
  users. Fit a second-stage ranker on separate Goodbooks development readers.
  Do not use item averages, popularity, rank in file, catalog ID, or future
  labels as features. Public lists can describe joint interest in two books.
  They do not establish satisfaction.
* Choose features and thresholds on development and validation partitions.
  Reuse the v5 test readers only for regression checks. For a fresh
  Goodbooks test, start with the v5 test partition. Remove the union of all
  four history-length studies, the following 2,000 readers in the shuffled
  audit and the following 1,200 in confirmation. This leaves 2,332 eligible
  histories of 25 ratings with 24 subsequent distinct works in file order.
  Use 96 unjudged alternatives. The order is approximate.
* Independently test on Amazon Reviews 2023 Books and Kindle Store. Exclude
  anyone with 49 or more events in **either** unfiltered category or the
  filtered Books release. Assign readers eligible for both to Kindle only.
  Split by the same reader hash as v5. Never train the bundled model on
  Amazon records. Use pre-2020 histories and inventory, ten prior reviews
  and up to eight later reviews from that inventory. Require all eight for
  the main comparison. Use 32 unjudged alternatives drawn by prior review
  frequency. Keep later reviews, including low ratings, out of selection
  features. Resolve duplicate editions and exclude earlier reads before
  sampling. Freeze the model before opening test scores.
* Evaluate optional prompts using a local model and public books, with
  the same history and candidates across arms. Treat this as an exploratory
  test of prompts, separate from evidence about any hosted model. Compare
  all selected cases including abstentions and failures.

## Decisions

The primary measure is the number of held-out four- or five-star books
among the first eight recommendations in a mixed pool. Report low ratings
(one or two stars) in the same positions, results for authors absent from
history, and discrimination among judged books only. A book without an
observed rating is never labeled a dislike. Resample whole readers for
paired 95% intervals. Inspect results by catalog and history. Do not pool
multiple runs on the same readers as independent observations.

A new default learned scorer should improve the primary measure in
validation. Require fresh confirmation of that gain, and investigate any
increase in low-rated books or loss of judged discrimination before
adoption. Leave unsupported changes experimental. Report any selection
that happens after looking at test results as exploratory and use new
evidence for confirmation. No offline comparison establishes that a reader
will finish or enjoy a particular recommendation. For that question use
[separate prospective outcomes](outcome-analysis.md).

## Stress test for very short histories

This is an additional transfer check for a limitation of the main Amazon
study. There, someone who reviewed eight later books from an older inventory
may already have unusually stable tastes. The pool also compares 2020 and
later choices with alternatives sampled by 2019 frequency.

Use readers with **6–17 events** in the unfiltered category, excluding
anyone with 18 or more in either unfiltered category or filtered Books.
Reserve readers with at least six Kindle events for Kindle only. Use the
same reader hash split as above. Keep the last five distinct identifiable
works before 2020 and only the first new identifiable work after that
cutoff. Select complete blocks of 80 readers by reader hash within the
same calendar quarter as that later review. Shuffle the blocks with seed
381. Mix the observed work into 39 distinct alternatives drawn from the
other readers' choices in the same block. Exclude all the reader's prior
works from the pool. Keep the target position independent of its label.

Use this check on validation before opening any new test results. Compare
the current v5 baseline, direct catalog metadata and a fallback for works
without topics. For the fallback, test weak topic associations with title
words and authors in pre-2020 Seattle library metadata. Evaluate both with
and without prior catalog tags, using Bookward's default local text matcher
first. Require a gain in high hits for histories without tags and watch
the corresponding low hits and ratio of low to observed hits for each
catalog. An association must add value over the direct subjects to justify
its complexity. Keep ambiguous identities out of the public lookup.

Count an observed high or low rating only when the target reaches the first
eight after diversification. A paired interval resamples whole blocks
because participants share alternatives. With one observed book per reader
there is no within-reader AUC. This comparison conditions on eventual
activity and other readers' future choices. It checks discrimination among
contemporary books, not the ability to predict future inventory.

## What was selected on development and validation

The [factor comparison](factor-comparison.md) separated the chance that a
reader chose a book from their likely reaction to it. Goodbooks supplies the
9,981-work reference. The added choice representation has 32 signed 8-bit
components per work. Its public rating features are quantized separately.
Both use the same training readers as v5. The second stage used eligible
projections from 3,265 development histories. A logistic model distinguishes
reviewed books from sampled alternatives. Two regularized pairwise fits
compare ratings of 4–5 with lower ratings and ratings of 3–5 with 1–2.
Each informative reader contributes equal total weight within each fit.
Only observed ratings enter those pairs. Development scores are in-sample.

For a sufficiently supported exact work, v6 blends the signed utilities
with weights 0.7 for high ratings, 0.3 for avoiding low ratings and 0.2
for choice after subtracting 0.75 from the choice utility. It multiplies
this sum by 15. The correction is 75% of the difference from the v5 work
estimate, clipped to ±8 before shrinking for evidence. Require at least
five exact matches, three likes and over 30% exact coverage. Weight grows
linearly from 30% to 90% coverage and up to twelve matched reads. Positive
corrections also get the v5 coverage discount. The final work adjustment
stays between −22 and +30. Longer histories use at most 25 reads' worth
of scale for the two summed response terms. These are empirical ranking
weights. They have no interpretation as stars or probabilities.

The two library indexes contribute to an additional personal signal for
books without an exact collaborative estimate. Native topics retain
priority. A cross-catalog subject is counted once, including when both a
title and an author suggest it. Normalize subjects per book and shrink
inferred terms. Center the evidence on the reader's own ratings, attenuate
broad matches in long histories, require contrasts for imprint and length,
and keep all these extra points together within ±6. For a known author,
multiply a positive interest adjustment by 0.4. For semantic models, the
extra interest adjustment cannot be positive when a negative is closer
than every positive. No external item popularity or review count is added
to Discover.

### Weak topic evidence

Seattle has 366,012 direct work keys with subjects. The fallback has
44,809 topic associations across 17,227 author names and 5,529 title
words. It requires repeated associations across distinct works and high
frequency relative to the topic's usual frequency. It runs only in the
absence of usable topics. A guessed topic never identifies a work.
Listings from the Kindle storefront no longer count as reading interests.

On validation without prior tags, the local model found a highly rated
next book among eight for 30.10% of 9,600 Books readers and 34.68% of
9,600 Kindle readers before the repeated-author change. The improvements
over direct subjects alone were 0.94 and 0.65 percentage points. The
fraction rated 1–2 among retrieved observations changed by −0.07 and
−0.10 percentage points relative to v5. More observations can bring up
both the high and the low counts. Report both.

A literal title match and topic inference can use the same word. We tested
a conservative alternative whenever title points and inferred subject
points agreed, even when their origins might differ. This affected 2,161
of 384,000 candidate slots for Books and 4,998 for Kindle without history
tags. Keeping just the larger contribution changed high hits by −0.01
and −0.06 percentage points. Always dropping the inferred contribution
changed them by −0.03 and −0.17 points. Neither improved high hits across
the two groups. Keep the bounded contributions, with the caveat that the
signals can be correlated. No check on these readers is independent
confirmation.

### Revisiting author preferences

We used a separate [long-history check](long-discovery.md). The first
version of v6 lost 0.075 high hits per eight versus v5 among 496 Kindle
validation readers with 100 prior works. Removing only the store labels
instead gained 0.063. Extra topic and title evidence displaced familiar
authors even on disabling both library indexes. A separate 528-reader
development group reproduced the loss. We tested shrinking extra interest
points, weighting established authors, recency and requiring consistency
relative to each reader's normal rating.

The selected rule rewards at least two distinct works by the candidate's
authors only when all were rated at least 3½ and their mean meets or
exceeds this reader's usual rating. Give up to six points, twice the
base-two logarithm of one plus the count, halved for semantic embeddings.
Scale linearly to full strength at 100 prior ratings, respect the existing
±18 preference limit and keep the semantic caution above. This affects
only books without an exact work estimate. Validation high hits changed
from 3.710 to 3.875, including 0.716 to 0.819 for unfamiliar authors.
Low hits moved from 0.067 to 0.075. Judged AUC moved from 0.663 to 0.654.
Treat this as model selection. The tradeoff requires separate confirmation.

We also kept the existing 0–100 score cap. In a development pilot, 23 of
1,500 local Goodbooks profiles with 25 prior ratings had ties at 100.
None spanned the eighth slot. Softening the ceiling above 90 and ordering
ties by the raw score did not consistently improve high hits across the
local and Qwen settings or at 100 prior ratings. These runs omitted paid
predictions, which can change the score distribution.

## Locked confirmation plan

This section fixes the comparison before inspection of fresh test outcomes.
The candidate is the implementation at `b1253671`, with the complete
offline reference enabled. These SHA-256 values identify its four inputs.

| File | Digest |
| --- | --- |
| `goodbooks-v1.npz` | `62754ad8ff578bf94aebe51ed9173ac77e41888523249ffbe2d2aeca55a3155e` |
| `choice-v1.npz` | `3852e801c08132210b0e75e94ec6470b7052215771380b4f72b903f9b374ea5a` |
| `open-library-v1.npz` | `25596050190d23aca772225bae12c69a283145171f8374a58734cdf10b1c6457` |
| `library-subjects-v1.npz` | `cc133776f0a7fec1792daf150539ae61e0a39457130044c6aea032061500130f` |

Both arms use the same inventory, read and candidate vectors, history
subjects, raw metadata and v4 discovery slate. Default to `hashing-768`.
Use the base ranker with publication era off. Do not supply shelf state,
interaction feedback, catalog averages, LLM scores, paid requests or
personal data. The v5 arm disables all new options. As a parity check
we compared full ranker outputs, explanations, ordered slate IDs and
diagnostics with the code at `dd6249ae` on 44,000 candidates. The first
50 validation profiles from each of Goodbooks 5, 25 and 100 and Books and
Kindle 10, using both hashing and Qwen, with history tags on alternate
profiles, matched exactly.

### Adoption criteria

Use paired differences, candidate minus v5. Intervals are two-sided 95%
percentile intervals with 2,000 draws, seed 2612. Resample whole readers
or entire shared blocks for the 5-, 100- and 250-review Amazon studies.
Calculate AUC within each reader over observed books, treating ties as
half a win, then average across readers with both classes. Counts use
the first eight post-slate positions. For the fraction of observed hits
rated low, take the ratio of pooled counts within each draw.
A missing primary measure or indeterminate primary bound fails its gate.

1. **Primary comparison.** Use all 2,332 fresh Goodbooks 25-history readers
   and 120-book mixed pools with prior subjects. Require an increase of at
   least 0.10 observed 4–5 star books per eight with lower confidence bound
   above zero. The upper bound on extra 1–2 star books must be below 0.015
   per eight and the upper bound on the low fraction among observed hits
   below +0.005. Require a lower bound for judged high-rating AUC above
   −0.005 and for unfamiliar-author high hits above −0.05 per eight. All
   conditions are required. The minimum gain corresponds to an extra
   observed favorite in ten slates on average. The margins allow small
   changes in sparse secondary outcomes while ruling out large offsets.
2. **Transfer to sparse histories.** Run the first 19,200 test readers
   in complete contemporary blocks in each Amazon category, or all complete
   blocks if fewer. Evaluate with and without prior subjects separately.
   For histories without prior subjects in **each** category require an
   increase of at least 0.005 high hits per reader, lower bound above zero,
   an upper bound below +0.010 on the low fraction among observed hits
   and a point increase below 0.005 low hits per reader. For the weak topic
   fallback, additionally require a gain over direct subjects alone of at
   least 0.003 high hits with a positive lower bound in both categories.
   A failed comparison does not justify the corresponding component.
   Do not substitute the better-performing tag condition.
3. **Transfer to longer histories.** Score all eligible test readers in
   Books and Kindle with ten earlier reviews. Also use all complete
   [long-history Kindle groups](long-discovery.md), separately at 100
   and 250 prior works. For the repeated-author change, require a positive
   lower bound on high hits against v5 for the 100-book group and a
   nonnegative point change for unfamiliar-author high hits. The
   250-book comparison has fewer independent groups and is exploratory.
   Treat a clearly harmful result in any main Amazon group with native
   subjects as a reason to hold adoption for investigation. This includes
   an upper bound below zero on high hits or net hits (high minus low),
   an upper bound below −0.01 on judged high-rating AUC where defined,
   or a lower bound above +0.03 low hits per eight. An inconclusive
   diagnostic supplies no proof of safety.

These are engineering thresholds, selected using development and
validation. We will make no universal superiority claim from them.
There is one primary analysis. Transfer checks and diagnostic intervals
are reported individually, without a simultaneous coverage claim.
Do not change weights or switch arms after inspection and present any
result from these readers as independent confirmation of a revision.

### Additional diagnostics

* Repeat the principal mixed-pool comparisons with BGE-small and the
  existing Qwen 4B embedding. Repeat the short contemporary check with
  BGE-small. Report component removals, first-hit reciprocal rank, five
  stars, new authors and results under shuffled and uniform ratings.
  A uniform high rating can recover choices while losing information about
  disappointments. Avoid using it as a satisfaction target.
* For Goodbooks, repeat with 25%, 50% and 75% of exact lookup keys,
  keeping author fallback in both arms. Also withhold the collaborative
  reference entirely with history tags removed. Use topic- and
  author-enriched alternatives from the catalog, and a separate 1,000-book
  pool sampled by training frequency on the first 500 test readers.
  These alternatives do not use other test readers' targets. Repeat the
  earlier Book-Crossing test only as a regression diagnostic.
* The primary rating window ends after 24, eight or one distinct target.
  A later review can fall among the sampled alternatives. With
  `--extended-judgments`, join further distinct reviews to the frozen
  pool by exact item key, without changing ordering or selection.
  Report additions and rerun primary metrics on those judgments for
  Goodbooks and the two shorter Amazon designs. Goodbooks histories
  in the loader end at 160 records. Unknowns outside this window remain
  unjudged. No other edition supplies a missing label.
* The ordinary Goodbooks pool uses other readers' future choices.
  Resampling conditions on this fixed inventory. The Amazon catalog
  metadata and the November 2026 Open Library dump can postdate targets.
  Run without catalog enrichment and without list links separately.
  Seattle descriptions of subjects come from records before 2020.
  These studies are retrospective ranking checks on review data. They
  do not recreate an earlier catalog or measure live saves, completion,
  changes in retrieval or the marginal benefit of paid predictions.
