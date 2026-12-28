# Find similar surfaces more later favorites with local word matching

**Use the new matcher for local Find similar.** All [decision rules](similar-retrieval.md#decision-fixed-before-validation)
passed on validation and again on a separate test of 131,760 readers.
Starting with a catalog listing, the first eight included 2,458 more
books their readers later rated four or five stars. They also included
158 more one- or two-star books. Starting with the same book as a
reading history entry, with a catalog description when available, the
changes were +1,981 and +86. These are two searches by the same
readers, so the results cannot be added together.

**Title and author alone are harder.** On Books the bare query lost
467 high hits and 80 low hits, even though the high hits it retained
ranked well enough to improve mean reciprocal rank. About one bare
search in twelve found no link. The previous matcher filled every slot,
even at zero similarity. A cached empty search now offers a way back to
Discover. A stronger Discover score can change the order of matches,
but cannot fill an empty page.

**With community references off**, the listing and read cases still
gained on both sources. Bare queries lost 1,576 high hits on Books
and 1,808 on Kindle. Their MRR changes were −0.00650 and −0.00737.
The lower interval endpoints cleared the predeclared −0.015 floor
for sparse records, yet both losses are clear. Even with tags, Kindle
lost some ground without the references. The opt-out keeps all bundled
references out of the search. Skipping unsupported titles shortens the
results when a reader has little catalog information.

## Test results

Each reader supplied a query and one later review on a different day.
Their target competed against 119 other readers' choices. A high means
four or five stars, a low means one or two. No other reader's choice
counts as a negative. High MRR@8 averages the reciprocal rank of the
high targets, counting a miss or empty page as zero. Higher is better.
Changes are paired with 95% intervals from 2,000 resamples of whole
120-reader groups. A random full first page would score about 0.0226.

| Source | Seed | Previous MRR | New MRR | Change [95% interval] | High hits | Low hits |
|---|---|---:|---:|---:|---:|---:|
| Books | candidate | 0.18308 | 0.19648 | +0.01340 [+0.01214, +0.01462] | 16,133 → 16,745 | 1,638 → 1,679 |
| Books | read | 0.18801 | 0.19648 | +0.00846 [+0.00732, +0.00960] | 15,953 → 16,745 | 1,660 → 1,679 |
| Kindle | candidate | 0.22446 | 0.24293 | +0.01847 [+0.01688, +0.02003] | 18,805 → 20,651 | 1,010 → 1,127 |
| Kindle | read | 0.23207 | 0.24293 | +0.01086 [+0.00942, +0.01232] | 19,462 → 20,651 | 1,060 → 1,127 |

The candidate and read searches use the same text in the new matcher
when the read has a synopsis. The old read search ignored that synopsis.
Amazon descriptions stand in for verified read metadata. Live coverage
and text may differ. The tags and bare rows below test missing text.

The peer comparison subtracts how well the same target ranks for other
readers. The same-support comparison reranks exactly the books for
which the new matcher found a link. The last column includes only high
targets without a shared author with the query.

| Source | Seed | Peer-adjusted change | Same-support change | New-author highs | New-author change |
|---|---|---:|---:|---:|---:|
| Books | candidate | +0.01400 [+0.01274, +0.01523] | +0.01233 [+0.01108, +0.01353] | 50,747 | +0.00764 [+0.00644, +0.00885] |
| Books | read | +0.00892 [+0.00775, +0.01006] | +0.00850 [+0.00734, +0.00961] | 50,747 | +0.00751 [+0.00630, +0.00874] |
| Kindle | candidate | +0.01922 [+0.01765, +0.02078] | +0.01158 [+0.01024, +0.01290] | 49,565 | +0.01869 [+0.01689, +0.02044] |
| Kindle | read | +0.01143 [+0.00999, +0.01290] | +0.01000 [+0.00863, +0.01137] | 49,565 | +0.01211 [+0.01044, +0.01380] |

## Other query conditions

All differences compare with the previous matcher in the same condition.
The first four rows per source use both optional references. Off disables
both. Fit uses the same v10 personal fit for every order on a subset
of 4,800 readers per source. List adds one other reader's seed to the
query. Empty and shown are the new result rate and mean page size.

| Source | Condition | MRR change [95% interval] | High hit Δ | Low hit Δ | Empty | Shown |
|---|---|---:|---:|---:|---:|---:|
| Books | native/candidate | +0.01340 [+0.01214, +0.01462] | +612 | +41 | 0.68% | 7.79 |
| Books | native/read | +0.00846 [+0.00732, +0.00960] | +792 | +19 | 0.68% | 7.79 |
| Books | native/tags | +0.00366 [+0.00255, +0.00473] | +275 | −31 | 1.58% | 7.44 |
| Books | native/bare | +0.00115 [+0.00011, +0.00216] | −467 | −80 | 8.17% | 5.87 |
| Books | off/candidate | +0.01117 [+0.00990, +0.01244] | +252 | −6 | 0.84% | 7.75 |
| Books | off/read | +0.00678 [+0.00558, +0.00790] | +504 | −15 | 0.84% | 7.75 |
| Books | off/tags | +0.00043 [−0.00066, +0.00149] | −261 | −116 | 3.15% | 7.11 |
| Books | off/bare | −0.00650 [−0.00745, −0.00557] | −1,576 | −290 | 13.99% | 4.84 |
| Books | fit/read | +0.01073 [+0.00631, +0.01547] | +59 | −1 | 0.65% | 7.80 |
| Books | mixed/list | +0.02626 [+0.02481, +0.02758] | +1,743 | +177 | 0.00% | 8.00 |
| Kindle | native/candidate | +0.01847 [+0.01688, +0.02003] | +1,846 | +117 | 1.07% | 7.71 |
| Kindle | native/read | +0.01086 [+0.00942, +0.01232] | +1,189 | +67 | 1.07% | 7.71 |
| Kindle | native/tags | +0.00395 [+0.00266, +0.00530] | +387 | +17 | 3.77% | 7.03 |
| Kindle | native/bare | +0.00403 [+0.00288, +0.00517] | +36 | −10 | 8.05% | 6.00 |
| Kindle | off/candidate | +0.01439 [+0.01288, +0.01584] | +1,295 | +73 | 1.16% | 7.68 |
| Kindle | off/read | +0.00726 [+0.00575, +0.00869] | +745 | +25 | 1.16% | 7.68 |
| Kindle | off/tags | −0.00372 [−0.00504, −0.00242] | −694 | −97 | 8.34% | 6.13 |
| Kindle | off/bare | −0.00737 [−0.00840, −0.00633] | −1,808 | −196 | 16.42% | 4.35 |
| Kindle | fit/read | +0.01575 [+0.01014, +0.02146] | +148 | +11 | 1.12% | 7.68 |
| Kindle | mixed/list | +0.03049 [+0.02896, +0.03202] | +3,084 | +163 | 0.01% | 7.99 |

## Which searches changed?

All rows use the read query with a catalog synopsis where available.
Hit rates are conditional on the target rating. Three-star targets are
neither high nor low. The groups overlap. The two query rating rows
also omit three-star queries. Treat these as descriptive comparisons.

| Source | Group | Highs | Lows | High MRR change | High hit rate | Low hit rate |
|---|---|---:|---:|---:|---:|---:|
| Books | Shared author | 4,583 | 185 | +0.01896 | 99.59% → 100.00% | 99.46% → 100.00% |
| Books | New author | 50,747 | 6,536 | +0.00751 | 22.44% → 23.97% | 22.58% → 22.86% |
| Books | Liked seed | 48,769 | 4,293 | +0.00878 | 29.67% → 31.11% | 21.66% → 21.73% |
| Books | Low-rated seed | 3,981 | 1,820 | +0.00371 | 21.15% → 22.88% | 30.99% → 31.59% |
| Books | Seed description | 43,017 | 5,242 | +0.00950 | 28.71% → 30.45% | 25.20% → 25.35% |
| Books | No seed description | 12,313 | 1,479 | +0.00482 | 29.25% → 29.61% | 22.92% → 23.66% |
| Books | Target description | 42,019 | 5,058 | +0.00847 | 29.32% → 31.06% | 25.82% → 25.92% |
| Books | No target description | 13,311 | 1,663 | +0.00843 | 27.31% → 27.74% | 21.29% → 22.13% |
| Kindle | Shared author | 8,091 | 173 | +0.00321 | 100.00% → 100.00% | 100.00% → 100.00% |
| Kindle | New author | 49,565 | 4,295 | +0.01211 | 22.94% → 25.34% | 20.65% → 22.21% |
| Kindle | Liked seed | 51,603 | 2,765 | +0.01124 | 35.20% → 37.31% | 22.10% → 23.51% |
| Kindle | Low-rated seed | 2,826 | 1,170 | +0.00546 | 20.67% → 21.59% | 26.07% → 27.26% |
| Kindle | Seed description | 45,237 | 3,567 | +0.01298 | 32.83% → 35.33% | 23.47% → 25.51% |
| Kindle | No seed description | 12,419 | 901 | +0.00312 | 37.13% → 37.60% | 24.75% → 24.08% |
| Kindle | Target description | 43,649 | 3,297 | +0.00917 | 33.06% → 35.14% | 24.33% → 25.54% |
| Kindle | No target description | 14,007 | 1,171 | +0.01612 | 35.93% → 37.92% | 22.03% → 24.34% |

## Validation and coverage

Validation selected 32,880 readers from each source. Both sources
passed before the test opened. The same threshold had to hold for
each source, with no pooling.

| Source | Seed | MRR change [95% interval] | Peer-adjusted change | High hit Δ | Low hit Δ |
|---|---|---:|---:|---:|---:|
| Books | candidate | +0.01339 [+0.01155, +0.01519] | +0.01395 [+0.01209, +0.01577] | +272 | +50 |
| Books | read | +0.00854 [+0.00690, +0.01036] | +0.00896 [+0.00731, +0.01079] | +375 | +55 |
| Kindle | candidate | +0.01988 [+0.01768, +0.02197] | +0.02045 [+0.01824, +0.02254] | +797 | +55 |
| Kindle | read | +0.01122 [+0.00915, +0.01329] | +0.01174 [+0.00968, +0.01384] | +508 | +29 |

The [sampler](similar-retrieval.md#readers-and-pools) takes the smallest
eligible account hashes up to the raw cap. The next columns count
removals for other-format reviews, missing or indistinct works, conflicts
inside a group and an incomplete final group. No selected account
appeared in the filtered Books file.

| Phase | Source | Raw | Other format | Works | Conflict | Tail | Used | Highs and lows | Highs first |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Validation | Books | 80,000 | 27,141 | 19,320 | 632 | 27 | 32,880 | 27,843 / 3,334 | 13.92% → 15.44% |
| Validation | Kindle | 80,000 | 39,049 | 6,242 | 1,764 | 65 | 32,880 | 28,506 / 2,320 | 18.25% → 19.76% |
| Test | Books | 160,000 | 54,109 | 38,947 | 1,327 | 97 | 65,520 | 55,330 / 6,721 | 13.91% → 15.38% |
| Test | Kindle | 160,000 | 77,794 | 12,164 | 3,688 | 114 | 66,240 | 57,656 / 4,468 | 18.40% → 19.69% |

The final column is the share of high targets at rank one, before
and after. Repeated titles across groups, later metadata and the
selection of two-review accounts limit generalization. A review is a
proxy for reader interest. These pools cannot tell us whether a reader
considered two books similar or how their saves will change in a large
live catalog. The test does not measure real personal lists, negative
anchors or semantic search.

## Reproduction and integration

Use the [frozen study and commands](https://github.com/sgerner/bookward/blob/67af08be60e734df627a1712f29499ac7b3de823/docs/similar-retrieval.md#reproduction)
with that commit's lockfile and pinned releases. Both reports used code
fingerprint
`1f867925d32ada867a0a0ef73fb66e9f7a3f6b90daab3827521f55cec99328dd`
and plan SHA-256
`354134117a1132209cdaf9bd33f758b385b0eccca63884d76711dad632cd16e5`.

After the test, the serving implementation added a shortcut for terms
absent from a query and integrated the separate multiple-anchor UI.
In a one-off local check, the optimized code gave the same scores as
the frozen code on 755 development queries over 90,600 query–candidate
pairs. These included bare, tagged, candidate, mixed and longer list
queries with and without references. A [regression test](../engine/tests/test_similar_retrieval_study.py)
also checks fixed scores from the frozen commit on a small public example.

For a “Less like” search, matching a negative group subtracts half
its average similarity. Each group's community similarity is clipped
at zero before subtraction. An opposing vector from the negative group
alone cannot create a local match. Removing nonpositive results can leave
the page empty. The reader can remove a “Less like” book or clear the filter.
The similarity search does not send new text to an embedding provider.
The default Discover scoring policy remains v10.
