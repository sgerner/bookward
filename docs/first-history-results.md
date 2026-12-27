# When one to three ratings are available

Bookward keeps v10. In the [preregistered comparison](first-history-study.md),
the proposed ranking found **1,955 more highly rated books** in the first
eight picks across 73,960 readers. It also found **112 more low-rated
books**. It did not improve the ordering of high versus lower ratings,
and it lost favorites when a three-rating history had sparse metadata.
We stopped after validation and left the test and Book-Crossing transfer
checks unopened.

The proposal reduced the weight of weak word matches, restored some
author and topic evidence for short listings and increased the influence
of community estimates. The results do not support adopting that
combination. None of the individual controls was eligible to replace it.

## What readers saw in the simulation

Each row compares v10 with the proposal. Readers reviewed the books
later. We know two or three ratings per reader in a pool of 40 or 60
books. An unreviewed book is an unknown outcome. High means four or five
stars, low means one or two, and a new author is absent from the history.

| Catalog | Prior ratings | Readers | High hits | Low hits | High hits by new authors |
| --- | ---: | ---: | ---: | ---: | ---: |
| Books | 1 | 18,480 | 11,071 → 11,361 | 811 → 850 | 9,036 → 9,328 |
| Books | 2 | 14,120 | 10,209 → 10,490 | 758 → 768 | 8,171 → 8,446 |
| Books | 3 | 3,100 | 2,978 → 3,031 | 212 → 238 | 2,286 → 2,330 |
| Kindle | 1 | 20,640 | 13,720 → 14,277 | 555 → 562 | 9,475 → 10,006 |
| Kindle | 2 | 14,140 | 11,460 → 12,028 | 445 → 469 | 7,580 → 8,077 |
| Kindle | 3 | 3,480 | 3,718 → 3,924 | 132 → 138 | 2,216 → 2,354 |

The separate safety panels use three prior ratings and two reviews on
the same later day. For 1,420 Books readers, high hits rose from 1,106 to
1,187 and low hits from 51 to 55. For 340 Kindle readers they rose from
286 to 309 and from 10 to 12 respectively.

## Why the rule failed

Each of the six primary panels receives equal weight in the decision.
This differs from totaling the raw counts above. Paired 95% intervals
use 2,000 bootstrap samples of complete 20-reader groups. High AUC
measures how often a highly rated choice outranks another reviewed choice
below four stars. Avoid-low AUC measures how often a choice rated over
two stars beats one rated two or lower. Ties count half.

| Change against v10 | Equal-panel mean | 95% interval |
| --- | ---: | ---: |
| High hits per page | +0.02984 | +0.02618 to +0.03335 |
| Low hits per page | +0.00249 | +0.00145 to +0.00361 |
| High minus low hits | +0.02735 | +0.02347 to +0.03105 |
| High hits after subtracting peer exposure | +0.03087 | +0.02709 to +0.03473 |
| High hits by new authors | +0.02500 | +0.02138 to +0.02844 |
| High hits with familiar authors filtered out | +0.02549 | +0.02173 to +0.02896 |
| High AUC, 13,881 readers | −0.00223 | −0.00587 to +0.00145 |
| Avoid-low AUC, 8,487 readers | −0.00248 | −0.00751 to +0.00240 |
| Stars of the top choice among reviewed books | −0.00072 | −0.00411 to +0.00277 |

- High AUC missed the required +0.002 gain and positive lower bound.
  Avoid-low AUC and first-pick stars both missed the minimum of zero.
  The lower bound on avoid-low AUC also fell below −0.006.
- The Books panel with three earlier ratings added 0.00839 low hits per
  page, above the limit of 0.008.
- For 2,400 Books readers with three ratings, hiding the earlier subject
  tags and lowering identity confidence to 0.85 lost 0.02625 high hits
  per page (interval −0.04083 to −0.01125). Peer-adjusted high hits
  fell by 0.02651. High hits by unfamiliar authors fell by 0.03125
  before and after filtering (both intervals −0.04542 to −0.01667).
  Avoid-low AUC also crossed its veto threshold, with an upper bound
  of −0.00206.
- Increasing the influence of community evidence over the personal
  control lost 0.00992 high hits per page. It also lost 0.00059 high
  AUC and 0.00049 avoid-low AUC. The study required an advantage in
  distinguishing high ratings without losing avoid-low AUC.

## Sensitivity to available evidence

Each check reuses the same sampled groups from the six panels, totaling
14,400 readers. Entries are equal-panel mean changes versus v10 under
the same conditions.

| Check | High hits | Low hits | High hits by new authors | High AUC | Avoid-low AUC |
| --- | ---: | ---: | ---: | ---: | ---: |
| Community reference off | +0.04479 | +0.00326 | +0.04007 | +0.00048 | +0.00018 |
| Half the descriptions masked by hash | +0.06639 | +0.00299 | +0.06097 | +0.00426 | +0.00398 |
| Sparse metadata | +0.00549 | +0.00125 | +0.00111 | −0.00187 | −0.00180 |
| Stars from another reader | +0.02868 | +0.00243 | +0.02403 | +0.00062 | +0.00099 |

High-hit gains persisted when the stars came from another reader.
The proposal may help identify books people choose to review without
improving predictions of their individual ratings. The panels select
light reviewers by their eventual activity. Peer inventories and metadata
are retrospective. The intervals omit uncertainty from model selection
and books recurring across groups.

For reproduction, use revision `2232122db7b280f7e6de0ca752f57789beb455b6`
and the [validation commands](first-history-study.md#reproduction).
The code digest is
`57f9c3d405644f8c2f7b317a7473cce138311e9adaa0a2c08bb323377a04b570`.
The decision command exits with status one.
