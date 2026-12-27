# V8 results for books with little catalog text

**On two held-out samples, keeping more of the reader's preferences for
well-identified books helped recover books they chose and rated highly.**
Among the books they actually rated, v7 and v8 were about equally good
at distinguishing favorites from the rest.

The [comparison and decision rules](sparse-catalog-study.md) were fixed
before validation. All required validation and test comparisons passed.
As [specified before test](sparse-catalog-study.md#validation-and-proposed-rollout),
v8 applies the change only to the local exact-word scorer with **ten or
more distinct usable ratings** left after candidate exclusions. Earlier
scores are recomputed on upgrade. The change uses existing evidence,
including when the public reference is off. It requires no new model,
provider request or catalog lookup.

## First eight results on the primary samples

Each reader had at least ten prior ratings and later reviewed at least
eight of the books in their pool. We count a four- or five-star review
as high and one or two stars as low. We do not know how readers would
have rated the alternatives. Both policies use the same catalog and
variety pass.

| Catalog | Readers | Additional high | Additional low | Additional high by unfamiliar authors |
| --- | ---: | ---: | ---: | ---: |
| Books | 20,368 | 1,469 | 115 | 992 |
| Kindle | 52,160 | 7,226 | 224 | 2,045 |
| Total | 72,528 | 8,695 | 339 | 3,037 |

The rule put **more books without a synopsis** on the first page. Some
replaced other highly rated titles. Both samples gained high ratings
by unfamiliar authors, even though slightly fewer of the eight positions
went to unfamiliar authors. A separate page restricted to unfamiliar
authors also gained high ratings.

Counts are means per reader. Fractions divide by all judged positions.
AUC measures how often the reader's higher class scores above the lower
class among observed reviews. Ties receive half credit. The first-three
measures rank only the books the reader reviewed. Intervals use 2,000
paired draws of whole groups. They are individual intervals with no
adjustment for multiple comparisons.

| Measure | Books, v7 → v8 | Change [95% interval] | Kindle, v7 → v8 | Change [95% interval] |
| --- | ---: | ---: | ---: | ---: |
| High | 3.6829 → 3.7550 | +0.0721 [+0.0668, +0.0776] | 3.8629 → 4.0015 | +0.1385 [+0.1337, +0.1435] |
| Low | 0.2640 → 0.2696 | +0.0056 [+0.0039, +0.0075] | 0.1645 → 0.1688 | +0.0043 [+0.0032, +0.0053] |
| High less low | 3.4189 → 3.4854 | +0.0665 [+0.0609, +0.0725] | 3.6984 → 3.8326 | +0.1342 [+0.1289, +0.1394] |
| High by unfamiliar authors | 2.8515 → 2.9002 | +0.0487 [+0.0438, +0.0538] | 2.3244 → 2.3636 | +0.0392 [+0.0353, +0.0431] |
| High on unfamiliar-author page | 3.1168 → 3.1811 | +0.0644 [+0.0594, +0.0697] | 2.7465 → 2.8414 | +0.0948 [+0.0907, +0.0989] |
| Judged positions | 4.2799 → 4.3649 | +0.0851 [+0.0795, +0.0907] | 4.2915 → 4.4416 | +0.1501 [+0.1453, +0.1553] |
| High AUC | 0.56363 → 0.56349 | −0.00014 [−0.00078, +0.00052] | 0.57559 → 0.57539 | −0.00020 [−0.00077, +0.00039] |
| Avoid-low AUC | 0.57003 → 0.57028 | +0.00026 [−0.00059, +0.00117] | 0.57937 → 0.57891 | −0.00046 [−0.00128, +0.00039] |
| High fraction | 0.86052 → 0.86027 | −0.00025 [−0.00083, +0.00030] | 0.90013 → 0.90091 | +0.00078 [+0.00040, +0.00115] |
| Low fraction | 0.06168 → 0.06177 | +0.00009 [−0.00030, +0.00049] | 0.03834 → 0.03801 | −0.00033 [−0.00058, −0.00008] |
| High among first three rated books | 2.5437 → 2.5431 | −0.0006 [−0.0026, +0.0013] | 2.6695 → 2.6703 | +0.0008 [−0.0004, +0.0020] |
| Low among first three rated books | 0.2142 → 0.2143 | +0.0001 [−0.0013, +0.0016] | 0.1334 → 0.1335 | +0.0001 [−0.0008, +0.0009] |
| Mean stars among first three rated books | 4.4195 → 4.4198 | +0.0003 [−0.0015, +0.0021] | 4.5277 → 4.5283 | +0.0006 [−0.0005, +0.0018] |
| No description | 0.3208 → 0.4918 | +0.1710 [+0.1647, +0.1776] | 0.7259 → 1.0832 | +0.3573 [+0.3503, +0.3641] |
| High without a description | 0.2320 → 0.3367 | +0.1047 [+0.0996, +0.1095] | 0.5552 → 0.7822 | +0.2269 [+0.2218, +0.2320] |
| Low without a description | 0.0141 → 0.0219 | +0.0078 [+0.0066, +0.0091] | 0.0201 → 0.0290 | +0.0089 [+0.0080, +0.0097] |
| Five stars | 2.9306 → 2.9922 | +0.0616 [+0.0562, +0.0668] | 3.0550 → 3.1720 | +0.1170 [+0.1125, +0.1214] |
| Books by unfamiliar authors | 7.0518 → 7.0260 | −0.0258 [−0.0288, −0.0228] | 6.3262 → 6.2228 | −0.1034 [−0.1069, −0.0997] |
| First high, reciprocal rank | 0.7561 → 0.7616 | +0.0055 [+0.0045, +0.0065] | 0.8002 → 0.8115 | +0.0113 [+0.0105, +0.0122] |

## Other histories and missing information

The following changes are relative to v7. The masked, sparse and
reference-off rows use the same 256 groups per catalog. With half the
descriptions hidden the gain was larger, along with an increase in low
hits. Hiding earlier subjects and lowering identity confidence weakened
the gain. The long Kindle sample gained 823 high hits overall but lost
33 high hits by unfamiliar authors. Book-Crossing gained 86 high and
four low hits. It has no dates.

All six samples together include 115,172 test histories. The one- and
three-rating rows measure an experimental extension that **stays off**
in v8. The benefit there was small and earlier validation had found a
loss in the ability to distinguish favorites on Books.

| Sample | Condition | Readers | Δ high | Δ low | Δ high by unfamiliar authors | Δ high AUC | Δ avoid-low AUC |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Kindle | Half the descriptions hidden | 4,096 | +0.21948 | +0.00684 | +0.08740 | +0.00035 | −0.00066 |
| Books | Half the descriptions hidden | 4,096 | +0.17627 | +0.01172 | +0.14209 | +0.00074 | +0.00081 |
| Kindle | Sparse history, identity 0.85 | 4,096 | +0.08667 | +0.00317 | +0.01660 | −0.00044 | −0.00187 |
| Books | Sparse history, identity 0.85 | 4,096 | +0.03711 | +0.00171 | +0.01782 | −0.00043 | −0.00105 |
| Kindle | Reference off | 4,096 | +0.14526 | +0.00415 | +0.03125 | −0.00186 | −0.00275 |
| Books | Reference off | 4,096 | +0.06641 | +0.00854 | +0.04175 | +0.00019 | −0.00065 |
| Books, three prior | As supplied | 12,640 | +0.00364 | +0.00032 | +0.00316 | +0.00215 | +0.00159 |
| Kindle, three prior | As supplied | 21,140 | +0.00634 | −0.00005 | +0.00416 | −0.00053 | −0.00024 |
| Long Kindle | As supplied | 6,528 | +0.12607 | +0.00123 | −0.00506 | −0.00068 | +0.00003 |
| Book-Crossing | As supplied | 2,336 | +0.03682 | +0.00171 | +0.00985 | +0.00010 | +0.00044 |
| Kindle | Stars shuffled | 4,096 | +0.14429 | +0.00659 | +0.04370 | −0.00203 | −0.00244 |
| Books | Stars shuffled | 4,096 | +0.08154 | +0.00903 | +0.06055 | +0.00006 | +0.00083 |
| Books | One prior rating | 12,640 | +0.00055 | +0.00000 | +0.00047 | −0.00036 | −0.00027 |
| Kindle | One prior rating | 21,140 | +0.00114 | +0.00005 | +0.00057 | +0.00040 | +0.00120 |

## What does the reader's history contribute?

In the [history rotation check](sparse-catalog-study.md#does-the-change-depend-on-who-is-reading),
using each reader's own history instead of a peer's helped more with
the new rule. The high-hit advantage grew by 0.084 per page on Books
and 0.163 on Kindle. A history of books someone chose clearly helped.
The evidence that v8 makes better use of *which* books the reader
liked is much weaker.

The gap is each measure with the correct history minus the measure
with a peer's history or with the same books and shuffled stars.
This diagnostic retained 229 of 256 Books groups and 249 of 256 Kindle
groups after removing groups without a compatible rotation. Each
AUC comparison includes only readers with both classes.

| Catalog | Contrast | Readers | Measure | Gap, v7 → v8 | Change in gap [95% interval] |
| --- | --- | ---: | --- | ---: | ---: |
| Books | Other reader | 3,664 | High | 2.14738 → 2.23090 | +0.08352 [+0.06741, +0.09936] |
| Books | Other reader | 3,664 | Low | 0.09962 → 0.10972 | +0.01010 [+0.00546, +0.01474] |
| Books | Other reader | 2,324 | High AUC | 0.02697 → 0.02533 | −0.00164 [−0.00343, +0.00014] |
| Books | Other reader | 1,525 | Avoid-low AUC | 0.02750 → 0.02552 | −0.00199 [−0.00473, +0.00075] |
| Books | Shuffled stars | 3,664 | High | 0.09007 → 0.08788 | −0.00218 [−0.01583, +0.01174] |
| Books | Shuffled stars | 3,664 | Low | −0.02183 → −0.01747 | +0.00437 [−0.00055, +0.00928] |
| Books | Shuffled stars | 2,324 | High AUC | 0.02365 → 0.02365 | +0.00001 [−0.00173, +0.00176] |
| Books | Shuffled stars | 1,525 | Avoid-low AUC | 0.02037 → 0.02094 | +0.00057 [−0.00184, +0.00305] |
| Kindle | Other reader | 3,984 | High | 2.21059 → 2.37324 | +0.16265 [+0.14231, +0.18474] |
| Kindle | Other reader | 3,984 | Low | 0.06275 → 0.06652 | +0.00377 [−0.00050, +0.00853] |
| Kindle | Other reader | 2,219 | High AUC | 0.04638 → 0.04696 | +0.00058 [−0.00213, +0.00325] |
| Kindle | Other reader | 1,307 | Avoid-low AUC | 0.04594 → 0.04638 | +0.00043 [−0.00346, +0.00417] |
| Kindle | Shuffled stars | 3,984 | High | 0.15813 → 0.17671 | +0.01857 [+0.00050, +0.03640] |
| Kindle | Shuffled stars | 3,984 | Low | −0.00477 → −0.01155 | −0.00678 [−0.01205, −0.00176] |
| Kindle | Shuffled stars | 2,219 | High AUC | 0.02260 → 0.02399 | +0.00138 [−0.00078, +0.00355] |
| Kindle | Shuffled stars | 1,307 | Avoid-low AUC | 0.02441 → 0.02551 | +0.00110 [−0.00236, +0.00450] |

The shuffled-star result on Kindle was sensitive to the subset. On
all 256 groups per sample, the change in the high-hit advantage of
real over shuffled stars was −0.00488 [−0.01978, +0.00880] for Books
and +0.00024 [−0.01904, +0.01855] for Kindle. This additional check
pairs the ordinary and shuffled runs on the same groups.

## Interpretation and reproduction

These are retrospective inventories of active reviewers. Alternatives
can include unreviewed favorites. Reviews can postdate reading and
catalog metadata can postdate both. The results establish neither an
increase in live saves nor improvement on a semantic embedding model.
No personal production data entered the study.

Use the [study commands](sparse-catalog-study.md#reproduction-and-limitations)
for the locked comparisons and revision `dd38e715` for history rotation.
The study script keeps the original short-history experiment intact.
For a regression check with the shipped ten-rating minimum, add
`--compare-v8` to [the reader model evaluator](../engine/scripts/evaluate_reader_model.py).
That option also includes v5, v6 and v7 in the paired comparison.
