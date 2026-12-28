# More high-rated books, little change in rating accuracy

**Keep v10 for established readers.** Across 1,610 readers, the
experimental model brought 133 more of their later four- or five-star
books into the first eight with local word matching, and 169 more with
BGE-small. Both models missed the [validation criteria](established-reader-study.md#outcomes-and-decision).
Neither test partition was opened.

The distinction matters when recommending something new. BGE-small
lost 13 highly rated picks by unfamiliar authors on ordinary pages.
Restricting the pool to unfamiliar authors before ranking produced a
gain, but the plan required both counts to hold up. Neither backend
improved its ability to order highly rated books ahead of other books
the same reader rated. Both main AUC changes were small and their
intervals include zero. The predeclared rule required a nonnegative
estimate.

## Earlier reviewers

Each page draws from 120 books. Twelve have a review from the reader.
Other readers' choices remain unjudged. The rows below use the same
161 groups of ten readers on each backend. Changes are paired means
per reader with 95% intervals from 2,000 group bootstrap draws. A
reader contributes to a particular AUC only when they rated books
in both classes.

| Measure | Readers | Local change [95% interval] | BGE-small change [95% interval] |
|---|---:|---:|---:|
| Highs in first eight | 1,610 | +0.08261 [+0.06273, +0.10248] | +0.10497 [+0.07826, +0.13230] |
| Peer-adjusted highs | 1,610 | +0.08827 [+0.06742, +0.10897] | +0.11567 [+0.08619, +0.14555] |
| Highs on products that appear once | 1,610 | +0.07888 [+0.06025, +0.09876] | +0.08634 [+0.06211, +0.11242] |
| Lows in first eight | 1,610 | +0.00124 [−0.00435, +0.00683] | +0.00000 [−0.00621, +0.00683] |
| Unfamiliar-author highs | 1,610 | +0.01925 [+0.00248, +0.03540] | −0.00807 [−0.02795, +0.01118] |
| Highs with unfamiliar-author filter | 1,610 | +0.03975 [+0.02236, +0.05714] | +0.02857 [+0.00745, +0.05031] |
| High vs. other AUC | 1,107 | −0.00096 [−0.00309, +0.00114] | −0.00016 [−0.00275, +0.00236] |
| Five stars vs. other AUC | 1,388 | −0.00112 [−0.00292, +0.00074] | +0.00011 [−0.00174, +0.00198] |
| Avoiding low ratings AUC | 653 | +0.00060 [−0.00260, +0.00349] | +0.00319 [−0.00017, +0.00661] |
| Mean stars of first three judged books | 1,610 | +0.00124 [−0.00600, +0.00911] | +0.00497 [−0.00269, +0.01222] |
| Highs with over 128 prior ratings | 138 | +0.06522 [+0.00602, +0.12416] | +0.15942 [+0.06000, +0.26242] |
| High AUC with over 128 prior ratings | 110 | −0.00414 [−0.01167, +0.00291] | −0.00100 [−0.00885, +0.00729] |

A low is a one- or two-star review. The local model showed two more
lows. BGE-small showed the same number. The first-three comparison
ranks only the reader's own 12 later reviews.

| Backend | Highs per page, v10 → new | High AUC, v10 → new | Low share among judged slots, v10 → new |
|---|---:|---:|---:|
| Local | 2.9652 → 3.0478 | 0.58683 → 0.58587 | 4.36% → 4.29% |
| BGE-small | 2.7472 → 2.8522 | 0.58495 → 0.58478 | 4.38% → 4.22% |

## What the ratings added

Shuffling the stars within each reader's history **only in the
additional model** retained most of the gain in high-rated choices.
The table compares the model with correct ratings to the average of
eight shuffles. The book selections alone appear informative. These
differences give limited evidence that the extra model learned which
books each reader would prefer.

| Backend | Highs per page vs. shuffled | High AUC vs. shuffled |
|---|---:|---:|
| Local | +0.01514 [+0.00272, +0.02702] | +0.00020 [−0.00162, +0.00203] |
| BGE-small | +0.02228 [+0.00745, +0.03735] | +0.00084 [−0.00119, +0.00281] |

## Coverage checks

The first two conditions reuse the earlier reviewers. Masking
removes genre labels and about half the descriptions. The third
condition uses a separate group of 220 reviewers with incomplete
catalog coverage. Totals count changes in the first eight.

| Backend and condition | Highs | Lows | Unfamiliar-author highs | High AUC change [95% interval] |
|---|---:|---:|---:|---:|
| Local, masked | +152 | −1 | +89 | −0.00205 [−0.00474, +0.00046] |
| Local, without references | +91 | −1 | −10 | +0.00051 [−0.00192, +0.00299] |
| Local, incomplete | +25 | 0 | +10 | −0.00329 [−0.01062, +0.00404] |
| BGE-small, masked | +148 | +6 | +7 | +0.00275 [+0.00040, +0.00514] |
| BGE-small, without references | +206 | −1 | +19 | −0.00009 [−0.00270, +0.00255] |
| BGE-small, incomplete | +30 | −1 | +10 | +0.00366 [−0.00523, +0.01192] |

Two local safety checks also failed. With masked listings the
five-star AUC change was −0.00218 [−0.00427, −0.00015].
On the incomplete panel the change in mean stars for the first
three judged books was −0.00909 [−0.01667, −0.00152].
The corresponding intervals were entirely below zero. BGE-small
passed these additional coverage checks.

The [study plan](established-reader-study.md) describes the
retrospective Amazon pools and the meaning of each guard. Earlier
reviewers are selected for low activity since 2018. The results
cannot establish live save rates or transfer to other embedding
providers. There was no tuning on a personal library.

## Reproduce the stopped validation

The [frozen implementation and tests](https://github.com/sgerner/bookward/tree/71084a0bb15cf2fdefde853ee6febb6b17c1b4bc/engine)
remain in commit `71084a0bb15cf2fdefde853ee6febb6b17c1b4bc`. Use
that commit's plan and lockfile for both validation commands. A
nonzero status after writing each report is the expected outcome.
The experimental profile and scoring path were removed from the
shipping engine.

Both reports used source fingerprint
`cfe5ca9b9b13f7fd0d6d6252da08e1b09a6c0453dee49ac5182dd53da3056e37`
and protocol SHA-256
`baec3733213a65ad99595e5ea2c2a62bcc8cf9cd1b378634d96a3a4587c54e28`.
