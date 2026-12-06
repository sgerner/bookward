# Discovery slate diversity

The engine applies a small, deterministic anti-redundancy pass to the first
eight `recommended` books after the existing score, interaction
personalization, and any genre or search filter steps. Full-pool genre summaries
are computed before filtering, and the anti-redundancy pass runs on the matching
pool before pagination so filtered views and page boundaries use the same final
order without carrying over variety notes from excluded genres. When an active
search query matches a normalized contributor on the slate, that contributor is
exempt from the two-book author repeat cap so author searches keep matching
books in descending score order while unfiltered and genre-only queries retain
the variety cap.

The pass considers only local swaps. A book can move at most three positions,
and a replacement must be within five points of the displaced book's score.
This lets a candidate from as low as rank 11 move into the first eight while
keeping the rank movement bounded. The pass tries to avoid a third book by any
normalized contributor (folding Latin diacritics and strokes, collapsing spaced
initials, stripping generational suffixes and `(Goodreads Author)` / `(Author)`
role notes, retaining co-credited mononyms, excluding `Translator`, `Narrator`,
`Editor`, `Illustrator`, `Introduction`, `Foreword`, and `Afterword` credits,
splitting inline and secondary co-authors, and ignoring placeholder author
strings) in the visible
slate and pairs whose current hash-valid candidate vectors have cosine
similarity of at least 0.75. If it cannot find a qualifying alternative, it
leaves the book in place. Scores remain those produced by the existing ranker as
relative ranking signals, while promoted books insert a plain-language variety
note ahead of any caveats in their explanation.

The author limit and similarity threshold are soft selection rules, not
eligibility filters. They do not remove an author or a subject from the
candidate pool, and a reader with a narrow or series-focused catalog may still
see repeats when no close-scoring local alternative exists. Similarity uses
only vectors already cached for the current candidate text; serving never
calls an embedding provider. Missing, stale, malformed, or dimension-mismatched
vectors simply cannot trigger a similarity swap.

Recommendation-run metadata includes the `discovery-slate-v3` policy version,
the active bounds, and aggregate swap counts. It does not include author names,
titles, vectors, or interaction text. The recommendation run's policy version
also changed to `rating-kernel-recency-era-confidence-interaction-installation-slate-v4`
so outcomes can be separated from earlier ranking behavior while archived legacy
runs continue to replay with their original author keys and explanation rules.

This is a conservative serving heuristic, not evidence that readers prefer a
more varied list. Evaluate saves, passes, attributed ratings, and later
reading outcomes by policy version—pairing raw-score `ips_auc` with within-run
`ips_rank_concordance` and `ips_ndcg_at_k` so local swaps do not register as
false score inversions—before considering a broader MMR or other slate
optimizer.

Engine checks cover author-repeat swaps, near-duplicate swaps, score and
displacement bounds, deterministic pagination, and aggregate run metadata.
