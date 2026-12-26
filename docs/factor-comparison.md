# Offline reader-factor comparison

`engine/scripts/compare_reader_factors.py` compares fixed collaborative models
on the public Goodbooks-10k development and validation readers. It does not
expose a test phase, access personal data or call a provider. Use the verified
public release with `books.csv`, `ratings.csv`, `tags.csv` and `book_tags.csv`
in one directory. Input hashes are verified by the existing loaders.

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/compare_reader_factors.py \
  "$GOODBOOKS" --readers 100 --bootstrap 500 > "$OUT/factor-comparison.json"
```

The CLI fits item representations from `reference_data`'s training votes and
checks every training reader's partition. It requires its filtered, canonical
book identities to match the pinned reference in order. Trial histories and
pools are drawn separately for development and validation; raw IDs are never
used as reference indices. Each reader has 25 historical ratings and a fixed
pool from the existing study. The pinned reference and reader model must be
available. The report includes release, reference and model digests, seed,
training counts, per-phase coverage and the number of positive next-work edges
from historical works into candidate pools.

The arms are popularity from training counts, mean co-read factor similarity,
BPR, rating-interaction factorization machines, and directed next-work links.
BPR inference uses the same positive/neutral/negative approval mapping and
ridge projection as `CalibratedReader.fit`. FM uses centered historical rating
residuals against public work offsets. Next-work uses the release's approximate
within-reader order; the original Goodbooks ratings lack trustworthy reading
timestamps. Separate BPR and FM controls permute only the historical ratings,
keeping the same history works and candidate pool. Unmatched works receive a
neutral zero score; the match and calibrated-feature counts make coverage
visible. This fallback can affect ordering when score scales differ.

For an additional offline-only experiment, install or otherwise supply exactly
LightGBM 4.7.0 in the environment and pass `--lightgbm`. No dependency is added
to the engine. Two fixed LambdaMART models train on development readers only:
one ranks observed selection against unjudged alternatives using
`CalibratedReader.features` selection features, and one ranks observed 4+ ratings
against lower observed ratings using its response features. Unjudged books are
not disliked ratings. Trees use 70 rounds, 15 leaves, learning rate 0.075,
minimum 160 rows per leaf, L2 12, max bin 95, deterministic mode, one thread
and seed 2612. Readers without informative training pairs are skipped. These
are exploratory model-selection comparisons, not evidence of live utility.
Development tree metrics are in-sample; use validation for an initial
held-out comparison, not for repeated unrecorded tuning.

Reported scores are pre-slate. For each reader the report counts observed 4–5★
and 1–2★ books in the first eight, the number of judged books there, and AUC
for 4+ against lower ratings among judged books. Unjudged books contribute to
neither rating class; they may still be good recommendations. AUC is absent
for a reader without both classes. Means and percentile intervals resample
whole readers; `vs_bpr` reports paired reader-level differences. These
intervals do not account for all dataset or model-selection uncertainty.

A smoke-sized run of the non-tree command with 20 readers per phase and 100
bootstrap draws completed against the verified public release. It matched 2,389
of 2,400 development candidates and 2,394 of 2,400 validation candidates;
the corresponding observed history-to-pool next-work edge counts were 1,074
and 1,367. These tiny samples check execution and coverage, not model quality;
run larger prespecified comparisons and independent evaluations before selection.
The study's retrospective reader histories, exposure selection, score-scale
fallback and public catalog limitations prevent causal or live-satisfaction
claims.
