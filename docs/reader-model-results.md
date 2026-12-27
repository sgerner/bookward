# Reader ranking results for v6

**In the first eight results, v6 found 3.31 books the reader rated four
or five stars, up from 3.04 with v5.** Across 2,332 new Goodbooks readers,
that is 627 additional highly rated books. There were six fewer one- or
two-star books, a difference small enough to be explained by chance.
The gain also reached unfamiliar authors.

The current scorer keeps the v6 reader model. It adds a
[v7 refinement for longer histories](topic-transfer.md) and
[v8 treatment of sparse descriptions](sparse-catalog-results.md)
with the default local text matcher. The Goodbooks high and low counts were unchanged
in a v7 regression check. The results here refer to the original v6 study.

The [locked comparison](reader-model-study.md#locked-confirmation-plan)
passed its primary and transfer criteria. It used only public data, the
existing local text matcher and the [bundled references](reader-ranking.md#how-v6-uses-this-reference).
It did not change the embedding model or use LLM predictions. Results
apply to ordering a given pool. A live installation still needs good
sources, accurate metadata and feedback from its readers.

There is a tradeoff. In a [separate test of books people actually
chose](judged-transfer.md#results), 3,696 Kindle readers had both a high
and a lower rating. With subjects available, v6 put the high-rated book
first in 57.79% of those comparisons on average, down from 58.20% for v5.
The difference was smaller when the earlier books had no subjects.
Finding more high-rated books in a large mixed pool and distinguishing
favorites among likely choices are different tasks.

## Reading the results

* **High** counts four- and five-star books and **low** counts one- and
  two-star books in the first eight after diversification. A larger high
  count and a smaller low count are preferable. Fractions divide by all
  observed ratings in those positions, including three-star books.
  Unknowns count toward neither side. An unfamiliar author has no match
  in that reader's input history.
* **High AUC** measures how often a high-rated book outscores another
  observed book rated below four. **Avoid-low AUC** compares books rated
  above two with those rated one or two. Both use the full pool before
  diversification and give half credit for ties. They average over readers
  with both classes. A dash indicates insufficient labels. Reciprocal rank
  gives the first high hit 1 point in first place, ½ in second, down to ⅛
  in eighth and zero if absent.
* **Δ** is v6 minus v5 unless another comparison is named. Brackets show
  paired 95% bootstrap intervals from 2,000 draws of readers or entire
  inventory groups. All comparisons hold inventory and embeddings fixed.
  The intervals describe each comparison individually. Rounding can hide
  small changes. Repeated views of a sample are correlated.

## Primary result

Each reader contributed 25 prior ratings. We mixed the next 24 distinct
works with 96 alternatives. Of the 2,332 readers, 785 got more high hits,
389 got fewer and 1,158 were unchanged. High AUC used 2,146 readers and
avoid-low AUC used 1,384.

| Goodbooks, 25 prior ratings | v5 → v6 | Change [95% interval] |
| --- | ---: | ---: |
| High | 3.0386 → 3.3075 | +0.2689 [+0.2285, +0.3083] |
| Low | 0.0802 → 0.0776 | −0.0026 [−0.0107, +0.0051] |
| Low fraction | 0.0226 → 0.0204 | −0.0023 [−0.0043, 0.0000] |
| High fraction | 0.8580 → 0.8687 | +0.0107 [+0.0056, +0.0161] |
| High, unfamiliar authors | 1.6334 → 1.7380 | +0.1046 [+0.0712, +0.1381] |
| Low, unfamiliar authors | 0.0579 → 0.0562 | −0.0017 [−0.0086, +0.0051] |
| High AUC | 0.6860 → 0.6878 | +0.0018 [−0.0004, +0.0038] |
| Avoid-low AUC | 0.7117 → 0.7203 | +0.0086 [+0.0055, +0.0117] |
| Five stars | 1.8684 → 2.0455 | +0.1771 [+0.1449, +0.2105] |
| First high, reciprocal rank | 0.6313 → 0.6599 | +0.0286 [+0.0187, +0.0388] |

The high-hit gain exceeded the required 0.10. The upper bound on added
low hits was about 0.005 per eight, below the 0.015 limit. The low fraction
also passed its upper limit. Avoid-low AUC improved. High AUC cleared its
non-inferiority bound, though its interval includes zero change. Finding
more favorites among alternatives and predicting how a reader will
rate two known choices are distinct tasks.

## Transfer to Amazon Books and Kindle Store

Histories of five use the reader's first qualifying later review and 39
alternatives from the same quarter. Histories of ten use eight later
reviews and 32 alternatives sampled by earlier review frequency. Only
the latter support within-reader AUC. Each **sparse** row hides the
subjects of earlier reads. Its paired row restores them. The remaining
metadata stays the same.

| Amazon history | Readers | High, v5 → v6 | Δ high [95% interval] | Δ low [95% interval] |
| --- | ---: | ---: | ---: | ---: |
| Books 5 sparse | 19,200 | 0.2793 → 0.2958 | +0.0165 [+0.0139, +0.0191] | +0.0015 [+0.0005, +0.0025] |
| Books 5 | 19,200 | 0.3404 → 0.3609 | +0.0205 [+0.0174, +0.0236] | +0.0021 [+0.0010, +0.0033] |
| Kindle 5 sparse | 19,200 | 0.3269 → 0.3418 | +0.0149 [+0.0121, +0.0178] | +0.0007 [−0.0002, +0.0016] |
| Kindle 5 | 19,200 | 0.3147 → 0.3848 | +0.0701 [+0.0646, +0.0752] | +0.0045 [+0.0031, +0.0059] |
| Books 10 sparse | 468 | 2.6068 → 2.8355 | +0.2286 [+0.1581, +0.2991] | +0.0043 [−0.0128, +0.0214] |
| Books 10 | 468 | 3.0876 → 3.2350 | +0.1474 [+0.0854, +0.2095] | +0.0085 [−0.0021, +0.0192] |
| Kindle 10 sparse | 1,911 | 2.2977 → 2.4050 | +0.1073 [+0.0764, +0.1355] | +0.0010 [−0.0068, +0.0089] |
| Kindle 10 | 1,911 | 2.2318 → 2.6724 | +0.4406 [+0.3919, +0.4908] | +0.0105 [−0.0016, +0.0215] |

The sparse five-review tests both passed the 0.005 minimum gain. For
every 1,000 readers that meant about 16 additional highly rated Books
picks and 15 additional Kindle picks, alongside roughly one or two extra
low-rated picks. With subjects available the increase in low hits was
clear in both samples. The fraction rated low among recovered reviews
changed little. Use both measures when weighing this tradeoff.

| Amazon history | Low fraction, v5 → v6 | Δ low fraction [95% interval] | Δ high minus low [95% interval] | Δ high AUC [95% interval] |
| --- | ---: | ---: | ---: | ---: |
| Books 5 sparse | 0.0872 → 0.0866 | −0.0006 [−0.0035, +0.0024] | +0.0150 [+0.0121, +0.0179] | — |
| Books 5 | 0.0850 → 0.0851 | +0.0001 [−0.0026, +0.0028] | +0.0184 [+0.0153, +0.0216] | — |
| Kindle 5 sparse | 0.0558 → 0.0552 | −0.0006 [−0.0027, +0.0016] | +0.0142 [+0.0112, +0.0170] | — |
| Kindle 5 | 0.0569 → 0.0569 | −0.0001 [−0.0036, +0.0036] | +0.0656 [+0.0599, +0.0710] | — |
| Books 10 sparse | 0.0378 → 0.0363 | −0.0015 [−0.0072, +0.0041] | +0.2244 [+0.1538, +0.2970] | +0.0048 [−0.0081, +0.0171] |
| Books 10 | 0.0392 → 0.0397 | +0.0005 [−0.0022, +0.0034] | +0.1389 [+0.0769, +0.2030] | +0.0050 [−0.0079, +0.0174] |
| Kindle 10 sparse | 0.0460 → 0.0443 | −0.0016 [−0.0045, +0.0013] | +0.1062 [+0.0759, +0.1366] | +0.0021 [−0.0048, +0.0091] |
| Kindle 10 | 0.0464 → 0.0423 | −0.0041 [−0.0086, −0.0001] | +0.4301 [+0.3778, +0.4809] | +0.0041 [−0.0075, +0.0163] |

High AUC used 211 Books and 860 Kindle readers with ten prior reviews.
There is little evidence of improved discrimination for these readers.
The observed gains include unfamiliar authors and five-star picks.
The last column counts positions without a direct Goodbooks work match.

| Amazon history | High, unfamiliar authors, v5 → v6 | Δ low, unfamiliar | Δ five stars | Δ reciprocal rank | Outside exact works, v5 → v6 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Books 5 sparse | 0.2232 → 0.2398 | +0.0015 | +0.0146 | +0.0101 | 7.4356 → 7.4450 |
| Books 5 | 0.2843 → 0.3049 | +0.0022 | +0.0181 | +0.0101 | 7.5168 → 7.5513 |
| Kindle 5 sparse | 0.2120 → 0.2271 | +0.0008 | +0.0129 | +0.0075 | 7.3522 → 7.3664 |
| Kindle 5 | 0.2096 → 0.2740 | +0.0045 | +0.0606 | +0.0316 | 7.8176 → 7.6115 |
| Books 10 sparse | 2.0833 → 2.3077 | +0.0043 | +0.1880 | +0.0039 | 7.1688 → 7.2265 |
| Books 10 | 2.5684 → 2.7350 | +0.0085 | +0.1389 | +0.0102 | 7.4338 → 7.5427 |
| Kindle 10 sparse | 1.7598 → 1.8692 | +0.0016 | +0.0905 | +0.0106 | 7.2318 → 7.2779 |
| Kindle 10 | 1.7248 → 2.1722 | +0.0105 | +0.3443 | +0.0316 | 7.7190 → 7.6463 |

The separate [long-history study](long-discovery.md) found **+0.126**
high hits per eight [0.088, 0.162] among 1,552 Kindle readers with 100
prior works, including +0.077 high hits by unfamiliar authors. The 320
readers with 250 prior works gained 0.106 [0.016, 0.191]. The latter
sample contains only 20 independent groups. A [follow-up comparison](recent-discovery.md)
gives groups of readers identical inventories to measure personalization.

## What contributed

Each cell below subtracts the specified control from v6. The first
three columns keep just one change to v5. The others remove a component
of v6. The interests arm includes the changes to store labels and
familiar authors. Removing the catalog leaves native subjects, titles,
reader preferences and the collaborative model. Removing Seattle also
removes inferred topics. Removing just the inferred topics keeps direct
subject matches. These effects overlap and cannot be added together.

| v6 minus control, high | Model only | Interests only | Store filter only | No catalog | No Seattle | No lists | No inferred topics [95% interval] |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Goodbooks 25 | 0.0000 | +0.2689 | +0.2689 | 0.0000 | 0.0000 | 0.0000 | 0.0000 [0.0000, 0.0000] |
| Books 5 sparse | +0.0164 | +0.0001 | +0.0165 | +0.0146 | +0.0135 | 0.0000 | +0.0071 [+0.0051, +0.0091] |
| Books 5 | +0.0205 | 0.0000 | +0.0205 | +0.0013 | +0.0014 | 0.0000 | +0.0009 [+0.0002, +0.0016] |
| Kindle 5 sparse | +0.0149 | 0.0000 | +0.0149 | +0.0129 | +0.0125 | 0.0000 | +0.0070 [+0.0048, +0.0092] |
| Kindle 5 | +0.0701 | 0.0000 | +0.0300 | +0.0036 | +0.0037 | 0.0000 | +0.0037 [+0.0020, +0.0055] |
| Books 10 sparse | +0.2222 | +0.0021 | +0.2286 | +0.1902 | +0.1966 | 0.0000 | +0.0897 [+0.0385, +0.1411] |
| Books 10 | +0.1474 | +0.0021 | +0.1474 | +0.0235 | +0.0214 | 0.0000 | +0.0085 [−0.0064, +0.0256] |
| Kindle 10 sparse | +0.1078 | −0.0005 | +0.1073 | +0.0706 | +0.0670 | 0.0000 | +0.0115 [−0.0115, +0.0340] |
| Kindle 10 | +0.4406 | 0.0000 | +0.1518 | +0.0267 | +0.0230 | 0.0000 | +0.0073 [−0.0084, +0.0230] |

The learned model accounted for the Goodbooks gain, where almost every
work had a direct match. Most Amazon books fell outside the reference.
There the interest features mattered, especially removing generic Kindle
store labels and filling gaps in history subjects. The weak topic clues
exceeded the required 0.003 gain in both sparse five-review groups.
Turning off list links had no visible effect on these high-hit counts.
They have little coverage here.

### How much do the stars help?

These controls use the same history books with ratings shuffled within
each reader or replaced by four stars. Results again subtract the control
from v6. A negative low difference means real ratings kept more poorly
rated books out of the first eight.

| Prior ratings | Δ high vs shuffled | Δ low vs shuffled | Δ high vs all fours | Δ low vs all fours | Δ high AUC vs all fours |
| --- | ---: | ---: | ---: | ---: | ---: |
| Goodbooks 25 | +0.4031 | −0.0506 | +0.1492 | −0.0472 | +0.0333 |
| Books 5 sparse | +0.0009 | −0.0027 | −0.0209 | −0.0108 | — |
| Books 5 | +0.0023 | −0.0020 | −0.0283 | −0.0154 | — |
| Kindle 5 sparse | +0.0083 | −0.0022 | −0.0147 | −0.0071 | — |
| Kindle 5 | +0.0093 | −0.0023 | −0.0173 | −0.0083 | — |
| Books 10 sparse | +0.1346 | +0.0064 | −0.1368 | −0.0470 | +0.0192 |
| Books 10 | +0.1303 | +0.0128 | −0.1410 | −0.0427 | +0.0315 |
| Kindle 10 sparse | +0.0628 | −0.0068 | −0.1214 | −0.0366 | −0.0051 |
| Kindle 10 | +0.0701 | −0.0141 | −0.1392 | −0.0513 | +0.0001 |

Treating all earlier reads as likes recovered more eventual Amazon
choices, both highly and poorly rated. A model optimized only for which
books are reviewed can reward repeated disappointments. Goodbooks gave
clearer evidence for using actual ratings. The controls do not justify
discarding negative feedback.

## Sensitivity to missing labels

After freezing the pools and order, we joined further reviews by exact
item key. The high-hit gains persisted. The added reviews give only
five Books and 17 Kindle readers with both high and other ratings in
the five-review samples. In the latter group the change in high AUC
has an interval of −0.357 to +0.111. These tiny subsets cannot resolve
a change in discrimination.

| Frozen pool | Added ratings | Readers affected | High, v5 → v6 | Δ high [95% interval] | Δ low | Δ high AUC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Goodbooks 25 | 5,849 | 1,899 | 3.3838 → 3.6728 | +0.2890 [+0.2483, +0.3276] | −0.0043 | +0.0023 |
| Books 5 | 21 | 21 | 0.3410 → 0.3615 | +0.0205 [+0.0173, +0.0236] | +0.0021 | 0.0000 |
| Kindle 5 | 108 | 107 | 0.3172 → 0.3874 | +0.0702 [+0.0646, +0.0755] | +0.0045 | −0.1176 |
| Books 10 | 0 | 0 | 3.0876 → 3.2350 | +0.1474 [+0.0854, +0.2095] | +0.0085 | +0.0050 |
| Kindle 10 | 10 | 10 | 2.2334 → 2.6750 | +0.4417 [+0.3925, +0.4919] | +0.0105 | +0.0038 |

## Changes in embedding and catalog

These checks hold the embedding constant across v5 and v6 within a row.
BGE uses `BAAI/bge-small-en-v1.5` and Qwen uses `qwen3-embedding:4b`.
The 1,205 Book-Crossing readers repeat an earlier test. Treat them as
a regression check. Qwen on Books with ten prior reviews and subjects
has an uncertain high-hit gain. Other providers, languages and embedding
sizes can behave differently.

| Embedding and history | High, v5 → v6 | Δ high [95% interval] | Δ low | Δ high, unfamiliar | Δ high AUC |
| --- | ---: | ---: | ---: | ---: | ---: |
| BGE Goodbooks 25 | 2.9481 → 3.2316 | +0.2834 [+0.2414, +0.3246] | −0.0034 | +0.0939 | +0.0028 |
| BGE Books 5 sparse | 0.3145 → 0.3228 | +0.0083 [+0.0056, +0.0109] | +0.0009 | +0.0076 | — |
| BGE Books 5 | 0.3471 → 0.3548 | +0.0077 [+0.0055, +0.0098] | +0.0004 | +0.0072 | — |
| BGE Kindle 5 sparse | 0.3095 → 0.3146 | +0.0051 [+0.0032, +0.0070] | −0.0004 | +0.0042 | — |
| BGE Kindle 5 | 0.3035 → 0.3360 | +0.0324 [+0.0284, +0.0367] | +0.0017 | +0.0246 | — |
| BGE Books 10 sparse | 2.6709 → 2.7778 | +0.1068 [+0.0513, +0.1645] | −0.0128 | +0.1111 | +0.0085 |
| BGE Books 10 | 3.0085 → 3.0983 | +0.0897 [+0.0321, +0.1453] | −0.0107 | +0.1026 | +0.0017 |
| BGE Kindle 10 sparse | 2.2030 → 2.2543 | +0.0513 [+0.0272, +0.0733] | −0.0016 | +0.0539 | +0.0016 |
| BGE Kindle 10 | 2.1832 → 2.5086 | +0.3255 [+0.2847, +0.3658] | +0.0162 | +0.3103 | +0.0091 |
| BGE Book-Crossing 25 | 2.7776 → 2.8448 | +0.0672 [+0.0423, +0.0913] | +0.0050 | +0.0539 | +0.0041 |
| Qwen Goodbooks 25 | 3.0708 → 3.3289 | +0.2581 [+0.2178, +0.2985] | −0.0030 | +0.0901 | +0.0014 |
| Qwen Books 10 sparse | 2.9893 → 3.0684 | +0.0791 [+0.0278, +0.1282] | 0.0000 | +0.0855 | +0.0022 |
| Qwen Books 10 | 3.2735 → 3.2991 | +0.0256 [−0.0278, +0.0791] | +0.0064 | +0.0470 | −0.0025 |
| Qwen Kindle 10 sparse | 2.5411 → 2.5709 | +0.0298 [+0.0052, +0.0549] | −0.0005 | +0.0356 | +0.0062 |
| Qwen Kindle 10 | 2.4443 → 2.7561 | +0.3119 [+0.2690, +0.3532] | +0.0084 | +0.3072 | +0.0057 |
| Local Book-Crossing 25 | 3.0788 → 3.1568 | +0.0780 [+0.0556, +0.1021] | −0.0008 | +0.0523 | +0.0027 |

The next tests thin the exact keys available to both arms while retaining
author averages. The no-reference case removes the collaborative file and
history tags, retaining the interest indexes in v6. The two alternate
pools use the training catalog independent of test choices. Qwen shows
little benefit in the no-reference condition. The local matcher improved
even with 1,000 candidates, where the absolute hit rate was lower.

| Goodbooks variation | Readers | High, v5 → v6 | Δ high [95% interval] | Δ low | Δ high AUC | Δ high with Qwen |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 25% exact keys | 2,332 | 2.8027 → 2.8525 | +0.0497 [+0.0274, +0.0716] | −0.0043 | −0.0025 | +0.0386 |
| 50% exact keys | 2,332 | 2.7483 → 2.8096 | +0.0613 [+0.0407, +0.0828] | −0.0017 | −0.0002 | +0.0656 |
| 75% exact keys | 2,332 | 2.8834 → 3.0356 | +0.1522 [+0.1222, +0.1818] | +0.0009 | +0.0017 | +0.1484 |
| No reference, sparse | 2,332 | 2.8023 → 2.8885 | +0.0862 [+0.0622, +0.1111] | −0.0009 | +0.0119 | −0.0030 |
| Similar authors or topics | 2,332 | 2.8881 → 3.2178 | +0.3298 [+0.2890, +0.3666] | +0.0077 | +0.0018 | +0.3319 |
| 1,000 candidates | 500 | 1.2780 → 1.4620 | +0.1840 [+0.1200, +0.2520] | −0.0060 | +0.0021 | +0.1400 |

For context, the following history sizes were evaluated **during model
selection**. The groups overlap and the 100-rating group selects readers
with longer histories. They are separate from the fresh test.

| Goodbooks validation | Readers | High, v5 → v6 | Δ high | Δ low | Δ high AUC | Δ high with Qwen |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 5 | 3,281 | 2.5474 → 2.6416 | +0.0942 | +0.0015 | +0.0002 | +0.0872 |
| 10 | 3,281 | 2.8116 → 3.0155 | +0.2039 | −0.0015 | −0.0002 | +0.2140 |
| 25 | 3,281 | 2.9774 → 3.2582 | +0.2807 | −0.0085 | +0.0038 | +0.2575 |
| 100 | 1,071 | 2.9216 → 3.0915 | +0.1699 | −0.0009 | +0.0040 | +0.2054 |

## Cost and scope

With cached vectors for 120 candidates and 25 prior ratings, median local
ranking time increased from 9.2 to 11.8 ms. With the same Qwen vectors
it increased from 19.3 to 23.9 ms. These are small measurements over 24
validation readers on a Ryzen AI 9 HX 375 using one BLAS thread. They
exclude fetching, embedding, I/O and the variety pass. Loading the
additional indexes increased one process's resident memory by about
30 MiB. The [installation notes](reader-ranking.md#using-the-new-signals)
cover file sizes and how to opt out.

Goodbooks order is approximate. Review counts condition on future
activity. Alternatives can be excellent books the reader never reviewed.
Some metadata and library associations postdate the target reviews.
Differences between samples can reflect their pools, available subjects,
reader populations and rating habits. The base comparison excludes the
publication-era adjustment, shelf state, provider averages, paid scores
and feedback. It includes Discover's variety pass. Live interaction
personalization, exposure fatigue, optional reranking and exploration
can further change what a reader sees. The digest selects from stored
scores with its own rules. For as-shown saves, passes, completions,
abandoned books and ratings, use [outcome analysis](outcome-analysis.md)
separately.

## Equal scores in Discover

The evaluator preserves pool order for equal scores. Discover can use
feedback and then the newest candidate ID to break a tie. In a [local
serving fixture](../engine/tests/test_reader_serving_parity.py), stored
scores and the first eight after filtering and diversification matched
the direct scorer when the inputs used the database order.

We repeated the three local comparisons below with native subjects,
changing only the tie order before diversification. **Reverse** puts
higher pool IDs first. **Random** uses one independent permutation per
reader, shared between v5 and v6. We used Python's `Random(2612)` anew
per catalog and sampled a permutation of the pool indices in reader
order. The three score columns are changes in high hits from v5 to v6.
The last column counts readers whose v6 top eight included a different
book on reversing ties.

| Catalog | Original | Reverse | Random | Changed sets |
| --- | ---: | ---: | ---: | ---: |
| Goodbooks 25 | +0.2689 | +0.2727 | +0.2753 | 198 / 2,332 |
| Books 10 | +0.1474 | +0.1453 | +0.1432 | 74 / 468 |
| Kindle 10 | +0.4406 | +0.4511 | +0.4469 | 407 / 1,911 |

Individual readers can see different books. All three aggregate gains
persisted. The low-hit change varied by at most 0.0022 between orders
within a catalog. None of the tie orders models a particular live feed.

## Reproduction

Use the [pinned inputs and model caches](reader-ranking.md#reproduction),
[reference checksums](reader-model-study.md#locked-confirmation-plan)
and [evaluation script](../engine/scripts/evaluate_reader_model.py).
The study reused verified parsed records and cached embeddings between
runs. The examples below use the standalone script and write aggregate
JSON. Set `OUT` to a new directory. The optional semantic comparisons
reuse these commands with `--bge-cache "$BGE_CACHE"` or `--qwen`.

```bash
uv sync --project engine --extra dev --locked
mkdir -p "$OUT"

evaluate_reader_policy() {
  uv run --project engine --locked python engine/scripts/evaluate_reader_model.py \
    --bootstrap 2000 "$@"
}

evaluate_reader_policy goodbooks "$GOODBOOKS" --phase test \
  --controls --extended-judgments > "$OUT/goodbooks.json"
for category in books kindle
do
  for tags in native sparse
  do
    args=(--phase test --controls --extended-judgments)
    if [ "$tags" = sparse ]; then args+=(--no-read-subjects); fi
    evaluate_reader_policy "$category" "$AMAZON" "${args[@]}" \
      > "$OUT/$category-$tags.json"
    evaluate_reader_policy "$category" "$AMAZON" "${args[@]}" \
      --inventory contemporary --readers 19200 > "$OUT/$category-$tags-five.json"
  done
done

for share in 25 50 75
do
  evaluate_reader_policy goodbooks "$GOODBOOKS" --phase test \
    --reference-percent "$share" > "$OUT/keys-$share.json"
done
evaluate_reader_policy goodbooks "$GOODBOOKS" --phase test \
  --cold --no-read-subjects --controls > "$OUT/cold.json"
evaluate_reader_policy goodbooks "$GOODBOOKS" --phase test --inventory topics > "$OUT/topics.json"
evaluate_reader_policy goodbooks "$GOODBOOKS" --phase test --inventory large \
  --readers 500 > "$OUT/large.json"
evaluate_reader_policy bookcrossing "$BOOKCROSSING" --phase test --controls > "$OUT/book-crossing.json"
for history in 5 10 25 100
do
  evaluate_reader_policy goodbooks "$GOODBOOKS" --phase validation \
    --history "$history" > "$OUT/validation-$history.json"
done
```
