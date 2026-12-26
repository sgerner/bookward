# Experimental prolific-reader temporal transfer

This optional offline experiment studies the existing public Amazon Books
5-core **validation** cohort. It is not an independent confirmation: some
readers appeared in earlier v5 studies. It does not use the fresh light-reader
cohort, test phase, personal data, remote providers or GPU. It uses the existing
`amazon(..., 'validation', long_history=True)` loader, which initially requires
at least 274 raw reviews. Thus even the 25- and 100-rating groups are unusually
prolific; they do not represent all readers with 49 or more ratings. Eligibility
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
targets. At least 25 prior distinct works and 24 eligible targets are required;
100- and 250-history groups require that many prior works. Pools and targets
are shared across history sizes for the same reader, although each size has a
different eligible cohort. Metadata comes from the public release snapshot and
may postdate the reviews; this is not a strict historical catalog snapshot.

Stage the validation trials once, preserving the printed digest:

```bash
UV_PYTHON=3.12 uv run --project engine --locked python engine/scripts/evaluate_prolific_transfer.py \
  prepare "$AMAZON" "$OUT/validation-available-day.json" > "$OUT/prepare-receipt.json"
```

The stage contains public catalog and rating sequences but no reader IDs. Such
sequences may still be re-identifiable, so handle the file with care. Once the
local reference versions have been confirmed, score with the printed stage
hash; the command checks the manifest, dates, pool uniqueness, and identity
collisions. It loads local `hashing-768` vectors in small batches and never
allocates a reader-by-catalog matrix:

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
within a chunk. Native versus
stripped history subjects is separately paired. High hits, observed 1–2★ hits,
new-author high and low hits, judged AUC and new-author AUC are reported with
whole-reader paired percentile intervals. An unjudged candidate is not a
negative rating. AUC excludes readers without the relevant observed pair.

These retrospective, selection-conditioned comparisons cannot establish live
utility or a causal effect. The per-reader inventory eliminates targets and
alternatives first observed on or after the boundary day, but it is not the complete historical catalog; reviewed books
and metadata are selective. Longer-history and recent-25 results answer a
within-reader truncation question, not how the reader would behave after
actually forgetting earlier books. Do not treat small slices, repeated tuning,
or the validation cohort as fresh independent confirmation.

## Initial confirmed-hash run

The fixed-2020 pilot had only 2 eligible readers out of 211. The available-day
stage retained **83**, **72** and **38** readers at 25, 100 and 250 prior works;
104 same-boundary-day history events were censored. Its SHA-256 is
`81aff56c75944501067e9315c7f2a385727f749c390faaa640e2941688efd1cb`.
The scored version used reader model `3852e801c08132210b0e75e94ec6470b7052215771380b4f72b903f9b374ea5a`,
Open Library `25596050190d23aca772225bae12c69a283145171f8374a58734cdf10b1c6457`
and Seattle subjects `cc133776f0a7fec1792daf150539ae61e0a39457130044c6aea032061500130f`.
An earlier exploratory run without the Seattle supplement gave high-hit
changes of −0.036, −0.028 and 0.000 on these same three groups.

Native-subject results below are paired v6 minus v5, with 2,000 whole-reader
bootstrap draws. High and low are observed hits per eight slots, not rates.
AUC uses only judged targets; its reader counts are 76, 68 and 36 respectively.

| Prior works | Readers | High-hit change [95% interval] | Low-hit change [95% interval] | New-author high change [95% interval] | Judged AUC change [95% interval] |
| --- | ---: | --- | --- | --- | --- |
| 25 | 83 | −0.036 [−0.217, +0.157] | 0.000 [−0.048, +0.048] | +0.084 [−0.072, +0.229] | −0.0016 [−0.0134, +0.0115] |
| 100 | 72 | +0.028 [−0.097, +0.153] | −0.056 [−0.111, −0.014] | +0.194 [+0.069, +0.319] | −0.0022 [−0.0119, +0.0081] |
| 250 | 38 | −0.053 [−0.237, +0.132] | +0.026 [0.000, +0.079] | +0.053 [−0.053, +0.158] | +0.0028 [−0.0058, +0.0120] |

Within the same 100-history readers, v6 using 100 versus recent 25 gained
0.736 high hits [0.361, 1.083] and 0.125 new-author high hits [−0.167, 0.417].
For the 250-history readers, 250 versus recent 25 gained 0.079 high hits
[−0.526, 0.658] but lost 0.526 new-author high hits [−1.000, −0.105]. These
paired comparisons measure the effect of truncating a fixed history.
Among the 83, 72 and 38 readers, respectively, 445/286, 423/268
and 282/176 candidate/target slots had authors found in older history but not
the most recent 25. They remain **known** for all unfamiliar-author metrics.

With raw history subjects removed, v6 minus v5 high-hit changes were +0.169
[+0.024, +0.325], +0.042 [−0.083, +0.181], and +0.079 [−0.053, +0.211]
for the three groups. At 100 histories, native versus stripped v6 gained
0.236 high hits [−0.042, 0.528] and 0.444 new-author high hits
[0.139, 0.722]. Other slice and low-hit intervals are in the aggregate JSON.
These small, selected groups and multiple exploratory comparisons do not
establish general improvement. In particular, the unfamiliar-author changes
show a potential long-history tradeoff worth independently checking.
