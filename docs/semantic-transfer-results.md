# More relevant picks with the existing small embedding model

For readers with **6–13 ratings**, v9 recovered **4,824 more books
rated four or five stars** in the first eight recommendations on
65,544 held-out histories. That is a 5.2% increase over v8's 93,403.
There were also 102 more one- or two-star books. Low ratings made up a
slightly smaller fraction of the results readers had actually reviewed.

The [study](semantic-transfer.md) passed every required comparison in
validation and test. Bookward uses the change for **6–24 distinct rated
works**, after excluding the candidate when appropriate. The smaller
14–24 sample supports the extension with less precision. Only FastEmbed
with `BAAI/bge-small-en-v1.5` qualifies. It keeps the same 384 dimensions,
embedding cache and model. This policy works with or without the optional
community reference. Exact reference work matches keep their previous
treatment.

## What the experiment measured

Twelve readers had the same 48 books to choose from. Each had reviewed
four of those books after their history ended. We counted how many of
those four appeared in the first eight after diversification. A book
without a judgment from that reader counts toward neither high nor low.
We also tested a separate list restricted to authors new to that reader.
Its counts are separate from the mixed page.

| Catalog | Readers | Extra high | Extra low | Extra high by unfamiliar authors | Extra high on unfamiliar-only page |
| --- | ---: | ---: | ---: | ---: | ---: |
| Books | 20,760 | 1,006 | 29 | 443 | 465 |
| Kindle | 44,784 | 3,818 | 73 | 681 | 822 |
| Total | 65,544 | 4,824 | 102 | 1,124 | 1,287 |

A popular book might appear on everyone's list. For “high above peers”
we subtract how often the other eleven readers received the same highly
rated targets. This difference improved in both catalogs. Among listings
without a description, the net gains were 974 high hits in Books and
3,731 in Kindle. That accounts for 4,705 of 4,824 extra highs. In
that same subset there were also 156 extra low hits.
The score changes combine more trust in direct evidence, bounded title
and author matches, and the existing author-level reference estimate.

AUC measures agreement with a reader's high versus other ratings,
or ratings above two versus low ones. Ties count half. Only readers
with both classes contribute. For Books the two denominators were
8,663 and 5,129. For Kindle they were 14,761 and 7,541. The last row
ranks only the four judged titles. All intervals use 2,000 paired
resamples of whole reader groups.

| Mean per reader or fraction | Books, v8 → v9 | Change [95% interval] | Kindle, v8 → v9 | Change [95% interval] |
| --- | ---: | ---: | ---: | ---: |
| High | 1.4737 → 1.5221 | +0.0485 [+0.0440, +0.0528] | 1.4025 → 1.4878 | +0.0853 [+0.0813, +0.0889] |
| Low | 0.1042 → 0.1056 | +0.0014 [+0.0002, +0.0026] | 0.0596 → 0.0613 | +0.0016 [+0.0009, +0.0023] |
| High minus low | 1.3695 → 1.4165 | +0.0471 [+0.0424, +0.0519] | 1.3429 → 1.4265 | +0.0836 [+0.0797, +0.0875] |
| High above peers | 0.9975 → 1.0497 | +0.0522 [+0.0475, +0.0570] | 0.8921 → 0.9846 | +0.0925 [+0.0883, +0.0968] |
| High by unfamiliar authors | 1.1945 → 1.2158 | +0.0213 [+0.0178, +0.0250] | 0.9664 → 0.9816 | +0.0152 [+0.0128, +0.0176] |
| High on unfamiliar-only page | 1.2099 → 1.2323 | +0.0224 [+0.0188, +0.0261] | 0.9886 → 1.0069 | +0.0184 [+0.0159, +0.0208] |
| Judged positions | 1.7038 → 1.7581 | +0.0543 [+0.0495, +0.0590] | 1.5582 → 1.6479 | +0.0897 [+0.0857, +0.0938] |
| High fraction among judged | 0.86492 → 0.86577 | +0.00086 [−0.00011, +0.00182] | 0.90008 → 0.90282 | +0.00274 [+0.00212, +0.00337] |
| Low fraction among judged | 0.06115 → 0.06006 | −0.00109 [−0.00177, −0.00044] | 0.03828 → 0.03718 | −0.00109 [−0.00154, −0.00066] |
| High AUC | 0.56093 → 0.56071 | −0.00022 [−0.00220, +0.00168] | 0.57389 → 0.57700 | +0.00311 [+0.00161, +0.00462] |
| Avoid-low AUC | 0.57240 → 0.57172 | −0.00068 [−0.00328, +0.00181] | 0.58405 → 0.58695 | +0.00290 [+0.00066, +0.00521] |
| Mean rating of first three judged choices | 4.3658 → 4.3669 | +0.0011 [−0.0003, +0.0025] | 4.4764 → 4.4775 | +0.0011 [+0.0002, +0.0019] |

Among the four books a reader chose, both AUCs improved slightly for
Kindle. Books showed no clear difference. Most of the additional high
hits came from finding more of the reader's later choices. The trial
cannot tell us how a reader would rate the other 44 books.

## Why the rule extends through 24 ratings

Two checks were required in each catalog in both phases. Independent
14–24 samples gained both high hits and high hits above peers. The test
included 660 Books readers and 1,764 Kindle readers. We have less
certainty about avoiding low ratings in that range. Avoid-low AUC fell
by 0.0070 in Books [−0.0223, +0.0098] and 0.0063 in Kindle
[−0.0182, +0.0044]. Both intervals include zero.

The table below shows the second check, which reused
[earlier candidate pools](sparse-catalog-results.md). The lower bound for
high hits was positive in each 14–24 subset. The amount of additional
evidence tapers after 15 ratings and drops to zero at 25.

| Phase and sample, 14–24 ratings | Readers | High [95% interval] | Unfamiliar high | Low | High AUC | Avoid-low AUC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Validation · Books | 1,492 | +0.0845 [+0.0621, +0.1078] | +0.0228 | +0.0074 | +0.00116 | +0.00344 |
| Validation · Kindle | 1,469 | +0.1804 [+0.1475, +0.2173] | +0.0034 | −0.0034 | +0.00279 | +0.00171 |
| Test · Books | 1,543 | +0.0817 [+0.0558, +0.1075] | +0.0227 | +0.0006 | +0.00235 | +0.00271 |
| Test · Kindle | 1,437 | +0.1830 [+0.1519, +0.2158] | +0.0146 | +0.0021 | +0.00149 | −0.00168 |

## Other conditions and validation

Changes below compare v9 to v8 within each condition. Only the high
column includes intervals. Sparse records have hidden history subjects
and lower identity confidence. The no-reference check turns off all
public references. Shuffling history stars leaves much of the recovery
gain intact. That diagnostic suggests that familiarity matters even
when the stars attached to individual books are unreliable. It cannot
establish that the rule learns a reader's star scale.

| Test comparison | Readers | High [95% interval] | Low | Unfamiliar high | High AUC | Avoid-low AUC | Decision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary · Books | 20,760 | +0.0485 [+0.0440, +0.0528] | +0.0014 | +0.0213 | −0.00022 | −0.00068 | pass |
| Primary · Kindle | 44,784 | +0.0853 [+0.0813, +0.0889] | +0.0016 | +0.0152 | +0.00311 | +0.00290 | pass |
| Sparse · Books | 3,072 | +0.0234 [+0.0137, +0.0332] | +0.0013 | +0.0023 | −0.00132 | −0.00081 | pass |
| Sparse · Kindle | 3,072 | +0.0537 [+0.0423, +0.0664] | +0.0026 | +0.0039 | −0.00151 | +0.00433 | pass |
| No reference · Books | 3,072 | +0.0495 [+0.0384, +0.0605] | +0.0036 | +0.0228 | −0.00335 | −0.00129 | pass |
| No reference · Kindle | 3,072 | +0.0957 [+0.0798, +0.1120] | +0.0026 | +0.0176 | −0.00313 | +0.00122 | pass |
| Shuffled stars · Books | 3,072 | +0.0387 [+0.0280, +0.0505] | +0.0039 | +0.0153 | −0.00103 | +0.00086 | diagnostic |
| Shuffled stars · Kindle | 3,072 | +0.0889 [+0.0745, +0.1042] | +0.0036 | +0.0173 | −0.00057 | +0.00167 | diagnostic |
| Previously evaluated pools · Books | 4,096 | +0.0867 [+0.0706, +0.1025] | −0.0010 | +0.0320 | +0.00300 | +0.00205 | pass |
| Previously evaluated pools · Kindle | 4,096 | +0.1780 [+0.1577, +0.2004] | +0.0051 | +0.0239 | +0.00323 | −0.00080 | pass |
| Independent 14–24 · Books | 660 | +0.0682 [+0.0424, +0.0970] | +0.0076 | +0.0288 | −0.00098 | −0.00702 | pass |
| Independent 14–24 · Kindle | 1,764 | +0.1491 [+0.1281, +0.1695] | +0.0006 | +0.0374 | +0.00104 | −0.00631 | pass |

| Validation comparison | Readers | High [95% interval] | Low | Unfamiliar high | High AUC | Avoid-low AUC | Decision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary · Books | 6,828 | +0.0504 [+0.0426, +0.0579] | +0.0029 | +0.0259 | +0.00336 | +0.00199 | pass |
| Primary · Kindle | 14,784 | +0.0820 [+0.0754, +0.0881] | +0.0012 | +0.0158 | −0.00106 | −0.00156 | pass |
| Sparse · Books | 3,072 | +0.0189 [+0.0098, +0.0277] | −0.0003 | 0.0000 | +0.00360 | +0.00081 | pass |
| Sparse · Kindle | 3,072 | +0.0381 [+0.0270, +0.0495] | +0.0007 | −0.0016 | +0.00119 | −0.00080 | pass |
| No reference · Books | 3,072 | +0.0550 [+0.0449, +0.0661] | +0.0033 | +0.0332 | +0.00454 | +0.00200 | pass |
| No reference · Kindle | 3,072 | +0.0710 [+0.0589, +0.0833] | +0.0016 | +0.0104 | +0.00259 | −0.00048 | pass |
| Shuffled stars · Books | 3,072 | +0.0469 [+0.0355, +0.0583] | +0.0013 | +0.0231 | −0.00084 | −0.00264 | diagnostic |
| Shuffled stars · Kindle | 3,072 | +0.0732 [+0.0599, +0.0869] | +0.0010 | +0.0192 | +0.00476 | +0.00342 | diagnostic |
| Previously evaluated pools · Books | 4,096 | +0.0901 [+0.0740, +0.1069] | +0.0051 | +0.0334 | +0.00006 | +0.00187 | pass |
| Previously evaluated pools · Kindle | 4,096 | +0.1780 [+0.1592, +0.1982] | +0.0024 | +0.0154 | +0.00194 | +0.00015 | pass |
| Independent 14–24 · Books | 228 | +0.0395 [−0.0132, +0.0877] | 0.0000 | +0.0219 | +0.00493 | +0.02639 | pass |
| Independent 14–24 · Kindle | 588 | +0.1684 [+0.1395, +0.1973] | +0.0017 | +0.0425 | −0.00768 | −0.00602 | pass |

The controls reuse groups. Do not add their counts to the primary
sample. The inventory is retrospective, the samples depend on later
activity, and catalog data can be newer than a review. Intervals omit
multiplicity and reuse of works across groups. These are offline
estimates and do not measure live saves or completion rates.

To reproduce, follow the [locked procedure](semantic-transfer.md#reproduction)
at [bdf85a0d](https://github.com/sgerner/bookward/tree/bdf85a0d5452bed3b8fcf767fd35d92205a0c126).
The evaluator checks the source digest, model files and public reference
versions before deciding. Its final bounds were 6 and 24.
