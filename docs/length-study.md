# Does book length help readers find books they enjoy?

This is a preregistered offline comparison with the local v10 scorer.
Page counts could reveal preferences for particular lengths, or simply
give well-documented books more exposure. To adopt the change we require
improvements in both recovering highly rated choices and distinguishing
high from lower ratings among books a reader actually reviewed. We also
check how much exposure changes when page counts are missing.

All development samples, including early pilots with looser cross-format
checks, are tuning data. We tried several choices of strength, rating
weights, support and centering. A simple preference for longer or shorter
books is a poor proxy for a reader's own history. We centered the final
choice term and reduced its weight with incomplete histories after
seeing shifts toward books with page counts in development. The rule,
data splits and gates below are fixed before inspecting validation or
test performance. No personal account, paid provider or larger embedding
model is involved.

## Scoring

Keep the base score, references and local exact-word matcher identical
across arms. As in earlier public replays we omit publication era,
private feedback, LLM adjustments and exposure history. The active v10
path here is the local scorer for at least ten ratings. Use the full
verified reference stack unless the condition removes it.

Take 10–40 distinct earlier ratings. Count only integer lengths between
12 and 2,048 pages, inclusive. Require at least eight known lengths and
coverage of at least half of history. A missing candidate count, missing
or zero catalog identity confidence, a direct community work match, or
a pre-existing length bucket in the active subject catalog contributes
zero. Never impute a page count in the challenger.

For each known length, let `x = log2(pages / 256)`. For a candidate
length `b`, compute the following.

- Give example `i` similarity `K_i = exp(-0.5 × ((b − x_i) / 0.65)²)`.
  Let `m` be the sum of these similarities and `n` the number of known
  history lengths.
- Score a rating of at least four as 20, at most two as −10 and the
  remainder as zero. Subtract this reader's mean response across the
  known lengths. Let `r` be the similarity-weighted sum of these centered
  responses divided by `m + 3`.
- The choice term is `5 × (m/n − 0.5) − 2 × (exp(-0.5 × ((b − 0.25) / 0.8)²) − 0.5)`.
  This discounts matches near common lengths.
- Add `r` to the choice term. Multiply by `n / (n + 8)` and the fraction
  of the history with known lengths. Clip to ±3 points, multiply by
  catalog identity confidence and round to four decimals. Add the result
  to the original one-decimal score, constrain it to 0–100 and round to
  one decimal again. Run the same discovery diversification for every
  page. No quota is applied.

Compare the full challenger with unchanged v10. The native Amazon
comparisons also test the choice term alone, eight seeded shuffles
of the same reader's ratings across the same history, and the next
eligible reader's complete length profile in the same group, wrapping
around at the end. Ineligible readers stay at baseline and a sole
eligible reader keeps their own profile in the peer arm. These controls
change only the length adjustment. The separate peer-adjusted outcome
below uses all seven peers.

## Readers and catalogs

The Amazon Books and Kindle Store releases, metadata, and verified
public references follow the [reader studies](reader-ranking.md#reproduction).
Use the existing raw account hash across both formats. The first byte
of SHA-256 over `reader-ranking-v1:` plus reader ID assigns 0–50 to
development, 51–101 to validation and 102–255 to test. We exclude
accounts that could have supplied judgments to earlier studies. Those
accounts may still have contributed to aggregate inventories.

Start with 18–48 raw events in the focal format. Exclude anyone with
49 or more filtered Books events. Books readers must have fewer than
18 Kindle events. Kindle readers must have fewer than 49 Books events.
With fewer than five events of the other format, require 29 or more in
the focal format. These counts include later activity. The samples cannot
represent people who never reach the minimum.

| Panel | Additional selection before judging | Role |
| --- | --- | --- |
| Books | 6–17 Kindle events and either fewer than ten Books events before 2020 or fewer than eight from 2020 onward | Primary |
| Kindle, inventory exclusion | At least ten Kindle events before 2020 and eight from 2020 onward, with fewer than eight of the latter on titles reviewed in that category during 2019 | Primary |
| Books, inventory exclusion | Same inventory condition in Books | Safety |

The code labels inventory exclusions `kindle-blocked` and
`books-blocked`. They condition on the identity of later choices and
favor books outside the old inventory. Report all three panels separately.
The primary summary weights the two primary panels equally.

In the focal format, order reviews by time with stable title-key hash
ties. Keep the first encounter of each work under Bookward's identity
matcher, with a valid title and author. Hold out the last eight
distinct works. At least ten distinct earlier reviews must remain.
Require the final history review to be on an earlier UTC day than the
first held-out review. Resolve the other format through the first target
day and exclude readers with any unresolved book or target overlap.
Only the focal format supplies ratings.

Sort by first target timestamp and reader hash. Build groups of eight,
skipping readers whose targets overlap a peer target or either
format's earlier history in the group, in either direction. Check raw
cross-format keys as well as the work matcher. Discard a partial last
group. Each reader faces the identical 64 titles, in stable key order.
Only their own eight have judgments. The other 56 are unknown. A peer's
book may have appeared after the reader's cutoff. Both the inventory
and the later metadata crawl make this a retrospective ranking study.

Use only exact, unambiguous page counts from the listed format fields
in `reader_model_data._listed_pages`. A Kindle print-length estimate
can differ from a physical edition. Neither page counts nor the values
of ratings select or order the groups. Standard catalog confidence is
one for these controlled comparisons.

## Missingness and transfer checks

Keep all complete groups for each native run. For each primary panel,
take the same seeded permutation of complete groups and select the first
128, or all groups when fewer exist. Run each check separately. Page
perturbations are seeded by book key, so all readers sharing the same
pool see the same values.

| Check | Change |
| --- | --- |
| Partial | Retain half the counts in expectation, in history and candidates |
| Skew | Retain each count with probability `0.2 + log2(pages / 128) / 3`, clipped to 0.08–0.95 |
| Candidates | Retain a quarter of candidate counts in expectation and leave history intact |
| Noise | Multiply counts by two raised to a normal deviate with mean zero and standard deviation 0.25, then round |
| Sparse | Hide historical subjects, retain candidate genres and assign stable candidate confidence of 0, 0.8, 0.85 or 1 by key |
| No reference | Remove all optional references from both arms |

In test only, run a transfer check on Book-Crossing readers with 18–48
explicit votes. Give each reader an independent stable order, divide
ratings by two, and use the same group sizes, distinct-work minimum
and final eight split without dates. Attach canonical ISBNs before
deduplication. Match counts using the pinned Open Library editions dump
and Book-Crossing title and ISBN metadata. Require a single canonical
ISBN and work per usable edition, matching catalog title and agreement
between qualifying records on work, title and count. The resulting
index has 110,397 entries. Its digest was calculated without reading the
ratings file. The reader population overlaps previous transfer work and
the metadata postdates the reviews. This is a safety check only.

## Criteria fixed before validation

Score both policies on every selected reader, including readers with
insufficient page coverage for an adjustment. Measure four- or five-star
hits and one- or two-star hits in the first eight. Net equals high
minus low. For each highly rated target subtract the fraction of the
other seven readers who saw it in their own first eight from the owner's
0/1 hit. Sum over the owner's targets for the peer-adjusted measure.
Measure unfamiliar-author high hits on both the standard page and a
separate page formed after removing familiar authors. Also report the
fraction of lows among judged slots and the mean stars of the first
three choices when ranking the eight judged books alone.

Compute within-reader AUC on all eight judgments using scores before
diversification with half credit for ties. High AUC separates ratings
of at least four from the rest. Avoid-low AUC separates ratings above
two from the rest. Each needs both classes. Use paired percentile 95%
intervals from 2,000 resamples of complete eight-reader groups. For
equal-catalog effects, resample the two panels independently, then average
their effects. These intervals do not account for repeated books across
groups or for all tuning attempts. Each stress check uses one fixed
mask or perturbation. Passing a safety veto alone cannot establish
that a policy is as good as the baseline.

All changes are challenger minus comparator. Require all of the following
in validation, then independently in test.

1. Equal-catalog high hits gain at least 0.012 per page and high AUC
   gains at least 0.002. Both lower bounds and the lower bound on
   peer-adjusted high hits must be positive.
2. Equal-catalog high hits beat substituting the peer's profile by at
   least 0.015 with a positive lower bound. They may trail choice alone
   by at most 0.010. High AUC must increase over both choice alone and
   the mean over all eight rating shuffles on point estimates. We
   report intervals on these contrasts even when they include zero.
3. In each primary native panel require positive high, net and
   peer-adjusted high effects, high AUC at least −0.002, avoid-low AUC
   at least −0.005, low hits at most +0.008, first-three stars at least
   −0.010 and each unfamiliar-author measure at least −0.002.
4. In every comparison against v10, veto an upper bound below −0.005
   for high hits, peer-adjusted highs, either unfamiliar-author measure
   or first-three stars, or below −0.002 for either AUC. Veto a lower
   bound above +0.005 low hits or +0.003 in the low fraction. In Partial,
   Skew and Candidates, veto an absolute shift above 0.15 books with
   known lengths per page.
5. Require 80 groups per primary or stress comparison and 32 per other
   panel. Native runs require at least four times that minimum in
   eligible readers. Stress and Book-Crossing need at least 100 eligible
   readers. Require at least 220 high and 80 avoid-low AUC readers per
   primary or stress comparison, 80 and 30 respectively elsewhere.
   Each required interval needs at least 1,980 usable draws.

If validation fails, keep test closed. If either phase fails, keep v10
and leave the proposed score out of serving and replay.

## Reproduction

Use the same frozen revision for both phases. Use the release directories
above for `AMAZON` and `BOOKCROSSING`, the directory containing the pinned
`editions.txt.gz` for `LIBRARY` and an empty output directory for `OUT`.
Only aggregate reports are written. The test command verifies the complete
validation decision again before opening the datasets. The final command
recomputes both decisions without reading any reviews.

```bash
set -euo pipefail
length_study() {
  UV_PYTHON=3.12 uv run --project engine --locked python \
    engine/scripts/evaluate_length.py "$@"
}
length_study --phase validation --amazon "$AMAZON" --workers 4 > "$OUT/validation.json"
length_study --decide --validation "$OUT/validation.json"
```

Only after validation passes, run the following in the same shell.

```bash
length_study --phase test --validation "$OUT/validation.json" --workers 4 \
  --amazon "$AMAZON" --crossing "$BOOKCROSSING" --library "$LIBRARY" > "$OUT/test.json"
length_study --decide --validation "$OUT/validation.json" --test "$OUT/test.json"
```

An existing edition index can replace the dump via `--edition-index FILE`.
The script verifies the exact digest of the compact key-sorted JSON bytes.
Both phases record a fingerprint of the engine and script sources, protocol,
packages, reference files and public releases.
