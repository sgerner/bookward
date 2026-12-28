# Find similar with BGE-small

For a single book and 60–4,800 indexed candidates, Bookward combines
existing FastEmbed BGE-small vectors with exact matches. The change needs
no new embeddings. Lists, blends and negative anchors keep cosine ordering.
The upper limit bounds CPU work. The largest tested inventory had 960 books.

The [frozen protocol](https://github.com/sgerner/bookward/blob/db43d90eef56c3f0ed71cf4148ad5690f798cde7/docs/semantic-retrieval.md)
passed both validation (33,000 readers) and independent test (59,400).
These are the native 120-book test pools. Each reader has one later review.
Mean reciprocal rank at eight measures how near the front a later four-
or five-star book appeared, with zero for a miss. The rank metric includes 24,938 Books
readers and 25,971 Kindle readers with high-rated targets. Intervals use
paired inventory groups. High and low counts are changes in top-eight appearances
of four- or five-star and one- or two-star books respectively.

| Source | Starting book | Readers | Cosine → combined | Change [95% interval] | Extra high | Extra low |
|---|---|---:|---:|---:|---:|---:|
| Books | Listing | 29,520 | 0.19529 → 0.22070 | +0.02541 [0.02298, 0.02772] | 816 | 132 |
| Books | Read | 29,520 | 0.17743 → 0.21439 | +0.03695 [0.03430, 0.03965] | 1,213 | 182 |
| Kindle | Listing | 29,880 | 0.22686 → 0.26576 | +0.03889 [0.03627, 0.04149] | 1,435 | 115 |
| Kindle | Read | 29,880 | 0.21407 → 0.25926 | +0.04519 [0.04261, 0.04804] | 1,758 | 104 |

Both searches use the same readers, so their counts cannot be added.
The gain in high-rated results came with more low-rated ones. Other
books remain unjudged. Accounts with exactly two reviews and retrospective
metadata may behave differently from live users. Read searches use Amazon
descriptions as proxies for verified catalog synopses. Live coverage varies.
Reproduce both phases at the protocol commit before enabling any provider.

## Ollama Qwen3 results

Only the existing `qwen3-embedding:4b` configuration with 2,560 dimensions
qualified. It passed validation and test on the same reader groups as BGE.
The rule uses the configured model and cached vectors. It never installs
a model or changes the reader's choice. A replacement behind the same
model name and width cannot be distinguished at serving time.

| Source | Starting book | Readers | Cosine → combined | Change [95% interval] | Extra high | Extra low |
|---|---|---:|---:|---:|---:|---:|
| Books | Listing | 29,520 | 0.20944 → 0.22650 | +0.01706 [0.01477, 0.01951] | 623 | 64 |
| Books | Read | 29,520 | 0.17816 → 0.21951 | +0.04135 [0.03879, 0.04406] | 1,382 | 163 |
| Kindle | Listing | 29,880 | 0.24194 → 0.26855 | +0.02661 [0.02407, 0.02911] | 1,152 | 60 |
| Kindle | Read | 29,880 | 0.22008 → 0.26069 | +0.04062 [0.03799, 0.04349] | 1,898 | 108 |

The 0.6B model passed validation but failed the test for read queries
in 60-book Books inventories. Low-rated targets appeared 237 more times
in 29,520 searches. The increase per search was 0.00803 [0.00644, 0.00959].
The lower bound exceeded the predeclared limit of 0.006. Keep cosine
for this model across all inventory sizes.
