# Offline rating-pick retrieval study

This experiment compares the full reference retrieval used by **From your
ratings** with BPR-based alternatives. It is not enabled in serving. It uses the
pinned public book reference and reader model, 25 historical Goodbooks ratings
per reader, and only development and validation readers. No personal data,
external provider calls or test cohort are used.

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/compare_rating_picks.py \
  "$GOODBOOKS" --readers 500 --bootstrap 2000 > "$OUT/rating-pick-retrieval.json"
```

Release files are verified by the existing Goodbooks loader; the report includes
release, reference and reader-model digests. Each reader's current retrieval
scores and BPR direction are derived only from their historical ratings. The
BPR projection uses the pinned `CalibratedReader.fit` implementation; its item
factors were trained on the public training partition. The reader-model
calibration weights fit on development readers are not used in this experiment.
Readers without a valid calibrated projection retain current scores in all arms.
Scoring is per reader in chunks and never allocates a reader-by-catalog matrix.

Four fixed candidates are tested on development: BPR-only ordering and BPR
blends of 0.10, 0.25 and 0.50 times the current-score standard deviation. BPR
scores are standardized over finite current candidates. Every alternative
preserves the current scorer's nonfinite exclusions. All arms use the same
`preview_matcher`, disliked-author check, `select_books`, later-volume and format
filters, and distinct-author limit. The public simulation cannot reproduce a
particular installation's private shelves, catalog, mutes or content warnings.

Development selects the challenger with the highest average change in observed
4–5★ hits among those whose average 1–2★ count rises by no more than 0.05 and
whose new-author high-hit count falls by no more than 0.02. If no candidate
passes both guardrails, the highest-high-hit challenger is still named and the
report marks the guardrails as unmet. This rule is exploratory, fixed before
validation, and does not itself establish a worthwhile change. Validation
compares only that frozen challenger with the current method. Neither phase
changes serving behavior.

Metrics are computed on the actual post-filtered top 20: observed 4–5★ and
1–2★ hits, high hits by authors absent from the reader's history, list size,
unique canonical authors, duplicate works, and repeated recognized series.
No later rating is imputed for unjudged suggestions. The report records means,
paired changes and whole-reader 95% bootstrap intervals. Target ratings are a
selected set of books a reader already chose, so these counts are not estimates
of live satisfaction. Series recognition and catalog coverage are imperfect;
bootstrap intervals do not correct exposure bias or model-selection effects.
A separate fresh confirmation and stronger prospective evidence are needed
before any retrieval-policy change.

## Development and validation run

With 500 readers per phase and 2,000 paired bootstrap draws, the development
rule selected `blend_010`; its two mean guardrails passed. The BPR-only arm
reduced development high hits by 0.946 per reader, and the selected blend
reduced them by 0.024 (95% interval −0.052 to +0.002). On validation:

| Post-filtered top 20 | Current | Selected blend | Change [95% interval] |
| --- | ---: | ---: | ---: |
| Observed 4–5★ hits | 1.684 | 1.696 | +0.012 [−0.010, +0.032] |
| Observed 1–2★ hits | 0.096 | 0.100 | +0.004 [0.000, +0.010] |
| 4–5★ hits, new author | 1.242 | 1.254 | +0.012 [−0.008, +0.032] |
| Repeated recognized series | 0.000 | 0.002 | +0.002 [0.000, +0.006] |

All lists had 20 works and 20 distinct canonical authors, with no duplicate
works detected from the returned identity fields. The expanded run also restores
reference ISBNs for the duplicate check. Calibrated projections were available for 497 development and
500 validation readers. Validation high-hit and new-author intervals include
zero, and low hits increased slightly. These results do not justify adding the
challenger to the preview; no serving or cache policy changed. The selected
blend was chosen after looking at the same development set, so its development
interval is descriptive. The validation comparison is separate but remains a
retrospective public-data check, not a fresh confirmation or causal estimate.

The repeated-series case in the first 500 validation readers contained two
works with different authors and a shared recognized series; neither had a
detected later volume, and one had no recognized volume number. The current
preview excludes known later volumes and repeat authors but does not impose a
cross-author series quota. This is an allowed repeated-series case, rather
than a demonstrated violation of its existing later-volume rule.

## Expanded locked-arm check

After the initial 500-reader comparison, we locked `blend_010` and repeated the
comparison on every available development and validation trial:

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/compare_rating_picks.py \
  "$GOODBOOKS" --readers 0 --bootstrap 2000 --locked-arm blend_010 > "$OUT/rating-picks-full.json"
```

The expanded samples include the original 500 readers in each phase, so this is
an exploratory robustness check rather than an independent confirmation. The
run contained 3,265 development and 3,281 validation readers. Calibrated
projections were available for 3,252 and 3,271 respectively.

| Validation, post-filtered top 20 | Current | Locked blend | Change [95% paired interval] |
| --- | ---: | ---: | ---: |
| Observed 4–5★ hits | 1.69765 | 1.69765 | 0.00000 [−0.00975, +0.00914] |
| Observed 1–2★ hits | 0.07254 | 0.07406 | +0.00152 [−0.00061, +0.00366] |
| 4–5★ hits, new author | 1.24413 | 1.24383 | −0.00030 [−0.00915, +0.00823] |
| New-author picks | 16.00731 | 16.00884 | +0.00152 [−0.00975, +0.01311] |
| Repeated recognized series | 0.00152 | 0.00244 | +0.00091 [0.00000, +0.00213] |

No duplicate works were detected in either arm after restoring the reference
ISBNs for the check. Mean unique-author counts equaled mean list sizes in each
arm. The development high-hit change was −0.00398 [−0.01286, +0.00582].
The expanded result reinforces the decision to retain current retrieval; it
cannot establish equivalence or predict live satisfaction.

## Additional development check

One exploratory follow-up shuffled the 3,265 development readers with seed
2612 and reserved 1,632 for refitting calibration, 816 for selection and 817
for a final internal check. It added a standardized adjustment to the existing
retrieval score at scales 0.05, 0.10, 0.20 and 0.40. The four signals were
combined prediction, response alone, selection alone and response relative to
history. The filters stayed fixed and readers with insufficient evidence kept
the original order.

Selection alone at 0.10 looked promising on the 816 readers. It gained
0.0172 high hits, reduced low hits by 0.0012 and gained 0.0147 new-author
high hits. On the remaining 817 readers, high hits fell from 1.6634 to 1.6475,
a change of −0.0159 [−0.0343, +0.0049]. Low hits changed by +0.0024
[−0.0019, +0.0073] and new-author high hits by −0.0208 [−0.0398, −0.0030].
Neither arm produced duplicates. This candidate stopped on development, so
the earlier validation comparison remains the last one for this feature.
