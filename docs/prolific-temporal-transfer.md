# Experimental prolific-reader temporal transfer

This optional offline experiment studies the existing public Amazon Books
5-core **validation** cohort. Some readers appeared in earlier v5 studies.
These groups serve as regression checks. It does not use the fresh light-reader
cohort, test phase, personal data, remote providers or GPU. It uses the existing
`amazon(..., 'validation', long_history=True)` loader, which initially requires
at least 274 raw reviews. Thus even the 25- and 100-rating groups are unusually
prolific. They do not represent all readers with 49 or more ratings. Eligibility
also depends on having enough later observed reviews.

The public release is checked by the existing loader's digests. A preliminary
fixed 2020 boundary with a 2019 inventory produced only two eligible readers,
so it was insufficient. The sliding protocol instead chooses each reader's
latest boundary that leaves 24 later distinct targets already observed in the
validation cohort before the boundary's UTC day. Same-day earlier reviews are
censored from history. All 96 frequency-sampled unjudged alternatives must
also have been observed before that day. All of that reader's earlier known
works are excluded from the alternative pool, even in a recent-25 arm.
The day boundary prevents splitting a calendar day between history and
targets. At least 25 prior distinct works and 24 eligible targets are required.
The 100- and 250-history groups require that many prior works. Pools and targets
are shared across history sizes for the same reader, although each size has a
different eligible cohort. Metadata comes from the public release snapshot and
may postdate the reviews.

Stage the validation trials once and save the printed digest.

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/evaluate_prolific_transfer.py \
  prepare "$AMAZON" "$OUT/validation-available-day.json" > "$OUT/prepare-receipt.json"
```

The stage contains public catalog and rating sequences but no reader IDs. Such
sequences may still be re-identifiable, so handle the file with care. Once the
local reference versions have been confirmed, score with the printed stage
hash. The command checks the manifest, dates, pool uniqueness, and identity
collisions. It loads local `hashing-768` vectors in small batches and never
allocates a reader-by-catalog matrix.

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/evaluate_prolific_transfer.py \
  score "$OUT/validation-available-day.json" --stage-sha256 "$STAGE_SHA256" \
  --chunk 16 --bootstrap 2000 > "$RESULTS/prolific-validation.json"
```

The report records the stage digest and pinned public reference hashes. For
25, 100 and 250 prior ratings, it compares pre-slate AUC and the existing
slate stage's top-eight metrics as implemented by `evaluate_reader_model`.
It repeats the comparison with the raw history subjects removed while leaving
candidate metadata and any independently matched public catalog evidence intact.
This is not a no-topic or no-catalog ablation. For each 100/250 group it
also compares the full history with that same reader's most recent 25 ratings,
using the same candidates and outcomes. Unfamiliar-author status uses the
entire available pre-boundary history in every arm, including works older than
the scored 100 or 250. The report counts candidate and target slots whose
authors occur in older history but not the most recent 25. Both arms reuse the
same reference objects and the same cached local vector for each shared work
within a chunk. Each interval resamples whole readers. Unjudged books
count toward pool size and remain unrated. Only readers with both high and
lower ratings among the judged books contribute to high-rating AUC.

## Results with the selected policy

The available-day stage retained **83**, **72** and **38** readers at 25,
100 and 250 prior works. It excluded 104 prior ratings on the boundary
day. The stage SHA-256 was
`81aff56c75944501067e9315c7f2a385727f749c390faaa640e2941688efd1cb`.
This run used [the same four reference files](reader-model-study.md#locked-confirmation-plan)
as the main study, with the repeated-author adjustment.

The table compares v6 with v5 on identical pools and native subjects.
Changes in observed 4–5 star and 1–2 star hits are per eight slots.
Intervals use 2,000 paired bootstrap draws. AUC includes 76, 68 and 36
readers respectively.

| Prior works | Readers | High-hit change [95% interval] | Low-hit change [95% interval] | New-author high change [95% interval] | Judged AUC change [95% interval] |
| --- | ---: | --- | --- | --- | --- |
| 25 | 83 | −0.036 [−0.217, +0.157] | 0.000 [−0.048, +0.048] | +0.084 [−0.072, +0.229] | −0.0013 [−0.0131, +0.0116] |
| 100 | 72 | +0.056 [−0.069, +0.181] | −0.056 [−0.111, −0.014] | +0.194 [+0.069, +0.319] | −0.0015 [−0.0112, +0.0087] |
| 250 | 38 | −0.026 [−0.211, +0.132] | +0.026 [0.000, +0.079] | +0.053 [−0.053, +0.158] | +0.0038 [−0.0044, +0.0124] |

For the same readers using v6, retaining 100 works instead of the latest
25 gained 0.764 high hits [0.389, 1.097] and 0.125 new-author high hits
[−0.167, 0.417]. Retaining 250 gained 0.105 high hits [−0.501, 0.684] and
lost 0.526 new-author high hits [−1.000, −0.105]. These comparisons measure
what changes when the engine sees less of the same history. An author
seen only before the latest 25 remains familiar in both arms. Such authors
accounted for 445, 423 and 282 candidate slots in the three groups,
including 286, 268 and 176 judged targets.

With raw history subjects removed, the v6 changes in high hits were
+0.169 [+0.024, +0.325], +0.083 [−0.056, +0.236] and +0.132 [−0.026, +0.289].
For the 100-work group, supplying those subjects to v6 gained 0.222
high hits [−0.069, +0.528] and 0.458 new-author high hits [+0.153, +0.736].
The small samples, many comparisons and later metadata limit what can
be inferred about discovery for other readers. See the separate
[long-history Kindle check](long-discovery.md).
