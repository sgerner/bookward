# Can a longer reading history improve the first eight picks?

A reader keeps coming back to a novelist but rates recent books by
that author poorly. Another has given high ratings to several books
on the same subject by different authors. Can we use both patterns
without letting a prolific author or a single title word dominate?

This is the [plan frozen before validation](https://github.com/sgerner/bookward/blob/71084a0bb15cf2fdefde853ee6febb6b17c1b4bc/docs/established-reader-study.md).
Both backends [stopped at validation](established-reader-results.md). The [experiment](https://github.com/sgerner/bookward/blob/71084a0bb15cf2fdefde853ee6febb6b17c1b4bc/engine/scripts/evaluate_reader_response.py)
uses public Amazon Books reviews. It compares the same inventory,
ratings, base scores, public references, tie order and variety pass
for each reader. There is no production tuning, paid model, new
embedding model or distributed file of fitted reviewer weights.
The extra scoring rule is disabled by default during the study.

## What changes

Compare [v10](reader-ranking.md) with one additional
[per-reader fit](https://github.com/sgerner/bookward/blob/71084a0bb15cf2fdefde853ee6febb6b17c1b4bc/engine/afterword_engine/reader_response.py).
Run independent decisions for the built-in exact-word matcher and
FastEmbed `BAAI/bge-small-en-v1.5`. The small BGE model stays at 384
dimensions. Other semantic backends are outside this comparison.

* Skip direct matches to a community reference work. Remove the
  candidate's own read evidence before choosing up to 128 most
  recent usable ratings of distinct works. Require at least 25.
* Represent each history book with unit vectors for contributor keys
  and distinct title terms. Use the existing title analyzer and stop
  words, the first 256 title characters and alphabetic tokens of
  length 4 through 24. Empty sets give zero. The candidate uses
  its contributors and a normalized sum of its title vector and twice
  its synopsis vector. Only use a synopsis when its first 600
  characters contain at least 150 characters after trimming.
* Fit ridge regression in the space of books. Use a similarity matrix
  equal to the sum of the author and title cosine matrices, plus
  two on the diagonal. The first target is +1 at 3.5 stars or above,
  −1 at 2.5 or below and zero otherwise. The second target is
  `0.5 × high + 0.3 × stars − 0.2 × low` minus the reader's mean of
  that expression within the selected window. Here high and low
  denote the two threshold indicators.
* At prediction time add author and text similarities. Multiply the
  text part by a factor rising linearly from zero at a strongest
  text match of 0.05 to one at 0.23, clamped outside that range.
  For BGE only, add the fifth power of the semantic cosine to both
  the fit matrix and the prediction similarities for the **second**
  target. This keeps the sign and gives weak matches little weight.
* Denote the two predictions by `d` and `r`. Add
  `metadata_confidence × 4 × tanh(3 × (0.5 × d + 2 × r))`
  before the existing final score bounds and rounding. There is no
  change to the variety pass or exclusions.

Development used the same account partition throughout model
selection. We compared, among other variants, separate author and
title fits, using only positive and negative choices, different
shrinkage, relative-rating weights and powers of the semantic
cosine. On the 1,700 earlier development readers the selected rule
gained 0.105 high choices per page with local matching and 0.119 with
BGE. These are tuning results. They do not count toward adoption.

## Readers, inventory and controls

Use the [pinned releases and account partitions](reader-ranking.md#reproduction).
The first hash byte assigns 0–50 to development, 51–101 to
validation and 102–255 to test. Run all complete groups within a
partition. The [sampler](https://github.com/sgerner/bookward/blob/71084a0bb15cf2fdefde853ee6febb6b17c1b4bc/engine/scripts/established_reader_data.py)
defines two separate panels.

* **Earlier** uses the filtered Books release, 49–273 reviews, with
  fewer than 24 from 2018 onward. Earlier comparisons on these
  review counts needed 24 targets since 2018. These are mostly
  earlier reviewers with relatively little recent activity.
* **Incomplete** uses unfiltered Books, 49–273 reviews, at least
  24 since 2018, fewer than 49 in filtered Books and fewer than
  49 distinct product IDs with usable titles and authors before
  identity deduplication. A reviewer with 49 or more filtered
  rows is reserved even if excluded from the earlier panel.
  This group tests transfer to a release with less catalog coverage.

These are account boundaries. A person can have multiple accounts.
These readers could affect aggregate inventories in other studies.
Activity requirements and the availability of identifiable works both
select the population. The incomplete panel had 230 development
readers. Report it separately.

Retain the earliest review of each distinct usable work under the
existing identity matcher. Hold out the final 12 works per account.
Drop all history on the first target day in UTC and require 25
earlier ratings. Sort by first target time and account hash. Greedily
form groups of ten, skipping conflicts so every group has 120
distinct target works and none matches any member's history. Order
the shared inventory by product hash. Rating values never choose
the books or groups.

The comparison is retrospective. Reviews stand in for readings. The
pool includes peers' later choices, sometimes after a reader's own
cutoff. Metadata and public reference inputs may also be newer than
the decisions. This measures ordering within fixed pools, with no
claim about real-time availability, exposure, saves or click rates.
Publication era and hosted predictions are off in every arm.

Run four cells per backend and phase, in order.

1. Earlier, native metadata and the four bundled references. This
   is the primary comparison.
2. The same readers and inventory with all listing genres hidden
   from both histories and candidates, descriptions removed for
   roughly half the catalog by a fixed product hash, and candidate
   metadata confidence set to 0.85. Recompute BGE candidate vectors.
3. The same readers and inventory with native metadata and no
   community reference.
4. Incomplete, native metadata and references.

In the primary cell keep v10 intact and give the **additional fit**
eight independently seeded permutations of the same reader's window
of ratings. Average the eight controls per reader. This checks whether
the correct association of ratings to books helps beyond the books
chosen. The sign check below is descriptive and is not a permutation
significance test.

## Outcomes and decision

A high choice is one of the reader's own 4–5 star targets in the
first eight after diversity. A low choice is a 1–2 star target there.
Other readers' targets have unknown relevance. They are never scored
as negative. Peer-adjusted high choices subtract, for each of the
reader's high targets, the fraction of the other nine readers' pages
that also contain it. Count unfamiliar-author highs on the ordinary
page and again after filtering out familiar contributors **before**
diversity. A separate count on the ordinary page uses only product
IDs occurring once among all targets in that panel and phase.

AUC compares scores of high and other **judged** titles within a
reader, crediting ties by half. Also compare five stars against
all other ratings, and at least three stars against lower ratings.
Omit a reader only for AUCs where one class is missing. Compare
average stars of the first three when ranking the 12 judged titles
alone after diversity. Use paired 95% percentile intervals from
2,000 bootstrap draws of entire ten-reader groups, at least 1,980
valid draws per required comparison. These intervals are conditional
on the sampled books. They do not adjust for repeated books across
groups, development tuning or multiple comparisons.

Apply the [same gates](https://github.com/sgerner/bookward/blob/71084a0bb15cf2fdefde853ee6febb6b17c1b4bc/engine/scripts/reader_response_decision.py)
to validation and test independently. All differences below are the
challenger minus v10 unless explicitly compared with shuffled ratings.

For **every cell** require the following.

* At least 100 complete groups and 300 readers for high and five-star
  AUCs, 150 for avoiding low ratings. For incomplete use at least
  12 groups, 30 and 15 readers respectively. Count metrics and
  first-three mean must cover every reader.
* Veto an interval wholly below zero for high choices, either
  unfamiliar-author high count, any of the three AUCs or first-three
  mean. Veto an interval wholly above zero for the pooled low share
  among judged first-eight slots.
* Require lower endpoints of at least −0.05 for all three high
  counts and −0.01 for high AUC. On the smaller incomplete panel
  use −0.15 and −0.03 respectively. These are limits on plausible
  harm, with less precision on the smaller transfer sample.

In the **primary cell** also require all of the following.

* High choices and peer-adjusted high choices each gain at least
  0.06 per page with a strictly positive lower endpoint. High
  choices on products occurring once must increase.
* At most 0.02 extra low choices and at most one extra low per four
  additional highs. Neither unfamiliar-author high count may decline.
* High AUC cannot fall. AUC for avoiding lows may fall by at most
  0.004 and first-three mean by at most 0.01 stars.
* Use of actual ratings in the new fit must beat the average
  shuffled control on both high choices and high AUC.
* For readers with over 128 prior ratings, require at least 100
  readers for high choices and 30 for high AUC. Veto intervals
  wholly below zero on either.

Stop at failed validation for that backend. Do not open its test
phase. A successful test qualifies only that backend. The two
backends share reviewers, so they do not constitute independent
replications. A pass establishes neither universal safety nor a
general improvement in predicting star ratings.

## Reproduction

Run from commit `71084a0bb15cf2fdefde853ee6febb6b17c1b4bc`,
with the engine lockfile and the
[pinned BGE-small cache](https://github.com/sgerner/bookward/blob/71084a0bb15cf2fdefde853ee6febb6b17c1b4bc/engine/scripts/semantic_embeddings.py)
already present for the semantic run. No model download is needed.
Set `AMAZON` to the local release directory described in
[the input instructions](reader-ranking.md#reproduction).
For each backend separately, use a new output path. The script
writes the decision before returning failure on a missed gate.

```bash
set -e
export PYTHONHASHSEED=0 HF_HUB_OFFLINE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
backend=local  # or bge
args=(--amazon "$AMAZON" --backend "$backend" --workers 4)
if [ "$backend" = bge ]; then args+=(--cache "$BGE_CACHE"); fi
runner=(uv run --project engine --locked python engine/scripts/evaluate_reader_response.py)
"${runner[@]}" "${args[@]}" --phase validation --output "$backend-validation.json"
"${runner[@]}" "${args[@]}" --phase test \
  --validation "$backend-validation.json" --output "$backend-test.json"
```

The test command checks validation before loading its accounts.
It recomputes the decision from all four cells and checks the study plan, code,
backend, release, reference and runtime fingerprints. Reports include
sample counts and semantic vector digests. They contain no account
identifiers or individual histories.
