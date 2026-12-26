# Offline outcome analysis

Use a consistent private SQLite backup of **one profile**, outside the checkout.
The command copies this standalone backup into a private temporary directory,
opens the copy in read-only mode, and removes the copy when finished. It rejects
a snapshot with a nonempty WAL; create a consistent SQLite backup rather than
copying a live database. It does not call providers or change scores. It prints aggregate counts and metrics, never book
names or identifiers. The snapshot, terminal output and aggregate report are
sensitive and should stay private; do not commit them.

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/compare_scoring_outcomes.py "$SNAPSHOT"
```

The report checks the archived recommendation exposure, identity, score, input
freshness and scoring batch. It requires a complete v5 batch whose unchanged
replay matches the archive, a scoring capture no later than the impression,
and a reconstructable outcome strictly later than the impression. Missing,
erased, stale, inconsistent and unverified evidence is excluded and counted by
reason. It selects the earliest qualifying impression for each book identity
within each outcome. The extraction function `extract_observations(con, rows)`
returns private event-level rows and exclusion counts for offline research; its
output contains identifiers and must not be published. It is an analysis
interface, not an automatic weight-training pipeline.

Three outcomes are distinct:

- `save_vs_pass` compares explicit saves and passes. Opens, neutral decisions
  and silence are not passes.
- `completion_vs_dnf` compares recorded completed reads, including unrated
  completions, against taste-relevant DNF events. A pass is not a DNF. This
  describes the selected books that were read or abandoned, not all books.
- `rating_4plus` compares recorded ratings of at least four stars with lower
  ratings. Unrated reads are not negative ratings. Ratings measure enjoyment
  only among books the reader chose to rate.

Each reports the original v4 and v5 base-score ordering on the same verified
books. For optional paid predictions, the script replays copies of the same
archived candidate inputs after switching off the rating component, save
component, or both. It preserves the archived component values, clipping,
source weights, and provider vectors; it does not recompute prediction centers
or query a model. `rating` and `save` compare each component alone with neither;
`joint` compares both with neither. `rating_given_save` and
`save_given_rating` measure each marginal component with the other present.
These are base-score ablations, not alternative served slates: shelf boosts,
interaction changes, fatigue, reranking and variety are outside their scope.

Every comparison uses the same observed books on both sides. Rating-only and
save-only comparisons require the corresponding archived prediction and
separate adjustment; joint and conditional comparisons require both. Component
values must reproduce the archived clipped total within rounding tolerance.
Older or incomplete archives can still contribute to v4/v5 but not an
unverifiable ablation. Coverage counts reveal these selection differences. The outcome coverage counts
include impressions without a recorded outcome, which are never treated as negatives.
The prediction diagnostics report weighted mean prediction, observed positive
rate and effective sample size; for save probability they also report Brier
score. Rating predictions are stars, not probabilities of a four-star rating,
so the report instead gives mean predicted stars by observed rating class.
These diagnostics are conditional on recorded outcomes and prediction coverage.

Estimates are withheld below 20 runs, 200 labeled impressions, 20 positives or
20 negatives. Above those floors, AUC uses confidence and inverse propensity
weights with a 0.2 propensity floor; the floor count is reported. The paired
95% percentile interval resamples whole recommendation runs 1,000 times with
seed 2612, preserving both score variants and the same books in each draw. It
is withheld if fewer than 95% of draws contain both classes. These floors do
not guarantee precision; repeated runs from one reader are dependent and the
interval does not capture all dependence or uncertainty about other readers.

This is retrospective observational evidence for books already shown to one
reader. Scores affect exposure; recorded propensities and their floor do not
remove that selection bias. Choices, ratings, completion and prediction
coverage can be selective, and settings, preferences and catalog inventory can
change over time. Cached predictions may have been generated from earlier
profiles; their original training data and timing cannot be established from
this report. A difference in these metrics is not a causal effect or an estimate
for unseen books. Shared weight changes need independent readers and stronger
prospective evaluation.
