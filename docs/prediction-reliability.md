# Experimental prediction reliability

This offline experiment asks whether reducing a saved LLM prediction's contribution
improves the ordering of observed outcomes for one profile. It is not enabled in
ranking and does not establish a causal effect. No model calls or writes to the
source snapshot occur. The adapter defaults to verified v10 scoring batches and
can also analyze verified v6, v7, v8 and v9 batches. Each run selects one version and excludes
all others. Existing archives without a verified `prediction_policy`
are excluded; a current prediction table cannot establish which model or prompt
produced an earlier impression. The archived policy is the exact provider/model
key, with the configured taste-policy suffix when applicable.

For a standalone private SQLite backup and two precise UTC cutoffs:

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/evaluate_prediction_reliability.py \
  "$SNAPSHOT" --train-cutoff 2026-01-01T00:00:00Z \
  --holdout-cutoff 2026-06-01T00:00:00Z --prediction-policy 'MODEL:taste-v1'
```

The backup is copied into a private temporary directory and removed afterward;
a nonempty WAL is rejected. Keep the snapshot and output private. Reports contain
aggregate counts and metrics, not book names or identifiers. To reproduce an
earlier analysis, set `--scoring-policy` to v6, v7, v8 or v9. The report
records the full policy identifier. The default is `--scoring-policy v10`.

The adapter reconstructs outcomes separately as of each exclusive cutoff, checks
the original exposure, identity, input freshness and scoring batch, and requires
an unchanged replay to match its archive. It uses the first verified exposure of
a work, and excludes previously verified exposures from holdout. Prediction
policy must exactly match the archived candidate record. Each arm keeps the
other prediction component fixed and replays the base score with this component
at full, half or zero strength. Because archived component adjustments are
rounded, the adapter replays conservative rounding endpoints and excludes an arm
if they produce different scores. It does not reconstruct missing predictions,
unknown model lineage, or unshown outcomes.

The choice channel uses explicit binary saves and passes, including legacy
binary `explicit_feedback`; inconsistent or fractional action labels are
excluded. The satisfaction channel
uses explicit ratings of four stars or above versus lower ratings; unrated
completions and DNF are not ratings. DNF reasons are not treated as passes. A
policy is fit only on observations strictly prior to its cutoff, with scoring
capture no later than exposure, and the outcome strictly after exposure. Holdout
scores must have been captured after the training cutoff; holdout outcomes must
be observed before the later cutoff. The reader-specific analysis remains
conditional on feedback and books shown; unverified earlier exposures and
changes to identity or data can still affect selection.

The gate compares same-book, within-run inverse-propensity-weighted AUC, then
averages runs with both classes. It requires 200 distinct paired works, 20 paired
runs, 20 observations in each class, effective sample size 100, and sufficient
variation and coverage of changed scores. Propensities are floored at 0.2.
A whole-run bootstrap uses 1,000 draws and withholds its interval when fewer
than 99% are usable. A half or zero arm must improve AUC by more than 0.005 at
the one-sided 99% lower bound; these fixed comparisons are conservative across
both arms and channels. Half is preferred when both arms pass. If both channels
would be discounted, both remain at full strength because the combined change
was not tested. Sparse, single-class, unverified or inconclusive data preserve
both original multipliers exactly.

The forward report freezes the fitted factors before the holdout. It reports
both paired candidate arms, confidence intervals, coverage and effective sample
size, and a descriptive Brier score for save probabilities. A predicted star
rating is not a probability of four stars. Repeated runs belong to one reader
and are not independent people; run bootstrap intervals do not account for all
serial dependence, exposure bias, evolving preferences or model changes. This
report does not establish improvement for unseen books or other readers.

`ObservationSnapshot`, `fit_policy` and `evaluate_forward` are pure APIs. A
caller must provide identity-verified exact replay scores and outcome state
reconstructed at the snapshot cutoff, including reversals. Reconstructing from
current labels and merely filtering timestamps leaks future information. The
pure API rejects inconsistent action labels, nonfinite values and observations
without the selected scoring-policy identifier. Its `scoring_policy_version`
keyword defaults to v10. Pass `V6_SCORING_POLICY_VERSION`,
`V7_SCORING_POLICY_VERSION`, `V8_SCORING_POLICY_VERSION` or `V9_SCORING_POLICY_VERSION` explicitly to reproduce the corresponding earlier
fitting or forward evaluation. It still trusts the caller to verify
that identifier and the underlying exposure and replay against the archive.
Before any serving integration, capture and version the policy ID, cutoff, fitting data
lineage and factors in scoring evidence; rebuild or invalidate any cache after
feedback, identity correction, deletion, model change and restore. Preserve
restore fencing and replay compatibility. Future integration also needs a
prospective independent-reader evaluation and a separate check for interaction
with existing feedback personalization and slate adjustments.
