# Local ranking with four to six ratings

**With four to six distinct rated books, the local scorer found 2,741
more four- or five-star books in the first eight** across 75,920 held-out
Amazon readers. That is 3.1% above v8's 87,402. It also retrieved 74 more
one- or two-star books. Agreement with high versus other ratings among
the books a reader chose was essentially unchanged.

The [locked comparison](short-history-study.md) passed for four to six
ratings, including the external Book-Crossing check. It failed for seven
to nine on validation. **We kept the seven-to-nine test closed.** Local
ranking stays unchanged in that range. Readers with ten or more ratings
keep the [previous rule for sparse listings](sparse-catalog-results.md).

The new adjustment requires the exact-word matcher, the community book
reference and reader model, and both local catalogs. It skips direct
community work matches. Missing any of the four files or opting out of
community ratings leaves the previous local scoring behavior in place.
The [semantic rule](semantic-transfer-results.md) applies separately
and retains its own history limits.

## Which books moved up

Sixteen readers faced the same 48 books. Each subsequently reviewed
three of them. Only those three can contribute a known high or low.
Another reader's choice is unjudged for this reader. The separate
unfamiliar-author list uses the same inventory after removing familiar
authors, so its gains should be read independently.

| Catalog | Readers | Extra high | Extra low | Extra high by unfamiliar authors | Extra high on unfamiliar-only page |
| --- | ---: | ---: | ---: | ---: | ---: |
| Books | 27,728 | 526 | 22 | 356 | 360 |
| Kindle | 48,192 | 2,215 | 52 | 952 | 983 |
| Total | 75,920 | 2,741 | 74 | 1,308 | 1,343 |

Listings without descriptions accounted for 2,616 of the 2,741 extra
high hits and 88 extra low hits. The fraction of low ratings among all
judged results stayed close to its previous level. The “high above peers”
measure subtracts how often the reader's high targets appeared on the
other fifteen lists in the group. A single identical list for everyone
would score zero.

AUC measures whether a reader's high books outrank their other ratings,
or whether books above two stars outrank their low ratings. Ties earn
half credit. The respective samples with both classes included 8,820
and 5,549 readers in Books, and 12,428 and 6,617 in Kindle. For the
first judged choice, the scorer had to pick from the three reviewed
books alone. Intervals use 2,000 paired resamples of whole groups.

| Mean per reader or fraction | Books, v8 → v10 | Change [95% interval] | Kindle, v8 → v10 | Change [95% interval] |
| --- | ---: | ---: | ---: | ---: |
| High | 1.1010 → 1.1200 | +0.0190 [+0.0166, +0.0214] | 1.1802 → 1.2261 | +0.0460 [+0.0432, +0.0486] |
| Low | 0.0791 → 0.0799 | +0.0008 [0.0000, +0.0016] | 0.0489 → 0.0500 | +0.0011 [+0.0006, +0.0016] |
| High minus low | 1.0219 → 1.0400 | +0.0182 [+0.0157, +0.0208] | 1.1312 → 1.1761 | +0.0449 [+0.0421, +0.0477] |
| High above peers | 0.7255 → 0.7455 | +0.0200 [+0.0174, +0.0226] | 0.7877 → 0.8366 | +0.0489 [+0.0462, +0.0517] |
| High by unfamiliar authors | 0.8527 → 0.8655 | +0.0128 [+0.0107, +0.0151] | 0.7406 → 0.7604 | +0.0198 [+0.0176, +0.0218] |
| High on unfamiliar-only page | 0.8618 → 0.8748 | +0.0130 [+0.0108, +0.0151] | 0.7556 → 0.7760 | +0.0204 [+0.0182, +0.0226] |
| Judged positions | 1.2600 → 1.2808 | +0.0208 [+0.0181, +0.0235] | 1.2962 → 1.3451 | +0.0489 [+0.0462, +0.0517] |
| High fraction among judged | 0.87380 → 0.87444 | +0.00064 [−0.00009, +0.00143] | 0.91048 → 0.91156 | +0.00108 [+0.00051, +0.00167] |
| Low fraction among judged | 0.06280 → 0.06240 | −0.00040 [−0.00101, +0.00018] | 0.03775 → 0.03718 | −0.00057 [−0.00098, −0.00020] |
| High AUC | 0.55337 → 0.55292 | −0.00045 [−0.00223, +0.00135] | 0.56910 → 0.56892 | −0.00018 [−0.00189, +0.00148] |
| Avoid-low AUC | 0.56542 → 0.56425 | −0.00117 [−0.00345, +0.00121] | 0.57201 → 0.57099 | −0.00102 [−0.00338, +0.00144] |
| Rating of first judged choice | 4.4248 → 4.4235 | −0.0013 [−0.0037, +0.0010] | 4.5209 → 4.5205 | −0.0004 [−0.0023, +0.0013] |

## Does the direction of a rating help?

The support-only arm lets a reliable identity preserve some direct
personal evidence even without a synopsis. Confirmation adds a bounded
vote from similar books and the author's earlier ratings. The last
column isolates that addition on the same candidates.

| Catalog and measure | v8 | Support only | Confirmation | Support minus v8 [95% interval] | Confirmation minus support [95% interval] |
| --- | ---: | ---: | ---: | ---: | ---: |
| Books · high | 1.1010 | 1.1141 | 1.1200 | +0.0131 [+0.0113, +0.0148] | +0.0059 [+0.0039, +0.0079] |
| Books · low | 0.0791 | 0.0797 | 0.0799 | +0.0005 [0.0000, +0.0011] | +0.0003 [−0.0004, +0.0009] |
| Books · unfamiliar high | 0.8527 | 0.8634 | 0.8655 | +0.0107 [+0.0091, +0.0124] | +0.0021 [+0.0004, +0.0038] |
| Books · high AUC | 0.55337 | 0.55283 | 0.55292 | −0.00054 [−0.00193, +0.00072] | +0.00009 [−0.00125, +0.00152] |
| Books · avoid-low AUC | 0.56542 | 0.56470 | 0.56425 | −0.00072 [−0.00234, +0.00098] | −0.00045 [−0.00219, +0.00121] |
| Books · first judged choice | 4.4248 | 4.4241 | 4.4235 | −0.0007 [−0.0024, +0.0008] | −0.0006 [−0.0025, +0.0013] |
| Kindle · high | 1.1802 | 1.2033 | 1.2261 | +0.0232 [+0.0213, +0.0250] | +0.0228 [+0.0208, +0.0250] |
| Kindle · low | 0.0489 | 0.0497 | 0.0500 | +0.0008 [+0.0004, +0.0012] | +0.0003 [−0.0002, +0.0007] |
| Kindle · unfamiliar high | 0.7406 | 0.7545 | 0.7604 | +0.0138 [+0.0122, +0.0154] | +0.0059 [+0.0040, +0.0077] |
| Kindle · high AUC | 0.56910 | 0.56866 | 0.56892 | −0.00044 [−0.00155, +0.00074] | +0.00026 [−0.00121, +0.00177] |
| Kindle · avoid-low AUC | 0.57201 | 0.57114 | 0.57099 | −0.00087 [−0.00259, +0.00094] | −0.00015 [−0.00224, +0.00193] |
| Kindle · first judged choice | 4.5209 | 4.5220 | 4.5205 | +0.0011 [−0.0001, +0.0022] | −0.0014 [−0.0031, +0.0002] |

The additional recovery over support alone was 163 highs in Books and
1,099 in Kindle. The equally weighted increase per page was +0.01434
[+0.01287, +0.01581]. The Kindle gain exceeded the Books gain by
+0.01693 [+0.01399, +0.01986]. In validation those two contrasts
were +0.01471 [+0.01223, +0.01719] and +0.01524 [+0.01029, +0.02020].
The intervals for those two contrasts use the prespecified normal
approximation for independent catalog groups.

The important limitation is that **shuffling prior stars largely
preserved the additional recovery**. Within the same 3,072 readers
per catalog, the confirmation gain with real ratings minus the gain
with shuffled ratings was −0.00456 [−0.01009, +0.00098] for Books and
−0.00228 [−0.01075, +0.00618] for Kindle. These intervals both include
zero. Familiarity with the reader's previous choices can explain much of
the effect. The study does not establish better understanding of that
reader's rating scale.

## Scope and limitations

The independent Kindle extension's first-choice lower bound was
−0.02564 stars, below the required −0.025. The repeat-reader Kindle
sample's high AUC change was −0.00527, below the −0.005 limit. Those
results capped the rule at six before we looked at the primary test.
The independent Books extension alone could not justify adoption.

Book-Crossing had no dates or descriptions. Its high-hit change of
+0.0040 per page had an interval including zero. This was a check for
material losses on a different catalog. Within Amazon, hiding half the
descriptions in Kindle reduced both AUC point estimates, despite passing
the predefined safety bounds. This limits confidence in gains on feeds
with poor text coverage.

Each change below compares confirmation to v8. Only the high column
shows intervals. The controls reuse groups and cannot be added to the
primary sample. The reference-off condition forces the new adjustment
for diagnosis. Live reference-off scoring does not do this.

| Test comparison | Readers | High [95% interval] | Low | Unfamiliar high | High AUC | Avoid-low AUC | Decision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary · Books | 27,728 | +0.0190 [+0.0166, +0.0214] | +0.0008 | +0.0128 | −0.00045 | −0.00117 | pass |
| Primary · Kindle | 48,192 | +0.0460 [+0.0432, +0.0486] | +0.0011 | +0.0198 | −0.00018 | −0.00102 | pass |
| Sparse · Books | 3,072 | +0.0189 [+0.0114, +0.0267] | −0.0003 | +0.0114 | −0.00054 | −0.00043 | pass |
| Sparse · Kindle | 3,072 | +0.0374 [+0.0280, +0.0472] | +0.0013 | +0.0179 | −0.00249 | −0.00661 | pass |
| Fewer descriptions · Books | 3,072 | +0.0352 [+0.0270, +0.0439] | +0.0023 | +0.0257 | −0.00244 | +0.00043 | pass |
| Fewer descriptions · Kindle | 3,072 | +0.0661 [+0.0547, +0.0778] | +0.0016 | +0.0368 | −0.01060 | −0.01377 | pass |
| Mixed confidence · Books | 3,072 | +0.0101 [+0.0042, +0.0160] | +0.0007 | +0.0085 | +0.00108 | +0.00214 | pass |
| Mixed confidence · Kindle | 3,072 | +0.0270 [+0.0176, +0.0368] | +0.0013 | +0.0137 | −0.00062 | +0.00275 | pass |
| No reference · Books | 3,072 | +0.0202 [+0.0130, +0.0273] | +0.0010 | +0.0130 | +0.00108 | +0.00171 | diagnostic |
| No reference · Kindle | 3,072 | +0.0348 [+0.0247, +0.0446] | 0.0000 | +0.0091 | +0.00249 | +0.00220 | diagnostic |
| Shuffled stars · Books | 3,072 | +0.0208 [+0.0140, +0.0277] | −0.0003 | +0.0156 | +0.00081 | +0.00514 | diagnostic |
| Shuffled stars · Kindle | 3,072 | +0.0534 [+0.0439, +0.0628] | +0.0003 | +0.0205 | −0.00031 | +0.00055 | diagnostic |
| Book-Crossing | 2,240 | +0.0040 [−0.0013, +0.0098] | +0.0009 | +0.0031 | −0.00131 | +0.00083 | pass |

| Validation comparison | Readers | High [95% interval] | Low | Unfamiliar high | High AUC | Avoid-low AUC | Decision |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary · Books | 9,312 | +0.0212 [+0.0173, +0.0253] | +0.0001 | +0.0137 | −0.00034 | +0.00144 | pass |
| Primary · Kindle | 16,032 | +0.0453 [+0.0412, +0.0496] | +0.0011 | +0.0194 | −0.00077 | +0.00011 | pass |
| Sparse · Books | 3,072 | +0.0231 [+0.0150, +0.0309] | −0.0016 | +0.0133 | +0.00104 | +0.00252 | pass |
| Sparse · Kindle | 3,072 | +0.0397 [+0.0303, +0.0495] | 0.0000 | +0.0215 | +0.00481 | +0.01014 | pass |
| Fewer descriptions · Books | 3,072 | +0.0391 [+0.0309, +0.0479] | +0.0036 | +0.0296 | −0.00312 | +0.00294 | pass |
| Fewer descriptions · Kindle | 3,072 | +0.0514 [+0.0407, +0.0625] | +0.0007 | +0.0270 | +0.00781 | −0.00507 | pass |
| Mixed confidence · Books | 3,072 | +0.0101 [+0.0039, +0.0163] | −0.0016 | +0.0072 | −0.00468 | −0.00419 | pass |
| Mixed confidence · Kindle | 3,072 | +0.0251 [+0.0160, +0.0342] | +0.0020 | +0.0078 | −0.00391 | −0.00676 | pass |
| No reference · Books | 3,072 | +0.0137 [+0.0072, +0.0202] | +0.0010 | +0.0078 | +0.00026 | +0.00252 | diagnostic |
| No reference · Kindle | 3,072 | +0.0423 [+0.0316, +0.0531] | +0.0003 | +0.0133 | −0.00601 | −0.00676 | diagnostic |
| Shuffled stars · Books | 3,072 | +0.0173 [+0.0104, +0.0241] | −0.0003 | +0.0101 | +0.00104 | 0.00000 | diagnostic |
| Shuffled stars · Kindle | 3,072 | +0.0465 [+0.0368, +0.0563] | +0.0016 | +0.0186 | −0.00030 | −0.00450 | diagnostic |
| Independent 7–9 · Books | 1,328 | +0.0316 [+0.0203, +0.0437] | +0.0045 | +0.0279 | +0.00509 | +0.00698 | pass |
| Independent 7–9 · Kindle | 624 | +0.0481 [+0.0272, +0.0705] | 0.0000 | +0.0144 | +0.00852 | −0.00291 | hold |
| Reused 7–9 · Books | 3,280 | +0.0329 [+0.0256, +0.0405] | +0.0030 | +0.0244 | +0.00133 | +0.00346 | pass |
| Reused 7–9 · Kindle | 5,904 | +0.0676 [+0.0593, +0.0757] | +0.0015 | +0.0312 | −0.00527 | +0.00509 | hold |

The inventory uses retrospective reviews. The date of a review need
not be when someone read the book. Catalog metadata can be more recent
than the decision. The intervals do not account for repeated works
across groups or multiple comparisons. The results say nothing directly
about live acceptance or ratings for unknown books.

Follow the [reproduction steps](short-history-study.md#reproduce-the-decision)
at [65e832db](https://github.com/sgerner/bookward/tree/65e832dbdd802a69e1d3094f81c656d8647af3b1).
The study checks code, protocol, package and reference versions. Its
validation output allowed test through six. The final output allowed
adoption from four through six.
