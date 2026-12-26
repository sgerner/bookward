# Experimental interest coverage

This standalone experiment is not enabled in Discover. It starts with the
existing v4 slate and can swap at most one book from just beyond the first eight
into that prefix. It never adds a book or changes a score. The earlier
[frozen-prefix k=3 study](recommendation-experiments.md#ranking-synergy-2026-10-01--metadata-vectors-and-exact-templates)
showed weaker global discrimination and did not establish slate utility. This
subject-based experiment is a different hypothesis, not evidence that the
previous model succeeded.

The caller supplies an explicitly vetted list of specific subject labels.
The experiment filters out broad genres, and requires each proposed interest to
appear on at least two distinct liked works by different authors. Duplicate work
identities are discarded, including conflicting ratings. Subjects sharing a
supporting work or author are ambiguous and cannot establish separate interests.
No supported pair, insufficient evidence, or ambiguous top-eight labels leaves
the slate unchanged. Identity and metadata must be verified upstream; this
module does not infer interests from missing evidence or fetch vectors.

A promotion must represent a supported interest absent from the top eight and
replace a book whose supported interest appears at least three times. The
incoming author and series must differ from the evidence for its interest.
Scores must be present and within two points; the swap moves each book at most
three positions from v4. It also must not introduce author, series, source or
known near-duplicate conflicts in the top eight, nor increase the existing v4
conflict counts. Cached vectors can detect near duplicates; absent, invalid or
incompatible vectors are unknown and do not establish similarity. A book can
still be redundant when a vector is missing. Existing filters must be applied
before calling this function.

Pass `original_positions` as a complete ID-to-position map of the order before
v4 to enforce v4's six-position limit across both passes. Without this optional
map only the additional three-position bound relative to the v4 slate is
checked. Invalid maps leave the order unchanged. Keep this map and original
candidate inputs as part of any future integration's replay evidence.

`rerank_interest_coverage(v4_items, history, vetted_subjects=..., candidate_vectors=..., original_positions=...)`
returns a copied slate and diagnostics. When applied, diagnostics contain a
bounded move record with the affected prefix's identities, scores, authors,
series and source fields. `replay_interest_coverage(move, v4_items)` verifies
that prefix and replays the swap without history or vectors. This record can
contain private book identities and must be protected as recommendation evidence.
Replay verifies the captured decision, not whether current history, filters or
vectors would make the same decision. The caller must also authenticate the
archive and preserve its versioned inputs and original-position fence.

## Cached-vector alternative

`rerank_vector_interest_coverage(base_items, history, history_vectors,
candidate_vectors, original_positions=...)` is a separate pure experiment.
It infers a small set of interests from cached vectors for independently liked
reads rated 4 or 5. Each cluster needs two supporting books by different
authors. Duplicate work identities are removed, up to 240 recent history rows
are considered, and an interest is discarded when its centroid is weak,
ambiguous with another centroid, or too close to a low-rated read. Missing or
invalid vectors produce abstentions.

Candidate vectors are assigned only when one supported interest is a clear,
strong match. The pass can make one swap from outside the top eight to an
uncovered interest already visible in the tail. The incoming score can trail
the outgoing score by at most two points and move at most three positions in
the current slate. Author and work identity checks are hard; the move cannot
increase the existing slate's author, series, source, or near-duplicate
conflict counts. It does not add candidates, call a model, or change scores.

When the input order already includes the v4 diversity pass, pass
`original_positions` from the scored order immediately before that pass. A map
computed from the already-diversified slate cannot enforce the combined
displacement cap. The function checks both the v4 six-position limit against
that original order and the experiment's three-position limit relative to its
input slate. Invalid or stale maps leave the slate unchanged. The bounded replay
record stores only the affected prefix's identities and normalized-vector
fingerprints, plus the swap positions; `replay_vector_interest_coverage` checks
those values and the original-position fence without history. The identities in
the replay prefix remain private recommendation evidence.

## Public-pool diagnostic

The vector alternative was evaluated only on fixed public development and
validation pools (`gb25`, `kindle`, and `books`) with v5 scoring and v4
diversification as the fixed base. No test-phase or personal data was used.
Vectors were read from the existing cache; this study made no embedding or
network requests. Metrics compare the top eight before and after the pure
pass. Latency is the pass itself, excluding vector loading and v5 ranking.

The development-only selection rule required at least 1% macro applicability,
no decline in mean high-rating hits, and no increase in mean low-rating hits; it
then favored subject coverage, with applicability as a tie-break. A local grid
of read-cluster thresholds `0.42`, `0.50`, `0.58` and candidate thresholds
`0.46`, `0.52`, `0.58` applied to none of the 4,078 development readers across
the three pools, so no configuration was selected.

| Validation pool | Readers | Swaps | Mean high-hit delta | Mean low-hit delta | Mean subject-coverage delta | P95 pass time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Books, local vectors | 172 | 0 | 0 | 0 | 0 | 0.25 ms |
| Goodbooks-10k, local vectors | 3,281 | 0 | 0 | 0 | 0 | 0.50 ms |
| Kindle, local vectors | 634 | 0 | 0 | 0 | 0 | 0.22 ms |
| Goodbooks-10k, cached Qwen vectors | 3,281 | 2 | -0.00030 | 0 | 0 | 1.34 ms |

The two Qwen validation swaps changed subject coverage for one reader in each
direction and changed neither the mean distinct-author count nor low-rating
hits. Mean score loss on applied swaps was `1.7` points, with a `2.0` point
maximum. The same default thresholds applied to two of 3,265 Qwen development
readers (`0.061%`); high- and low-rating hits were unchanged and mean subject
coverage rose by `0.00031`.

A separate development-only sensitivity check on Qwen Goodbooks varied cluster
thresholds `0.30`, `0.40`, `0.50` and candidate thresholds `0.35`, `0.42`,
`0.50`. No setting exceeded `0.34%` applicability. The highest count was 11 of
3,265 readers at `0.50`/`0.35`; mean high-hit delta was `+0.00092`, low-hit
delta was zero, and mean subject coverage fell by `0.00092` (six readers lost a
subject versus four who gained one). This post-selection sensitivity check did
not change the default or the validation configuration.

The experiment remains diagnostic only. Across the development selection grid
and held-out validation, the vector variant rarely found a safe move and did
not establish a useful coverage benefit. The explicit-subject variant above
also remains standalone and unselected. Vetted labels and vector clusters may
be sparse, correlated, or subjective; missing labels are not negative
preferences. Do not use later outcomes to select interests or tune the
experiment.
