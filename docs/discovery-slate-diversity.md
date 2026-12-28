# Discovery slate diversity

The engine applies a small, deterministic anti-redundancy pass across all
`recommended` books after the existing score, interaction
personalization, and any genre or search filter steps. Full-pool genre summaries
are computed before filtering, and the anti-redundancy pass runs on the matching
pool before pagination so filtered views and page boundaries use the same final
order without carrying over variety notes from excluded genres. When an active
search query matches a normalized contributor on the slate, that contributor is
exempt from the two-book author repeat cap so author searches keep matching
books in descending score order while unfiltered and genre-only queries retain
the variety cap.

The pass considers only local swaps. Each slot is compared with up to eight
previous picks. A book can move at most six positions from its original
rank. A swap must reduce repetition and cost at most five score points.
The pass tries to avoid a second book from the same series, a fourth book
from the same source and a third book by any normalized contributor (folding
Latin diacritics and strokes, collapsing spaced initials, stripping
generational suffixes and `(Goodreads Author)` / `(Author)`
role notes, retaining co-credited mononyms, excluding `Translator`, `Narrator`,
`Editor`, `Illustrator`, `Introduction`, `Foreword`, and `Afterword` credits,
splitting inline and secondary co-authors, and ignoring placeholder author
strings). It also tries to separate pairs whose current hash-valid
candidate vectors have cosine similarity of at least 0.75. If the engine finds
no qualifying alternative, it leaves the book in place. Scores stay unchanged.
Promoted books gain a variety note ahead of any caveats in their explanation.

These soft limits preserve every eligible book. A reader with a narrow or
series-focused catalog may still see repeats when no close-scoring local
alternative exists. Similarity uses only vectors already cached for the current
candidate text. Serving never calls an embedding provider. Missing, stale,
malformed or dimension-mismatched vectors cannot trigger a similarity swap.

Recommendation-run metadata includes the `discovery-slate-v4` policy version,
the active bounds, and aggregate swap counts. It does not include author names,
titles, vectors, or interaction text. The composite recommendation policy
now uses `rating-kernel-recency-era-confidence-interaction-installation-slate-v6`.
If a book appears in both the candidate pool and past feedback, both
versions must give the same embedding input to use its vector. Contrast
sorting also requires current vectors. The diversity limits are unchanged.

Before diversification, Bookward counts the days a reader actually saw
each recommendation. When a better listing replaces a hidden duplicate,
those days carry over on a matching validated identifier or an exact
title with the full set of contributors. A shared subtitle prefix or a
single shared coauthor is insufficient, even in a filtered view. If the
keys point to multiple visible books the listing contributes nothing.
Each date counts once across listings and the most recent applicable
reset clears earlier views. Viewing a book never becomes a negative rating.

To check whether readers prefer a more varied list, evaluate saves, passes,
attributed ratings and later reading outcomes by policy version. Pair
raw-score `ips_auc` with within-run
`ips_rank_concordance` and `ips_ndcg_at_k` so local swaps do not register as
false score inversions. Do this before considering a broader MMR or other slate
optimizer.

Engine checks cover author-repeat swaps, near-duplicate swaps, score and
displacement bounds, deterministic pagination, and aggregate run metadata.
