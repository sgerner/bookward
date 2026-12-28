# Do descriptions of past reads improve recommendations?

Test a bounded adjustment to v10 for at least 25 distinct rated works.
Evaluate the default local matcher and FastEmbed BGE-small separately.
Neither backend can qualify the other. This study changes no live scores.
All model choices used development data only. The comparison includes
no private feedback, LLM scores, publication-era features or paid calls.

## Evaluation population

Use the pinned Amazon Books and Kindle releases and the first byte of
the existing reader hash. Assign 0–50 to development. Discard 51–101,
already evaluated in previous validations. Split the unopened test
remainders of the [earlier reviewer](established-reader-study.md) and
[length](length-study.md) studies before grouping. Use 102–152 for
validation and 153–255 for the final test. Only a passing validation
with matching inputs can unlock a backend's test. Stop after any
failure. Do not alter this protocol or the code between phases.

* Earlier reviewers form the primary comparison. Require 49–273 reviews
  in both filtered and unfiltered Books, with fewer than 24 since 2018
  in each. Use unfiltered events to find prior editions. Independence
  from older filtered comparisons assumes the documented 2018 cutoff.
* Incomplete coverage uses 49–273 unfiltered Books events, at least 24
  since 2018, fewer than 49 filtered events and fewer than 49 distinct
  usable product IDs. For both panels use the last 12 distinct works,
  remove history on their first UTC day and group ten readers per pool.
* Reuse the Books, Books-blocked and Kindle-blocked eligibility rules
  from the length study. Require 25 distinct prior works, eight later
  targets and a strict UTC day boundary. Group eight readers per pool.
  Blocked groups depend on limited coverage of later products in the
  2019 inventory, so present their results separately.

Exclude unresolved prior works in the other format and reject known
target collisions across formats or between participants in a pool.
Report losses during selection. A reader contributes only to one panel.
Titles can recur between pools. These accounts may have contributed
to public inventory counts. The metadata is retrospective, some peer
titles can postdate the reader's cutoff and prolific reviewers need
not represent all Bookward readers.

## Scoring and comparisons

Every reader sees the same candidate pool across arms. Retain v10
diversification and stable tie order. Unreviewed books count as neither
successes nor dislikes. High means four or five stars and low means one
or two. Use only reviewed books in each reader's AUC. Compare high
against other ratings and separately compare ratings above two against
low ratings. Count unfamiliar-author highs both in the mixed page and
after filtering to unfamiliar authors. Peer-adjusted high hits subtract
the average number of this reader's high targets retrieved for other
readers using the same pool.

The challenger interpolates 30% toward the local raw score, with zero
interpolation effect on the local backend. It recovers some direct
preference evidence on sparse listings and adds half the negative
part of the community adjustment. The sparse-listing term uses the
estimated score above neutral for a typical match, weighted by missing
text confidence, plus half the unrecovered direct preference evidence
outside exact reference works. Clip this term to ±6 and multiply by
0.45 locally or 0.7 for BGE.

For synopsis evidence use the 128 most recent rated works at most.
The baseline still uses the full history. Mask approximately 35% of
history descriptions by deterministic product hash. Amazon blurbs
stand in for verified synopses, so this measures potential benefit
under simulated coverage. Compare the reader's ratings of similar
descriptions using the nearest match and a ridge fit with penalty 1.5.
Limit the contribution to four points scaled by text confidence and
skip exact reference works. Cap the total change at ±6 before v10
rounding. Compare the full change with v10, with the same adjustment
without synopsis evidence, and with the synopsis ratings shuffled or
replaced by choice alone. The last two controls leave v10 ratings intact.
Development included many weight, masking and feature comparisons.
All numeric margins below were selected before validation.

## Decision rules

Use 2,000 paired bootstrap draws over complete groups and 95% intervals.
All deltas below are challenger minus comparator per reader. The default
comparator is v10. Require the following in both phases.

* Earlier needs 70 validation groups, 450 readers supporting high AUC
  and 250 supporting avoidance AUC. Double support minima on test.
  High hits and peer-adjusted high hits must each gain at least 0.04
  with positive lower bounds. Neither unfamiliar-author high count may
  decline. Extra lows must be at most 0.012 and at most one eighth of
  the high gain, with upper bound at most 0.025.
* Both AUC estimates must be nonnegative with lower bounds at least
  −0.015. Against each of shuffled and choice-only synopsis ratings,
  at least one AUC delta must be positive and neither below −0.005.
  High hits must improve over removing synopsis evidence.
* Require 8, 10, 10 and 55 complete validation groups respectively in
  incomplete, Books, Books-blocked and Kindle-blocked. Double each
  minimum on test. Veto a negative upper bound on high or unfamiliar
  high hits, a low-hit lower bound above 0.012, or an AUC decline
  exceeding 0.01 with a negative upper bound in any such panel.
  Require positive reader-weighted aggregate transfer gains in both high hits and
  unfamiliar-author high hits.

These safety checks can miss harm in small groups. They do not prove
noninferiority or distinguish the effect of every component.

## Reproduction

Use the protocol commit and the [pinned Amazon files](reader-ranking.md#reproduction).
Set AMAZON to that directory, BGE to the verified offline FastEmbed
snapshot directory and OUT to a private directory for reports and
temporary data. The cache contains review sequences. Keep it local
and delete it after evaluation. Run sequentially for each backend
to reuse the same sample. Run test only after a passing validation
for that backend.

```bash
set -eu
umask 077
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 HF_HUB_OFFLINE=1 PYTHONHASHSEED=0
backend=local  # or bge
runner=(uv run --project engine --locked python engine/scripts/evaluate_mature.py
        --amazon "$AMAZON" --backend "$backend" --bge-cache "$BGE"
        --cache "$OUT/vectors" --sample-cache "$OUT/samples")
"${runner[@]}" --phase validation --output "$OUT/$backend-validation.json"
"${runner[@]}" --phase test --validation "$OUT/$backend-validation.json" \
  --output "$OUT/$backend-test.json"
```
