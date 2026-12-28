# Can two to six rated books predict the next two?

## Decision to freeze

Evaluate one change to v10 for profiles with two through six distinct rated
works after removal of the candidate's own identity. Require all four public
reference files and rating preferences. Keep every other profile on the
current rule. The study flag defaults off. No new embedding model, training
on live libraries or provider calls outside the local machine.

Evaluate the existing 768-dimensional local hashing encoder, FastEmbed
BAAI/bge-small-en-v1.5 (384), and the two existing Ollama
qwen3-embedding variants (0.6b at 1024 and 4b at 2560). Each must qualify
on its own. A pass cannot qualify another model, a user with fewer than
two ratings or an installation with community data disabled.

Development included several title, author and community combinations,
different scale factors, clips, rating weights and the existing single-format
development samples. There were 579 primary groups, 192 transfer groups and
18 groups with six prior ratings in the final local development draw.
Development informed both the choice of rule and the margins below.
One extra low hit versus rotated ratings in 34,740 readers motivated a
small tolerance alongside a stronger preference requirement. No development
result counts as confirmation.

## Population and inventory

Use the release hashes and account partition from the other Amazon studies.
The first byte of the reader hash selects development below 51, validation
from 51 through 101 and test from 102. Use the same partition across both
formats. Verify the two unfiltered releases, their two metadata files and
the filtered Books release. Require no selected account in filtered Books.

* **Primary** uses every account with two to four raw reviews in each
  unfiltered release. **Transfer** uses one review in one release and
  three or four in the other. Take the lowest reader hashes up to 24,000
  for transfer in development and validation, 48,000 in test. These
  accounts were outside the prior judged samples. Works and accounts
  may already have contributed to inventories or aggregate data.
* Require title and author for every event. Clean common format suffixes
  from titles and format labels from categories and descriptions. Keep
  product identifiers across releases and ISBNs for collision checks,
  then remove ISBNs from the scoring inputs. Require distinct works under
  the serving identity matcher, a product ID check ignoring format and
  a supplemental normalized title and author-surname check that also
  trims a few marketing subtitles. Reject the account on any repeat.
* Sort by review time with an item-hash tie break. The last two reviews
  are the targets. Every earlier review must be on a strictly earlier
  UTC day than either target. Both targets can be on one day. Group by
  panel, history length and number of Kindle targets. Within a group
  order by first target time then reader hash. Greedily fill blocks of
  60 accounts. Skip an account if a target overlaps any other history
  or target or its history overlaps any other target. Drop incomplete
  remainders. A shared pool is the 120 targets in item-hash order.
  Do not use ratings for selection or ordering of pools.
* **Sparse** reuses 90 primary blocks in validation and 180 in test
  sampled without replacement with Python seed 373801. Hide history
  listing subjects and set candidate identity confidence to 0.85.
  Candidate categories and reference data remain. In the other panels
  use listing subjects for history and confidence 1.0. History vectors
  always use title and author. Apply the serving document function to
  candidate listings.

These are retrospective reviews of a selected group using both formats.
Counts condition on lifetime activity, the metadata can be newer than
the reviews, and peers' targets may postdate the current reader's cutoff.
Common works can be lost to collision checks. Alternate editions, residual
format cues and missing metadata can still bias these comparisons. The
pooled results cannot estimate save rates or establish generalization to
single-format readers, large inventories or catalogs with less evidence.

## Scoring

Score the same pool under v10 and the challenger. Keep v10's local
personal-confidence recovery and the standard BGE adjustment where they
apply. Omit publication era for lack of reliable dates. Use equal source
weights and no interactive or language-model adjustment. Break score
ties by the fixed pool order, then run the usual discovery diversity
pass. Measure the first eight slots.

For each prior work use title words and word pairs, exact author keys and
topics from exact catalog matches. Do not feed past listing subjects or
synopses into this new term. Use Find similar's normalized features for a
candidate, including its category labels and at most 600 description
characters. The text weights are 1 for title, 0.35 for labels and 0.9 for
description before normalization. The additional title, topic and author
dot products have weights 0.2, 0.17 and 0.5. No inventory frequency or
other candidate enters the calculation.

Add twice a limited community affinity to the direct overlap. With both
items matched to works, or either unmatched, this affinity is zero.
Otherwise use the positive part of the co-reading vector dot product
times 0.25 for a work and an author or 0.125 for two author matches.
Multiply each prior work's contribution by (stars − 2.5) / 2 clipped to
[−0.5, 1]. Multiply the sum by 50 divided by the square root of remaining
history size, clip to ±12, round to six places and scale by candidate
identity confidence. This replaces just the v10 extra word confirmation
where that term was active. The new term may also apply to matched works.

Use three controls on the primary panel. **Direct** removes only the
community affinity. **Rotated** shifts the rating weights by one within
each reader's prepared profile. **Neutral** gives every work weight 0.75
(the four-star weight). All preserve v10's other uses of the true history
and the challenger's treatment of the old confirmation term. Ratings
that are all equal provide no contrast against rotation.

## Measures and gates

All differences subtract the comparator from the challenger. Count hits
per reader among the first eight. High means four or five stars and low
means one or two. Net subtracts low from high. The remaining 118 items
are unjudged. High and low shares use total judged hits as denominator,
including three stars. For peer-adjusted high, subtract from each high
target's hit indicator the fraction of the 59 other readers who received
that target. Count unfamiliar-author high hits in the regular page and
also after restricting the pool to unfamiliar authors before diversity.
Same and switched compare each target's format with the last history item.

For preference AUC compare the two targets using pre-diversity scores,
counting ties as half, among readers with one high and one other target.
For avoidance AUC compare one low against one non-low. Also compare stars
of the first pick after restricting the pool to the two judged titles.
These measurements condition on both titles having been reviewed.

Use 2,000 paired whole-block bootstrap draws (NumPy seed 3738) for
percentile 95% intervals, recomputing denominators on each draw. Require
at least 1,980 valid draws on comparisons used for decisions. Blocks
can share works. Intervals ignore development selection, repeated works
across blocks and multiple comparisons. The following are adoption
thresholds, not simultaneous confidence guarantees.

1. In validation require at least 450 primary groups, 150 transfer groups,
   260 primary groups at lengths 2–3 and 160 at lengths 4–6, with at
   least eight for each individual length. Require the full raw transfer
   draw and sparse sample. Require 4,500 preference and 2,250 avoidance
   comparisons on primary and 400 and 200 each on transfer, sparse and
   each of the two pooled length ranges. Double every support count for
   test except the number of bootstrap draws.
2. On primary, transfer, sparse and both pooled ranges require positive
   changes versus v10 in high, peer-adjusted high, net and regular
   unfamiliar-author high. Veto when the lower endpoint for low exceeds
   0.008 or for low share exceeds 0.005. Veto a loss greater than 0.01
   with upper endpoint below zero in either AUC or first-pick stars.
   Also require strictly positive lower endpoints for transfer high and
   peer-adjusted high.
3. At each individual primary history length veto an upper endpoint
   below zero for high or regular unfamiliar-author high, or a lower
   endpoint above 0.010 for low. Small cells cannot establish a benefit.
4. On primary require at least +0.020 high and peer-adjusted high
   versus v10, with positive lower endpoints for those two measures,
   net and regular unfamiliar-author high. Require positive changes for
   high after unfamiliar-author filtering, each target format and both
   same and switched formats. Low may rise by at most 0.008 and at most
   a sixth of the high gain. Its upper endpoint must be at most 0.012,
   and that of low share at most 0.010. Require at least one nonnegative
   AUC change, neither below −0.003, and lower endpoints of both AUC
   changes and first-pick stars of at least −0.012.
5. On primary require positive lower endpoints for both high and
   peer-adjusted high versus direct. Against **each** rating control
   require at least +0.002 on one AUC, neither below −0.003, and an
   upper endpoint of at most +0.004 for low. Require no more low hits
   than neutral and at most +0.001 versus rotated.

Run validation once per backend. Open that backend's test only after a
passing validation with matching inputs. Apply all gates again on test.
No pooling across backends or changing the rule after inspecting validation.
A failed backend stays on v10. The same readers are used across encoders.

## Reproduction

At the protocol commit use Python 3.12 with the locked engine environment
and the public review releases listed in `reader_model_data.py` and
`evaluate_reader_ranking.py`. Set `AMAZON` to their directory,
`CACHE` to private scratch space and `OUT` to an empty report directory.
Use `BGE` for the pinned offline model directory and `PORT` for the local
Ollama server containing the pinned model. Use one of `local`, `bge`,
`small` and `qwen` for `BACKEND`. The cache, metadata downloads and
Ollama daemon are separate from the running app.

```bash
set -eu
export PYTHONHASHSEED=0 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
export HF_HUB_OFFLINE=1
evaluate() {
  uv run --project engine --locked python engine/scripts/evaluate_dual_format.py \
    --amazon "$AMAZON" --backend "$BACKEND" --workers 6 --cache "$CACHE" \
    --bge-cache "${BGE:-.}" --ollama-port "${PORT:-11434}" "$@"
}
evaluate --phase validation --output "$OUT/$BACKEND-validation.json"
evaluate --phase test --validation "$OUT/$BACKEND-validation.json" \
  --output "$OUT/$BACKEND-test.json"
```

Reports record the study, release, model, protocol and sample digests.
A negative decision writes a report and exits with status 1. A transport
or runtime failure may resume unchanged inputs using the original cache.
Only complete blocks and embedding batches with matching fingerprints
can be reused. Keep the code at this commit through both phases.
