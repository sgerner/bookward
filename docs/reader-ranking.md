# Reader ranking and discovery

Bookward estimates two different things. Would you choose a book? How highly
might you rate it if you did? A series you keep reading can be evidence for
the first even if your ratings for it are falling. A highly acclaimed book
may score well on the second and have little to do with your interests.
Discover balances both kinds of evidence and orders the books available to
you. The score is an ordering signal on a 0–100 scale.

## Using the new signals

- **Rate books you know.** Both favorites and disappointments help. Several
  ratings across authors usually give a better starting point than a single
  favorite. Excluded reads stay out of the taste profile and remain known
  books for duplicate checks.
- **Meet new authors.** In Discover, set **Author → New authors** to
  keep your whole rating history while limiting results to unfamiliar
  writers. This can help if well-liked authors dominate the list.
- **Explore beyond your feeds.** In **Sources → Import → From ratings**,
  preview up to 20 older books. You need at least one rating of 3½ or higher
  and a connection to the reference through books, authors or topics. Select
  titles to import into a one-time list. The preview runs locally. Imported
  titles follow the same catalog checks as pasted books.
- **Check suitability.** The preview applies mutes and can check warnings
  against titles and available tags. It has no synopsis. It skips known books,
  recognized later installments, sets and other rejected formats, and limits
  each primary author to one pick. A changed warning or a book that is no
  longer eligible requires a fresh selection.
- **Use Find similar** to start with a particular favorite. With the default
  local model, text, contributors, topics and links between rated books supply
  the resemblance. Personal fit can change that strength by up to 40% either
  way. A high score alone cannot create a resemblance.

Community ratings are enabled by default. Set `COMMUNITY_RATINGS_ENABLED=false`
in Compose or `AFTERWORD_COMMUNITY_RATINGS_ENABLED=false` for a standalone engine
to disable the bundled reference, catalog rating adjustments and the preview.
Restart and rescore, or let the next scheduled sync refresh the scores. Previous
imports remain ordinary lists. The local text and personal preference changes
still apply. No new external service, API key or background model download is
required. Existing optional embedding and language model settings still govern
what those providers receive.

## What changes a score

The [v5 base scorer](../engine/afterword_engine/ranking.py) uses distinct
rated works and removes the target's own evidence in historical scoring.
It leaves community and preference adjustments off when no usable rating
remains. Bookward still weighs source quality, shrinks uncertain text matches
toward 50 and applies the existing gated [publication year
adjustment](publication-era-confidence-signal.md). Interaction feedback,
shelf intent, optional predictions, filters and the [variety
pass](discovery-slate-diversity.md) are separate stages.

| Evidence | How it contributes |
| --- | --- |
| Text | For `hashing-768`, use cosine on exact words and word pairs with the same tokenizer. Normalize before dropping unseen terms. Scale the neighborhood contribution by 0.4 around a 54-point baseline. Other models keep their embedding comparisons. Search, feedback and variety can still use cached vectors. |
| Rated neighbors | Retain the up-to-40-neighbor kernel with cosine to the eighth power, effective sample size shrinkage `ESS / (ESS + 5)` and an eight-year recency term. Both adjustments ramp up through 100 rated works. |
| Personal patterns | Compare author and same-author series ratings with the reader's mean, with two neutral observations for each. Add four points for the next numbered volume after a liked installment. Repeated subjects need two observations and shrink with eight neutral observations. Verified read subjects are separate from the embedding text. |
| Books outside the reference | Without an exact work match, use likes and dislikes for authors, topics and distinctive title words even if all ratings are similar. Topic and title influence decay with history size. Embedding providers other than the local hashing model use half the positive author bonus and skip extra positive signals from these three cues when a disliked book is closer than every liked book. The combined [personal adjustment](../engine/afterword_engine/rating_preferences.py) is bounded to ±18 points before metadata shrinkage. |
| Community reference | Match a normalized title and primary author, or use a weaker author estimate. Estimate likely rating and, for an exact work, affinity and audience fit. Work adjustments stay within ±22 points, author estimates within ±6. Positive points shrink as the share of the history with exact matches falls. Negative evidence retains its weight. |
| Other catalog averages | Only without a work estimate, use one accepted primary record with matching identity, provider ID, full match confidence and at least five votes. Shrink the deviation from 4.0 for Open Library and Google Books, or 4.4 for Apple Books, by `count / (count + 25)`. Cap the adjustment at −6 to +3. These centers are tuning choices. Existing catalog responses supply the data. |

A card summarizes the strongest supporting evidence and caveats. See
[decision evidence](recommendation-decision-evidence.md) for replay and the
differences between scoring and serving. A later identity correction also
clears stale optional model predictions. A response in flight must still match
the book when saved. Bookward discards duplicate prediction numbers. A new
rating estimate made without enough save and pass history replaces any earlier
save probability for that book.

### The bundled reference

The [build script](../engine/scripts/build_book_reference.py) uses 4,009,930
ratings from 36,023 training readers in [Goodbooks-10k v1.0](https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0)
by Zygmunt Zając. It discards ambiguous identities and books with fewer than
25 training ratings. The resulting 9,981 works include 9,223 unique corroborated
edition ISBNs used to recognize known books during preview. A book's title and
primary author can still be ambiguous or vary between editions.

The separate [data adaptation](../engine/afterword_engine/reference/NOTICE.md)
retains the [source license](https://github.com/zygmuntz/goodbooks-10k/blob/master/LICENSE),
[CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
It contains no reader IDs, individual votes or private Bookward data. The
engine verifies the file digest before loading it. If the file is missing or
damaged, scoring continues without it.

1. Fit regularized reader and work offsets to observed votes. Use separate
   truncated singular value decompositions for co-reading and residual ratings.
   Drop the leading co-reading dimension, which mostly reflects popularity.
   Store 64 choice and 32 residual components per work.
2. Fit a zero-diagonal ridge regression using the [EASE method](https://arxiv.org/abs/1905.03375)
   on approval-weighted interactions. Keep up to 24 directed links per book.
   For each work, also estimate how its readers' other books predict deviations
   from its public offset. Remove that work before normalizing each reader's
   history and center on its audience.
3. At scoring time, [fit the reader](../engine/afterword_engine/book_reference.py)
   in memory using their matched ratings. Combine the work offset with two
   centered ridge estimates. Use signed preferences and saturating links to
   account for co-reading. Only exact works supply direct links and audience
   effects. Preview also uses a modest popularity term that weakens with
   history size. Discover never adds a raw popularity bonus.

## Evaluation on held-out readers

With 25 prior ratings, the new scorer placed an average of **3.02 known
favorites** in the first eight Goodbooks results, up from 2.21. On Amazon
it placed **4.49**, up from 3.65. The Amazon list also contained slightly
more books the reader rated poorly. The results support better discovery on
these public samples. They do not establish live satisfaction, general
superiority over other apps or a benefit for every reader.

The main comparisons use the default local model. **v4** is the previous
base scoring rule. **Local** uses the new text and personal signals with
community ratings disabled. **Public** uses only the community offsets,
without any personal history. **Combined** uses the new base scorer with
personal and community signals. Verified provider averages are simulated
separately. Below, an arrow runs from the comparator to the new policy.
A hit is a book with a known rating in the target set. An unjudged book can
be a great recommendation and never register as a hit.

### Discovery among 120 books

Each reader has 24 known ratings and 96 unjudged alternatives. We count hits
after the variety pass in the first **eight** slots. History is the
number of ratings available to the engine. A new author was absent from that
history. The change column compares the number of 4–5★ hits with v4.

| Catalog | History | Readers | 4–5★ hits | Change [95% CI] | 1–2★ hits | 4–5★ hits, new author |
| --- | --- | --- | --- | --- | --- | --- |
| Goodbooks | 1 | 3,000 | 1.473 → 1.757 | +0.284 [+0.219, +0.349] | 0.126 → 0.049 | 0.929 → 1.468 |
| Goodbooks | 5 | 3,000 | 1.773 → 2.470 | +0.697 [+0.625, +0.763] | 0.128 → 0.073 | 0.828 → 1.783 |
| Goodbooks | 25 | 3,000 | 2.212 → 3.020 | +0.808 [+0.739, +0.874] | 0.135 → 0.083 | 0.629 → 1.636 |
| Goodbooks | 100 | 3,000 | 2.195 → 2.898 | +0.703 [+0.640, +0.765] | 0.112 → 0.075 | 0.429 → 1.119 |
| Amazon | 1 | 2,500 | 2.161 → 2.781 | +0.620 [+0.550, +0.688] | 0.088 → 0.113 | 1.594 → 2.152 |
| Amazon | 5 | 2,500 | 2.913 → 3.734 | +0.822 [+0.746, +0.896] | 0.090 → 0.121 | 1.544 → 2.309 |
| Amazon | 25 | 2,500 | 3.651 → 4.489 | +0.838 [+0.770, +0.908] | 0.110 → 0.135 | 1.279 → 1.637 |
| Amazon | 100 | 877 | 3.721 → 4.867 | +1.146 [+1.036, +1.261] | 0.112 → 0.147 | 1.048 → 1.111 |

At history 25, the number of 4–5★ hits rose for **1,721** Goodbooks readers,
fell for 616 and stayed the same for 663. On Amazon the respective counts
were **1,371**, 503 and 626. The rise in observed 1–2★ Amazon hits was
0.025 per eight slots (95% interval +0.011 to +0.039). On Goodbooks that
count fell by 0.052 (−0.068 to −0.036).

Two sensitivity checks clarify what these gains depend on.

- **No read subjects.** Removing history subjects on Amazon reduced the
  one-rating gain to +0.208 hits [0.147, 0.268]. At history 25, the gain
  remained +0.864 [0.799, 0.926].
- **Simulated catalog averages.** In the history-25 Amazon pool, earlier votes
  from independent readers supplied estimates for 115,233 of 300,000 candidate
  slots. The proxy lowered 1–2★ hits from 0.135 to 0.121, but also lowered
  4–5★ hits from 4.489 to 4.304. This is a tradeoff between predicting a
  rating and anticipating which books someone will choose.

### Ordering books the reader actually rated

AUC is the chance of placing a work rated at least four stars above a
lower-rated work for the same reader. A value of 0.5 is chance. This test ranks only the 24 known
ratings. It excludes readers with no pair to compare from AUC only.

| Catalog | History | Readers for AUC | v4 | Local | Public | Combined | Change vs v4 [95% CI] |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Goodbooks | 1 | 2,749 | 0.5049 | 0.5179 | 0.6558 | 0.6608 | +0.1559 [+0.1480, +0.1635] |
| Goodbooks | 5 | 2,749 | 0.5228 | 0.5429 | 0.6561 | 0.6737 | +0.1509 [+0.1427, +0.1591] |
| Goodbooks | 25 | 2,771 | 0.5461 | 0.5772 | 0.6571 | 0.6859 | +0.1398 [+0.1315, +0.1483] |
| Goodbooks | 100 | 2,797 | 0.5639 | 0.6143 | 0.6609 | 0.7061 | +0.1422 [+0.1350, +0.1492] |
| Amazon | 1 | 1,541 | 0.5100 | 0.5108 | 0.5123 | 0.5213 | +0.0113 [+0.0004, +0.0229] |
| Amazon | 5 | 1,541 | 0.5204 | 0.5300 | 0.5123 | 0.5359 | +0.0155 [+0.0044, +0.0271] |
| Amazon | 25 | 1,535 | 0.5412 | 0.5546 | 0.5119 | 0.5616 | +0.0203 [+0.0092, +0.0312] |
| Amazon | 100 | 612 | 0.5474 | 0.5827 | 0.5208 | 0.5931 | +0.0457 [+0.0285, +0.0634] |
| Book-Crossing | 25 | 1,161 | 0.5680 | 0.5807 | 0.5326 | 0.6060 | +0.0380 [+0.0284, +0.0475] |

With 25 prior ratings, Goodbooks NDCG@8 rose from 0.6760 to 0.7654.
The share of top-eight 1–2★ ratings fell from 7.45% to 3.95%. Amazon
NDCG@8 rose from 0.8031 to 0.8136 and the low-rating share fell from 4.42%
to 3.98%. The proxy raised Amazon AUC further from 0.5616 to 0.5799.
A reader may encounter more recorded dislikes in the 120-book test even
when ordering the 24 rated books improves. The larger pool also tests which
books get shown at all.

**Coverage matters.** On Goodbooks, 71,706 of 72,000 targets had direct
reference matches. On Amazon, 1,341 of 60,000 did, with 10,723 more matched
by author. Restricted to works with neither match, Amazon AUC moved from
0.5413 to 0.5475 at history 25 (change interval −0.0064 to +0.0187).
At history 100 it rose from 0.5362 to 0.5803 (+0.0238 to +0.0648). For
unfamiliar authors at history 25, AUC went from 0.5073 to 0.6730 on
Goodbooks and from 0.5109 to 0.5301 on Amazon.

### Does it learn individual preferences?

A second test used **3,001 additional readers**. We excluded every reader
used by any of the four earlier history sizes, then took up to 2,000
remaining eligible readers per dataset. The ranking rule stayed fixed. The new
weights and comparisons used public data only.

For each reader, the **shuffled** scorer saw the very same 25 books, dates,
subjects, rating distribution, community model and 120 alternatives as the
combined scorer. We randomly reassigned the ratings among those 25 books
once with seed 8181. The control preserves evidence from choice of books
while breaking the association between individual books and ratings.
The table shows 4–5★ hits in eight slots. Each reader belongs to one
rating group and one author group. A like here means a rating of 4–5★.

| Catalog | Prior ratings | Readers | v4 | Shuffled | Combined | Change vs shuffled [95% CI] |
| --- | --- | --- | --- | --- | --- | --- |
| Goodbooks | All | 2,000 | 2.266 | 2.603 | 3.108 | +0.504 [+0.424, +0.583] |
| Goodbooks | 0–12 likes | 278 | 1.428 | 1.496 | 2.115 | +0.619 [+0.403, +0.831] |
| Goodbooks | 13–22 likes | 1,288 | 2.177 | 2.620 | 3.182 | +0.562 [+0.457, +0.662] |
| Goodbooks | 23–25 likes | 434 | 3.067 | 3.265 | 3.525 | +0.260 [+0.108, +0.415] |
| Goodbooks | 1–17 authors | 826 | 2.506 | 2.576 | 3.071 | +0.495 [+0.364, +0.623] |
| Goodbooks | 18–25 authors | 1,174 | 2.097 | 2.623 | 3.134 | +0.511 [+0.408, +0.610] |
| Amazon | All | 1,001 | 3.592 | 4.138 | 4.252 | +0.114 [+0.019, +0.210] |
| Amazon | 0–12 likes | 55 | 1.291 | 1.036 | 1.764 | +0.727 [+0.382, +1.091] |
| Amazon | 13–22 likes | 353 | 2.705 | 3.314 | 3.482 | +0.167 [-0.014, +0.354] |
| Amazon | 23–25 likes | 593 | 4.334 | 4.916 | 4.941 | +0.025 [-0.086, +0.137] |
| Amazon | 1–17 authors | 324 | 4.627 | 4.991 | 5.043 | +0.052 [-0.111, +0.216] |
| Amazon | 18–25 authors | 677 | 3.097 | 3.730 | 3.873 | +0.143 [+0.028, +0.263] |

Using the correct ratings raised AUC from 0.6352 to 0.6841 on Goodbooks
and from 0.5401 to 0.5806 on Amazon. The gain in hits over shuffled ratings
was smaller on Amazon. On Amazon, the hit intervals include zero
in both groups with more than 12 likes, and in the group with 17 or fewer
distinct authors. The most selective Amazon group has only 55 readers. The combined scorer still retrieved
more 1–2★ hits than v4 on Amazon (0.103 → 0.142) and fewer on Goodbooks
(0.124 → 0.088).

### Transfer to a catalog with titles and authors only

The external Book-Crossing test used **1,205 readers** with 25 prior
ratings. No Book-Crossing data went into training or selecting the policy.
In the 120-book pool, 4–5★ hits rose from **2.873 to 3.079** versus v4
(change +0.206, 95% interval +0.133 to +0.283). Hits for authors outside
the history rose from 0.709 to 1.054. Low-rating hits fell from 0.060 to
0.036. Shuffling the ratings reduced 4–5★ hits from 3.079 to 2.790
and AUC from 0.6060 to 0.5629.

The reference matched 4,759 of 28,920 targets directly. For works
with neither a work nor an author match, AUC went from 0.5483 to
0.5698 (change interval +0.0081 to +0.0347). This older dataset
supports a check of transfer across catalogs. It cannot test forecasting.

### Optional embedding models

The same ranking comparison at history 25 uses up to 600 readers per dataset
and model. Each row compares the old and new scoring rules using the same
embeddings. The Qwen discovery check uses 120 candidates per reader.

| Model | Catalog | AUC readers | AUC v4 → combined | AUC change [95% CI] | NDCG@8 v4 → combined |
| --- | --- | --- | --- | --- | --- |
| BGE-small | Goodbooks | 553 | 0.5415 → 0.6699 | +0.1284 [+0.1131, +0.1453] | 0.6698 → 0.7552 |
| BGE-small | Amazon | 367 | 0.5404 → 0.5546 | +0.0142 [+0.0008, +0.0282] | 0.7989 → 0.8106 |
| Qwen 4B | Goodbooks | 553 | 0.5618 → 0.6690 | +0.1072 [+0.0921, +0.1212] | 0.6802 → 0.7570 |
| Qwen 4B | Amazon | 367 | 0.5500 → 0.5684 | +0.0184 [+0.0037, +0.0343] | 0.8071 → 0.8158 |

| Qwen 4B | Readers | 4–5★ hits | Change [95% CI] | 1–2★ hits |
| --- | --- | --- | --- | --- |
| Goodbooks | 600 | 2.652 → 3.023 | +0.372 [+0.228, +0.512] | 0.155 → 0.100 |
| Amazon | 600 | 3.855 → 3.788 | -0.067 [-0.172, +0.042] | 0.138 → 0.148 |

Both models improved ordering among reviewed books on average. The Qwen
discovery result was mixed. On Goodbooks, hits from new authors rose from
1.130 to 1.727. On Amazon, total hits fell slightly with an interval
including zero, but hits from new authors fell from 2.132 to 1.998 (change
interval −0.217 to −0.048). The share of readers with any high-rated hit
also fell, from 95.8% to 93.2%. A better rating prediction by itself does
not guarantee broader discovery.

### Find similar from one favorite

With 25 prior ratings and 120 options, compare the old vector cosine order
with the current local similarity and personal fit. More known favorites and
more known low ratings reached the first eight on both datasets.

| Catalog | Readers | 4–5★ hits | Change [95% CI] | 1–2★ hits | AUC on rated works |
| --- | --- | --- | --- | --- | --- |
| Goodbooks | 2,993 | 1.713 → 3.465 | +1.752 [+1.678, +1.831] | 0.162 → 0.215 | 0.5299 → 0.5786 |
| Amazon | 2,500 | 2.504 → 3.983 | +1.479 [+1.399, +1.561] | 0.100 → 0.146 | 0.5146 → 0.5297 |

### Optional backlist preview

Search the entire reference for up to 20 books. The Goodbooks counts below
average over all 3,000 readers per row, including those without a usable
favorite. The three comparison columns count known 4–5★ hits.

| History | With picks | Popularity | Full EASE | Bookward | Change vs EASE [95% CI] | Bookward 1–2★ hits |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 2,283 | 1.513 | 1.519 | 1.472 | -0.047 [-0.096, +0.003] | 0.073 |
| 5 | 2,920 | 1.369 | 1.660 | 1.837 | +0.177 [+0.135, +0.220] | 0.097 |
| 25 | 2,993 | 1.055 | 1.614 | 1.685 | +0.071 [+0.032, +0.111] | 0.078 |
| 100 | 2,998 | 0.688 | 1.180 | 1.190 | +0.010 [-0.026, +0.048] | 0.038 |

With just one rating, 717 readers received no list. Popularity supplied
more readers with at least one hit (62.7% versus about 55.5%). For the
2,283 who did receive picks, hits rose from 1.622 to 1.934. The conditional
comparison excludes the very people for whom a personalized list was hardest
to produce. At histories 5 and 25, Bookward recovered more known favorites
than full EASE. At 100 the difference was uncertain.

At history 25, Bookward showed 2,776 distinct books across the Goodbooks
sample. Its 20 most exposed books accounted for 19.3% of all picks. Popularity
showed 40 distinct books, with 88.6% of slots going to its top 20.

**This is a backlist tool.** Only 2.24% of the history-25 Amazon targets
were in the reference before filtering. The average number of 4–5★ hits
rose from 0.004 to 0.023 per list. Absolute recovery was very low. Current
feeds and imports remain important for newer titles.

### How to interpret the numbers

The [evaluator](../engine/scripts/evaluate_reader_ranking.py) compares the same
readers and candidate sets under each policy. The
[aggregate report](reader-ranking-results.json) contains all sample sizes,
arms, paired differences, intervals and counts of readers moving each way.
Values in the report are rounded to six decimals.

- **Ordering** uses 24 distinct rated works per reader. AUC measures the
  chance that the scorer ranks a random high rating above a lower one, with
  half credit for ties. The main split is at least four stars against lower
  ratings. The avoidance split compares ratings above two stars with those
  of two stars or less. Each AUC uses only readers with both
  classes in the relevant subset. NDCG@8 discounts lower positions and gives
  a rating of `r` a gain of `2^r − 1`. Reported top-eight shares use the
  same production variety pass on every arm. Raw order is also recorded.
- **Discovery** adds 96 unjudged works sampled at their observed frequency
  from the cohort's target pool, excluding history and duplicate works.
  Candidate tie order is independent of labels. Count known high and low
  ratings in the first eight. Unobserved items contribute no hits in either
  direction. AUC uses the 24 rated works only. This tests competition for
  attention in a defined pool. Real sources may supply different choices.
- **Find similar** uses the latest four- or five-star history item as the
  single seed, requiring one such item and a usable vector. It compares
  local vector cosine with the new similarity, before and after applying
  personal fit. An overlap with later liked books is only a proxy for a
  useful match. No one judged whether the books actually felt similar.
- **From ratings** searches the entire reference without access to the
  targets. All variants use the same eligibility and author limits,
  excluding known history and authors with only low ratings. Popularity is
  the number of training readers who rated each book. Count hits in up to
  20 picks, including readers with an empty list. The report also pairs
  only readers who received picks, shows the number of unique books shown
  and the share of all slots occupied by the 20 most exposed books.
- **Uncertainty** is a paired percentile interval using 2,000 bootstrap
  resamples of whole readers with seed 2612. Each reader has equal weight.
  Intervals cover sampling variation within one comparison. They do not
  account for shared books, candidate sampling, model selection or multiple
  comparisons. Cohorts overlap across history sizes. Avoid adding reader
  counts across tests.

### Data, splits and limits

The ranking policy was fixed before the test runs. Development
and validation used separate readers to compare alternatives. In validation,
stronger penalties for gaps in series and indiscriminately adding topics to
partly matched previews hurt some outcomes. The chosen policy rewards an
adjacent liked installment and uses shared interests as a fallback. Treat
these test results as evaluation data from now on. Future model selection
needs fresh confirmation.

The preview used the main sample and Qwen used its first 600 readers at
history 25. After the initial popularity comparison, a second benchmark
fitted full EASE on the same training records with the same ridge penalty
of 125. It scores all columns with all
signed coefficients, including weak links omitted from the bundled model.
It gives four or five stars a weight of one, three stars 0.35 and low
ratings zero, falling back to popularity when no usable work matches.
A separate manual check of fictional profiles surfaced a collected trilogy
and a duplicate with a long subtitle. We tightened preview eligibility
for all retrieval arms and reran them. Only retrieval used these exclusions.
These reruns are regression checks on previously observed readers.

For Goodbooks and Amazon, the first byte of SHA-256 of `reader-ranking-v1:`
followed by the dataset reader ID assigns each reader to a group. Sampling
within a group follows the full hash. Inputs need at least 49 reviews before
matching. Resolve duplicate works before splitting and keep histories and
targets disjoint.

| Data | Development | Validation | Test | Selection |
| --- | --- | --- | --- | --- |
| [Goodbooks-10k v1.0](https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0) | 0–15 | 51–66 | 102–152 | Use the first history plus 24 distinct works in the first 160 entries. All other buckets train the reference. [Source order is approximate](https://github.com/zygmuntz/goodbooks-10k/blob/master/README.md). There are no timestamps. |
| [Amazon Reviews 2023, Books](https://amazon-reviews-2023.github.io/), Hou et al. | 0–50 | 51–101 | 102–255 | Sort chronologically. Within the earliest 240 events, use the last 24 eligible works with the immediately preceding history. Require the first target on or after January 1, 2018. Reject a split within one UTC day. No Amazon reader trains the reference. |

We reserved [Book-Crossing](https://grouplens.org/datasets/book-crossing/)
for an external test of title and author alone, after fixing the policy.
Cai-Nicolas Ziegler collected the original data in 2004. See [Ziegler et al.,
2005](https://doi.org/10.1145/1060745.1060754). The
[CSV release used here](https://www.kaggle.com/datasets/arashnic/book-recommendation-dataset/versions/3)
has 271,360 catalog rows. Omit implicit events (zero). Halve the 1–10
explicit ratings. Count 8–10 as high, 1–4 as low. Never read demographic
data. There are no dates. Sort each reader's ratings by hashing
`bx:<reader>:<ISBN>` with the same prefix as above. Use the first 25 distinct
works as history and the next 24 as targets. All eligible readers participate
in both ordering and the shuffled comparison. The reference was built from
a later dataset. These results measure how well preferences transfer in
a random split. They cannot establish prospective performance in 2004.

The Amazon review cutoff postdates the public reference release. Books
published before the cutoff can still appear among the targets. All three
datasets favor prolific readers. Goodbooks also favors popular works. A common catalog and its tags can
reflect later activity. The test split protects votes from training, while
metadata is a static snapshot, with no point-in-time guarantee. The mixed
pool can include books unavailable at the original review date.

Each candidate needs a title and primary author. Set catalog identity
confidence to one. Give candidates available subjects and up to 600
characters of Amazon description. History embeddings see titles and authors
only. When available, subjects enter preferences separately. This simulates
successful read enrichment. The sparse run removes that assumption.
A new author shares no author key with the supplied history.
These measurements isolate the base scorer. They omit differences in
catalog acceptance, shelf intent, publication-era learning, interactions,
paid predictions and the optional language model reranker.

Catalog averages merit a separate check because all-time averages can include
the outcome being predicted. The Amazon proxy uses only other readers with
fewer than 49 reviews and votes from **before** the reader's first target
day. It applies the 4.4-centered formula only to eligible works without their
own reference estimate. Every comparison labeled combined excludes this
proxy. It cannot measure real provider coverage, identity errors or rating
scale differences. Production fields come from existing [Google Books volume
records](https://developers.google.com/books/docs/v1/reference/volumes),
[Open Library search](https://openlibrary.org/dev/docs/api/search) or
[Apple Books results](https://itunes.apple.com/search?term=the+midnight+library+matt+haig&media=ebook&entity=ebook&limit=2&country=us).

### Reproduction

Use the locked engine environment and public files only. Keep datasets,
caches and intermediate results outside the checkout. Extract the
[Goodbooks release](https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0)
into `$GOODBOOKS` with `books.csv`, `ratings.csv`, `tags.csv` and
`book_tags.csv` directly inside. Put the Amazon
[5-core Books ratings](https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/benchmark/5core/rating_only/Books.csv.gz)
and [Books metadata](https://mcauleylab.ucsd.edu/public_datasets/data/amazon_2023/raw/meta_categories/meta_Books.jsonl.gz)
in `$AMAZON` under their original compressed names. Put the Book-Crossing
`Books.csv` and `Ratings.csv` from the linked release in `$BOOKCROSSING`.
Scripts verify file hashes. Use a new directory for `$OUT`. The optional
semantic runs expect an existing FastEmbed cache of `BAAI/bge-small-en-v1.5` at `$BGE_CACHE` and
a local Ollama service at `127.0.0.1:11434` with the
[pinned Qwen 4B model](../engine/scripts/evaluate_embedding_representations.py).
The evaluator makes HTTP requests only for `--qwen`. It uses loopback and checks the installed
model digest. The study used Ollama 0.30.5. For repeated jobs on the same
public snapshot we reused parsed input and exact model/text batches in a
temporary cache. A history size can run independently.

```bash
uv sync --project engine --extra dev --locked
mkdir "$OUT"
cp engine/afterword_engine/reference/NOTICE.md "$OUT/"
uv run --project engine --locked python engine/scripts/build_book_reference.py \
  "$GOODBOOKS" "$OUT/goodbooks-v1.npz"
cmp "$OUT/goodbooks-v1.npz" engine/afterword_engine/reference/goodbooks-v1.npz

reader_study() {
  uv run --project engine --locked python engine/scripts/evaluate_reader_ranking.py \
    "$@" --phase test --bootstrap 2000
}
for data in goodbooks amazon; do
  if [[ "$data" == goodbooks ]]; then
    source_args=(goodbooks "$GOODBOOKS")
    readers=3000
    proxy=()
  else
    source_args=(amazon "$AMAZON" --since-year 2018)
    readers=2500
    proxy=(--catalog-proxy)
  fi
  common=("${source_args[@]}" --readers "$readers" --history 1 5 25 100)
  reader_study "${common[@]}" "${proxy[@]}" > "$OUT/$data-ranking.json"
  reader_study "${common[@]}" "${proxy[@]}" --discovery > "$OUT/$data-discovery.json"
  reader_study "${common[@]}" --retrieval > "$OUT/$data-retrieval.json"
  reader_study "${source_args[@]}" --readers "$readers" --history 25 \
    --similar 1 > "$OUT/$data-similar.json"
  reader_study "${source_args[@]}" --readers 2000 --history 25 \
    --reader-audit > "$OUT/$data-audit.json"
  reader_study "${source_args[@]}" --readers 600 --history 25 \
    --qwen > "$OUT/$data-qwen-ranking.json"
  reader_study "${source_args[@]}" --readers 600 --history 25 \
    --qwen --discovery > "$OUT/$data-qwen-discovery.json"
  reader_study "${source_args[@]}" --readers 600 --history 1 5 25 100 \
    --bge-cache "$BGE_CACHE" > "$OUT/$data-semantic.json"
done
reader_study bookcrossing "$BOOKCROSSING" --readers 2000 --history 25 \
  > "$OUT/bookcrossing-ranking.json"
reader_study bookcrossing "$BOOKCROSSING" --readers 2000 --history 25 \
  --reader-audit > "$OUT/bookcrossing-audit.json"
reader_study goodbooks "$GOODBOOKS" --readers 3000 --history 1 5 25 100 \
  --retrieval --compare-ease > "$OUT/goodbooks-ease.json"
reader_study amazon "$AMAZON" --since-year 2018 --readers 2500 --history 1 5 25 100 \
  --discovery --no-read-subjects > "$OUT/amazon-sparse.json"
```

Each evaluation command writes one report section to standard output. The archived
digest identifies the actual file used for scoring. A rebuild reproduced
it byte-for-byte on the study machine. Different numerical libraries or
platforms may change quantization or tie order.

## Checking outcomes on one installation

After running v5, the optional [outcome comparison](../engine/scripts/compare_scoring_outcomes.py)
can measure how the two base scorers would have ordered the same books.
Use a private SQLite backup of **one profile**, outside the checkout. This
is a local, read-only command. It needs no provider access.

```bash
uv run --project engine --locked python engine/scripts/compare_scoring_outcomes.py "$SNAPSHOT"
```

The report uses the existing outcome reconstruction, including reversals,
and requires feedback dated strictly after the recommendation. It checks
the original impression, book identity, score, input freshness and scoring
batch. It replays v5 with the archived adjustments. If the complete batch
matches, it computes the v4 base score on the same inputs, keeping the
original provider vectors, optional predictions and source weights. Shelf
boosts, interaction changes, fatigue, reranking and variety are outside
the comparison. Missing, erased and stale records cannot supply a score.

- **`rating_4plus`** compares explicit ratings of at least four stars with
  lower ratings. Unrated reads supply no label.
- **`save_vs_pass`** compares saves with passes. Opens and silence supply
  no label.
- Each outcome uses the earliest qualifying labeled impression per book
  identity. Only counts are shown below the existing evaluation minimums
  of 20 runs, 200 labeled impressions, 20 positives and 20 negatives.
  Above those minimums the report gives paired AUC estimates, using confidence
  and inverse propensity weights with a propensity floor of 0.2.

The report contains no titles or identifiers. It describes one reader's
observed choices among books already shown. It mixes dates and can reflect
exposure bias and changes in the reader's library or settings. Even a large
difference cannot tell us how the reader would have responded to unseen
books. Keep the report private. Changing shared ranking weights needs
evidence from independent readers.
