# Can the current embedding models use exact matches better?

See the [semantic retrieval results](semantic-retrieval-results.md) for the decision after testing.

## Question and scope

For one seed, does combining the current cosine score with specific
word matches bring highly rated books nearer the front? A common
description can make a book look close to almost any query. A rare
author or topic can disappear in a dense vector. We test a correction
for broad resemblance and a contribution from [local word matches](similar-retrieval.md).

This is an offline comparison with a single adoption rule per
embedding provider. Use three existing Bookward configurations.
FastEmbed runs BAAI/bge-small-en-v1.5 (384 dimensions), Ollama runs
qwen3-embedding:0.6b (1,024) or qwen3-embedding:4b (2,560). There is
no change to model selection, cache contents or document text. The
larger of the two Qwen configurations already exists on some installs.
A successful study only affects readers already using that exact
backend, model name and dimension. The research checks the exact file
digests. A deployed server knows the configured model name and vector
width and cannot detect a replacement behind the same name.

If a configuration passes, apply the rule to individual book searches
with 60 to 4,800 eligible, indexed candidates. Preserve cosine for
lists, multiple anchors, negative anchors, other pool sizes and other
models. Keep ordinary Discover and free-text search unchanged. No
remote request, new embedding, larger model or user data is required
for the score combination. The comparison tests 60, 120 and 960
candidates. Larger pools are an extrapolation. The upper bound limits
the extra CPU work per request. In a development timing check using
the 2,560-dimensional vectors, the median extra time per search was
0.61 seconds at 4,800 titles and 1.30 seconds at 9,600 on this
machine. We timed four searches at each size, excluding vector
retrieval and decoding. Performance will vary across installations.

The serving branch is in the frozen code with an empty provider set.
Tests exercise that path using synthetic cached vectors. Set the
eligible triples only after both phases have finished. Run all phases
at that same frozen commit even if another branch ships meanwhile.

## Calculation

Normalize the cached query and each candidate to unit length exactly
as for a single search. Let `c` be the vector of query cosines. Let
`t` be the mean similarity of each candidate to all candidates,
including itself. Compute it by taking a dot product with the mean
candidate vector. No square matrix is needed at serving time.

Let `w` be nonnegative [local similarity](../engine/afterword_engine/similar_books.py)
before the Discover fit multiplier. Enable both direct subject and
community links only when community ratings are enabled. Use the
current cached embedding of the seed, then supply catalog topics and
a verified synopsis transiently to the word matcher only. No read
rating enters this calculation.

Score by `c − 0.5 t + 8 sd(c) sqrt(w)`, using population standard
deviation across the query's pool. A square root softens very strong
matches. Scaling by the spread of cosines gives the word evidence
different amounts of influence for different queries. Current
Discover score then candidate ID break ties as before. All semantic
arms keep all candidates, even at zero. Use neutral Discover scores
in the study. Candidate identifiers reflect the fixed product-hash
order.

Evaluate the following on exactly the same readers and inventories.

* Current cosine, `c`.
* Local words alone, `w`, excluding zero matches before pagination.
* Adjusted cosine alone, `c − 0.5 t`.
* The proposed rule without the pool correction, `c + 8 sd(c) sqrt(w)`.
* The full proposal above. The uncorrected variant is diagnostic.
  There is no selection among variants after development.

## Accounts and metadata

Use the [pinned Amazon releases](reader-ranking.md#reproduction).
The [shared sampler](../engine/scripts/similar_retrieval_data.py)
requires exactly two reviews on different UTC days, no account in the
other format or the filtered Books file, and two distinct identifiable
works. For this study require an **odd** final hash byte. The earlier
local study used even last bytes on validation and test. Require the
same first-byte partitions as before, 0–50 for development, 51–101
for validation and 102–255 for test.

Choose the lowest eligible account hashes before cross-format and
catalog exclusions, at most 4,000 per format for a development smoke
run, exactly 40,000 for validation and 72,000 for test. Both formats
must pass separately. The same public readers can be compared on
different backends. They do not count as independent demonstrations
across backends. Rankings cannot use the target stars.

Use the earlier book to find the later one. The primary inventory is
one group of 120 readers sharing their 120 targets. Greedy chronological
grouping prevents any target matching any seed or another target in
the group. The 60-item comparison splits the group into chronological
halves, using only the half's owners and their targets while retaining
the product order. Resample both halves together. For 960, regroup
the selected readers in their original chronological order using the
same collision checks, dropping conflicts and incomplete groups.
Recompute term frequencies and the pool correction for each inventory.

The primary conditions are **candidate** and **read** in the 120-item
pool with community data enabled. Candidates use the listing as the
query document. Reads use title, author and the same empty metadata
fields as the cached read embedding. The read word matcher gets tags
and, when present, the listing description as a proxy for a verified
synopsis. Also test **tags** (no synopsis) and **bare** (neither).
Repeat these four conditions at 120 with references off and at 960
with references on. At 60 use only candidate and read with references
on. This gives 14 required conditions per source and backend.

Development used public two-review accounts, including earlier
exploratory samples. Comparisons on Books and Kindle covered simple
weights, square roots, logarithms, rank fusion and different degrees
of centering. No personal library was used. The two-review constraint
excludes many active readers. A reader can operate several accounts.
The public catalogs can contain later descriptions, other readers'
targets may postdate a given query, and the same title can recur
between groups or earlier studies. These are retrospective tests of
later reviews, with no direct judgments of perceived similarity.

## Locked decision

Use the [same definitions](similar-retrieval.md#decision-fixed-before-validation)
of high (4–5 stars), low (1–2), peer adjustment, MRR@8 and hit rates.
An unreviewed alternative has no rating label. One target cannot
support a within-reader rating AUC. All deltas below are full proposal
minus cosine unless another comparator is named. Hit differences are
counts per reader. High MRR averages over high-rated targets only.
Unfamiliar means no shared credited author with the seed.

The [decision code](../engine/scripts/semantic_retrieval_decision.py)
requires both sources and all conditions for each backend. Use
2,000 paired group bootstrap draws, with at least 1,980 usable.
Report 95% percentile intervals. These intervals condition on the
inventory and omit uncertainty about development choices, repeated
titles across groups and multiple comparisons.

* Require 95 primary groups and 11 large groups per source in
  validation, with 8,500 highs, 600 lows and 7,000 unfamiliar-author
  highs per condition. Double all of these minima on test. A semantic
  page must still return eight titles.
* For each primary condition require a high MRR gain of at least
  0.010 with strictly positive lower endpoints for both the raw and
  peer-adjusted changes. Also require positive point gains in high MRR
  over the words-only and adjusted-cosine controls and a positive
  point gain over cosine for unfamiliar authors.
* Require a primary high hit gain of at least 0.010. Permit at most
  0.007 extra low hits per reader and at most one extra low for
  every four added highs.
* In every condition require nonnegative high MRR change and a lower
  endpoint of at least −0.005 (−0.010 for the 960-item check).
  Veto an interval wholly below zero for high hits or unfamiliar-author
  high MRR, or a low hit interval with lower endpoint above 0.006.
  These vetoes alone do not establish equivalence.

Freeze all engine and script code before validation. Open test only
after recomputing a passing validation with identical fingerprints
for that backend. Require another complete pass. A failed backend
keeps cosine. No pooling or substitution between backends.

## Reproduction

Use the lockfile, the [BGE snapshot](../engine/scripts/semantic_embeddings.py)
and the [Ollama manifests](../engine/scripts/semantic_retrieval_vectors.py).
For an Ollama run the model must already be installed locally. The
[evaluator](../engine/scripts/evaluate_semantic_retrieval.py) accepts
only a loopback port and checks both registered and loaded digests.
It sends only the public documents. Ollama must accept every document
without truncation. An overlong document stops the run, even if the
deployed service would truncate it. FastEmbed uses the pinned
tokenizer's usual length limit. The evaluator checks the exact BGE
files and does not download anything. The checkpoint directory contains study
vectors bound to the input version, ordered documents and sample.
Resume an interrupted command unchanged. Provider errors stop the
run before writing that batch. Use an empty output path per report.

Set `AMAZON`, `BGE_CACHE`, `CACHE` and `OUT` to local directories.
Run once for each of `bge`, `small` (0.6B) and `qwen` (4B).
The test command below runs only for a successful validation.

```bash
set -e
export PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 HF_HUB_OFFLINE=1
provider=bge
cmd=(uv run --project engine --locked python engine/scripts/evaluate_semantic_retrieval.py
     --amazon "$AMAZON" --cache "$CACHE" --bge-cache "$BGE_CACHE"
     --backend "$provider" --ollama-port "${OLLAMA_PORT:-11434}")
"${cmd[@]}" --phase validation --output "$OUT/$provider-validation.json"
"${cmd[@]}" --phase test --validation "$OUT/$provider-validation.json" --output "$OUT/$provider-test.json"
```
