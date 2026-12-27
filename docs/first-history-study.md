# Calibrating the first three book ratings

When two books share even one word, the nearest-neighbor average can
give the full weight of a five-star rating to a very weak match. In a
library with one rating, that average equals the rating for any positive
overlap. This study tests a smaller contribution from weak matches and
two compensating adjustments to existing evidence. It uses the default
local exact-word scorer. It requires no neural model or network service.

This is the specification before inspecting validation or test outcomes.
All development panels are tuning data, including early pilots that
unnecessarily excluded short Books accounts from the filtered release.
We tried removing the neighbor average, several ways to weight it by
similarity, and different strengths of direct and public evidence. We
selected one bounded combination. The controls are for attribution. We
will keep v10 if the combination fails, without substituting a control
or selecting a winning history length.

## Policies

Score the same 40 or 60 works for every reader in a group. Use v10 with
the local matcher and full community reference, except in the explicit
opt-out check. As in the [earlier short-history study](short-history-study.md),
omit publication era, private actions, exposure effects and LLM adjustments.
Diversify each ranking independently using the same candidate vectors.
Change only these terms when one to three distinct rated works remain
after removing the candidate's own history.

1. **Word match.** Call the existing nearest-neighbor star average
   `a` and the largest remaining exact-word cosine `c`. Replace that
   average with `3 + min(1, 5c) × (a − 3)`. With no positive overlap
   the average stays at three. The existing positive and negative
   similarities, author term, kernel and recency contributions remain.
2. **Personal evidence.** For a candidate without an exact reference
   work match, let `g = max(0, identity confidence − text confidence)`.
   Give the first six points in either direction of combined preference
   and interest evidence an additional weight of
   `min(g, 0.5g + 0.125 × identity confidence)`. This cannot restore
   more than the discount caused by sparse text. It contributes nothing
   when identity confidence is missing.
3. **Reference evidence.** Take the work or author adjustment after
   confidence weighting. Increase its magnitude by 40%, staying within
   the original ±22 for a work and ±6 for an author. Keep a stronger
   archived estimate unchanged. Limit the difference to −3 through +2
   and multiply that difference by identity confidence, or zero if
   missing. The calibrated reader model needs at least five exact
   matches, so it cannot fire in these panels. External catalog averages
   are a separate signal and are absent here.

The four native arms are v10, step 1 alone (`word`), steps 1 and 2
(`personal`) and all three (`challenger`). Stress and transfer
comparisons use only v10 and the challenger. When the references are
off, no community adjustment is available in either arm.

## Participants and sampling

Use the pinned [Amazon Books and Kindle releases](reader-ranking.md#reproduction)
and existing review partitions. The first byte of SHA-256 over
`reader-ranking-v1:` and account ID assigns 0–50 to development,
51–101 to validation and 102–255 to test. Sort reviews by timestamp with
a book-key hash tie break. The history must end on an earlier UTC day
than the first later review. Require all works to be distinct and have
title and author metadata. Neither star values nor scores enter selection.

| Raw reviews | Prior | Judged | Further condition | Role |
| ---: | ---: | ---: | --- | --- |
| 3 | 1 | 2 | None | Primary |
| 4 | 2 | 2 | None | Primary |
| 6 | 3 | 3 | One to four or all six events before 2020 | Primary |
| 5 | 3 | 2 | Both targets on the same UTC day | Safety |

The earlier cold study required the last two reviews on different days.
The six-review rule excludes both the light and recent participant groups.
The other earlier studies required more reviews. Accounts may still have
contributed to aggregate inventories. The panels condition on eventual
review count. They represent light reviewers, including some who batch
reviews. They cannot establish the effect on a large library imported
in stages.

Within each format and size, take the smallest account hashes that meet
the time and size conditions. The caps are 48,000 in development, 60,000
in validation and 180,000 in test. Then exclude accounts appearing in the
other unfiltered category. We also check for 49 or more filtered Books
reviews as a backstop. Because the filtered release is a subset of the
unfiltered one, that check should exclude no additional readers.
Development retains at most 12,000 survivors. Validation and test keep
every survivor. Only then apply metadata coverage and distinctness checks.

Sort by the first target timestamp and stable account key. Greedily form
groups of 20. Use the same identity matcher for history and pool checks,
including title variants and available ISBNs. Skip a reader if any
target collides with another target or a peer history, in either direction.
Drop the final incomplete group. The common pool contains all 40 or 60
targets ordered by book-key hash. Each person supplies two or three
judgments. Other works are unknown. A peer target can postdate the reader's
cutoff. The inventory, later metadata crawl and library subject catalogs
make this a retrospective comparison.

For each of the six primary panels sample up to 120 complete groups with
seed 19621. Use the same sample for four separate checks.

- **No reference** removes all community files.
- **Sparse** hides historical subject tags, retains candidate genres and
  assigns candidate identity confidence 0.85 instead of one.
- **Masked** removes descriptions on roughly half the books. The first
  byte of SHA-256 over `hide-v1:` and the book key must be below 128.
- **Permuted** replaces the reader's stars in history order with those of
  the next reader in the group, wrapping around at the end. A single
  rating has no nontrivial within-reader shuffle. This is diagnostic only.

If validation passes, run a separate transfer check in test on
Book-Crossing accounts with exactly three, four or six explicit ratings.
Earlier comparisons required at least seven. Ignore zeroes, halve
ratings and use a different deterministic hash order for each reader.
Attach canonical ISBNs before deduplication. Use the same history and
group sizes as above, without dates, time restrictions or descriptions.
This tests an older, sparse catalog without assuming the order is
chronological.

## Endpoints and decisions

Compute high (at least four stars), low (at most two) and net (high minus
low) hits in the first eight. For peer-adjusted high hits subtract from
each high hit indicator the fraction of the other 19 readers showing
that book in their own first eight. Measure high hits by unfamiliar authors
both on that page and after removing all familiar authors and diversifying
again. Also report the fraction of lows among judged slots and the stars
of the first pick when ranking only the judged books.

High AUC compares each reader's highs against their lower ratings using
the scores before diversification. Avoid-low AUC compares ratings of at
least 2.5 with lower ratings. Both give half credit for ties and require
both classes. Use paired percentile 95% intervals from 2,000 resamples
of complete groups. Weight the six primary panels equally, drawing groups
independently within each. Report the panels separately. Bias from tuning,
review selection and books repeated across groups is outside the intervals.

Require all of the following in validation and again in test. Every effect
is challenger minus v10 unless specified.

1. Equal-panel high hits must improve by at least 0.012 per page and
   high AUC by at least 0.002. Both lower bounds must be positive,
   as must the lower bounds on net, peer-adjusted high and both
   unfamiliar-author high measures.
2. Equal-panel low hits may rise by at most 0.004 with upper bound
   at most 0.006. Avoid-low AUC and first-pick stars must be nonnegative
   in change, with lower bounds at least −0.006 and −0.005 respectively.
3. Require a positive lower bound for high hits over word adjustment
   alone. Against the personal arm require positive high AUC change,
   nonnegative avoid-low AUC change and high hits change at least
   −0.020, on point estimates. This checks the tradeoff from increasing
   the weight of public evidence.
4. In every primary panel require strictly positive high, net and
   peer-adjusted high changes. Require low hits at most +0.008, high
   AUC at least −0.006, avoid-low AUC at least −0.012, first-pick stars
   at least −0.010 and both unfamiliar-author measures at least −0.002.
5. Across primary, stress, safety and transfer panels, except the
   permuted diagnostic, veto any upper bound below −0.005 for high,
   peer-adjusted high, either unfamiliar-author measure or first-pick
   stars, or below −0.002 for either AUC. Veto any low hit lower bound
   above +0.005 or low fraction lower bound above +0.003. Passing a
   veto does not establish noninferiority.
6. Require every comparison with complete groups, at least 80 groups
   per primary or stress panel and eight per safety or transfer panel.
   Require 200 high AUC and 80 avoid-low AUC readers per primary or
   stress panel, or 20 and ten elsewhere, excluding the permuted
   diagnostic. Each required interval needs at least 1,980 usable draws.

## Reproduction

Use a clean checkout at a single revision and the pinned data directories
above. The script verifies source, protocol, package and release fingerprints
and writes only aggregate reports. A failed decision exits with status one.

```bash
set -euo pipefail
first_history() {
  UV_PYTHON=3.12 uv run --project engine --locked python \
    engine/scripts/evaluate_first_history.py "$@"
}
first_history --phase validation --amazon "$AMAZON" --workers 4 > "$OUT/validation.json"
first_history --decide --validation "$OUT/validation.json"
```

Only after that passes, run the following in the same shell.

```bash
first_history --phase test --validation "$OUT/validation.json" --workers 4 \
  --amazon "$AMAZON" --crossing "$BOOKCROSSING" > "$OUT/test.json"
first_history --decide --validation "$OUT/validation.json" --test "$OUT/test.json"
```
