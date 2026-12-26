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

This heuristic and its thresholds have not been validated for release. Before
integration, compare it with v4 on independent readers and disjoint held-out
data, including high- and low-rating hits, coverage, the share of slates changed,
score sacrifice, unfamiliar authors, and uncertainty. Vetted labels may be
sparse, correlated or subjective; missing labels are not negative preferences.
Do not use later outcomes to select interests or tune the experiment.
