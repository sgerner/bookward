# Ordering books readers chose

This follow-up separates two effects in the [main comparison](reader-model-results.md).
A model can find more later reviews in a mixed pool without distinguishing
books the reader enjoyed from books they rated poorly. Here **every candidate
has a later rating from that reader**. The engine sees neither the rating nor
the target order.

## Protocol fixed before testing

Use the pinned [Amazon Reviews 2023 files](reader-ranking.md#reproduction),
the existing hash split and the [v6 policy and v5 comparator](reader-model-study.md#locked-confirmation-plan).
Use the default local text matcher and no LLMs, live lookups, private data,
shelf state or year adjustments. No parameter fitting uses these readers.

* Exclude accounts with 49 or more reviews in either release of Books. Use
  accounts with at least 49 raw Kindle events, 25–99 before 2020, at least
  eight from 2020 on and fewer than 24 from 2022 on. These conditions
  exclude participants in earlier short, long, recent and fixed-inventory
  evaluations. The count restrictions condition on later activity.
* Sort reviews by time, breaking ties by a hash of the work key. Resolve
  duplicate works before splitting, keeping the earliest occurrence.
  Require at least 25 identifiable prior works and eight later ones. Use
  all identifiable pre-2020 history. Take the first 24 distinct later
  choices, or all if fewer, and order the pool by key hash. No rating
  determines eligibility.
* Use one paired observation per reader and 2,000 paired bootstrap samples
  with seed 2612. Evaluate development and validation to check the code and
  coverage. Use all **7,327** remaining test histories once. Do not choose
  a new policy from these results. The estimates condition on the reader's
  eventual choices, still available metadata and a retrospective catalog.

The primary diagnostic is **high AUC**, the chance that the scorer puts a
four- or five-star book ahead of a lower-rated book from the same reader.
Average within reader first, counting ties as half a win. Exclude readers
without both classes from that statistic. Require a positive lower bound
on the 95% interval for v6 minus v5 with native subjects to claim improved
discrimination in this group. Separately flag an upper bound below −0.005
or an increase of more than 0.01 low hits in the first three with a positive
lower bound for review. A small or uncertain change is inconclusive.

Also report discrimination for avoiding one- and two-star ratings, for
five-star ratings, for familiar and unfamiliar authors separately, and
within pairs by the same primary author. For the latter, average the
comparisons across all qualifying pairs for each reader. Use raw scores
for discrimination and the first three after diversification for mean
stars and high and low counts. Intervals are individual diagnostics.

Repeat with prior subjects hidden, then compare v6 to controls that
shuffle each reader's history ratings or set them all to four. In both
metadata conditions also compare v6 and v5 with the same simulated catalog
signal. Only Kindle reviewers with fewer than 49 records can supply that
average. Keep their latest pre-2020 vote for each exact item key. Ties
retain the first record. Require five distinct accounts and omit direct
Goodbooks work matches. Apply the existing 4.4-centered adjustment as
in the earlier simulator. The evidence here comes from prior Amazon
reviews. The size of an effect for a live catalog provider remains unknown.

## Results

**The change in discovery quality did not translate into better ordering
among books people chose.** On the untouched test group, v6 had a small
disadvantage with history subjects present. Its probability of ranking a
four- or five-star choice above a lower-rated choice fell by 0.41 percentage
points. The interval excludes zero, though the loss did not cross the
predeclared review threshold. Removing history subjects left little
detectable difference. This is a separate diagnostic from recovering
later reviews among other unjudged books.

The test included 7,327 readers with 366,711 earlier ratings and 137,643
later choices. Of these choices, 121,386 received four or five stars and
7,194 received one or two. There were 96,278 by authors absent from the
reader's history. Half of the readers (3,675) had no earlier low rating.
Only 3,696 readers rated both a high and a lower choice in the test window.
The first-three statistics include all readers.

### Native subjects on earlier books

Each change is v6 minus v5 with a paired 95% interval.

| Measure | Readers | v5 | v6 | Change |
| --- | --- | --- | --- | --- |
| Four or more, AUC | 3,696 | 0.5820 | 0.5779 | −0.0041 [−0.0077, −0.0006] |
| Avoiding low, AUC | 2,262 | 0.5845 | 0.5806 | −0.0039 [−0.0086, +0.0008] |
| Five stars, AUC | 5,500 | 0.5732 | 0.5696 | −0.0035 [−0.0058, −0.0011] |
| New authors, high AUC | 3,452 | 0.5274 | 0.5247 | −0.0027 [−0.0072, +0.0019] |
| Familiar authors, high AUC | 1,100 | 0.6159 | 0.6124 | −0.0035 [−0.0106, +0.0036] |
| Within author, high AUC | 1,309 | 0.5282 | 0.5317 | +0.0035 [−0.0081, +0.0151] |
| Mean stars in first three | 7,327 | 4.6107 | 4.6071 | −0.0035 [−0.0090, +0.0015] |
| High in first three | 7,327 | 2.7240 | 2.7224 | −0.0016 [−0.0079, +0.0050] |
| Low in first three | 7,327 | 0.1194 | 0.1197 | +0.0003 [−0.0041, +0.0044] |

### Robustness and the value of prior votes

With the same books in each history, actual ratings improved high AUC
over shuffled ratings by +0.0413 [+0.0341, +0.0485] and over uniform
four-star ratings by +0.0195 [+0.0134, +0.0255]. Without history subjects
the corresponding changes were +0.0395 [+0.0331, +0.0460] and +0.0205
[+0.0153, +0.0257].

Simulated averages from earlier reviewers covered 38,483 of the 137,643
choices (28.0%). Adding them to v6 increased high AUC from 0.5779 to
0.5973 with subjects, and from 0.5819 to 0.6077 without. The v5 comparison
also benefits from the same information. With subjects, low choices in
the first three fell by 0.0044 [−0.0075, −0.0010] when adding prior votes
to v6. Without subjects the change was −0.0102 [−0.0135, −0.0066].

The table compares high AUC for each phase. **Add votes** compares v6
with simulated votes to v6 without them. **Both with votes** compares
v6 to v5 after giving both the same votes. The controls use the same
readers in each row.

| Phase | Subjects | Eligible / total | v6 minus v5 | Add votes | Both with votes |
| --- | --- | --- | --- | --- | --- |
| Development | Yes | 1,120 / 2,395 | −0.0071 [−0.0133, −0.0011] | +0.0199 [+0.0150, +0.0247] | −0.0101 [−0.0157, −0.0045] |
| Development | No | 1,120 / 2,395 | −0.0004 [−0.0046, +0.0032] | +0.0262 [+0.0198, +0.0323] | −0.0010 [−0.0044, +0.0022] |
| Validation | Yes | 1,195 / 2,426 | +0.0018 [−0.0041, +0.0082] | +0.0178 [+0.0133, +0.0224] | +0.0002 [−0.0052, +0.0059] |
| Validation | No | 1,195 / 2,426 | +0.0021 [−0.0017, +0.0058] | +0.0223 [+0.0170, +0.0280] | +0.0033 [+0.0001, +0.0066] |
| Test | Yes | 3,696 / 7,327 | −0.0041 [−0.0077, −0.0006] | +0.0194 [+0.0166, +0.0222] | −0.0080 [−0.0113, −0.0045] |
| Test | No | 3,696 / 7,327 | −0.0001 [−0.0023, +0.0019] | +0.0259 [+0.0224, +0.0293] | −0.0007 [−0.0027, +0.0013] |

These votes come from people using the same review service as the test
readers. The result provides a reason to preserve high-confidence ratings
available during catalog checks. It does not establish the coverage,
calibration or value of any particular external catalog in a live pool.
No Amazon ratings are distributed with Bookward.

## Reproduction

The [evaluation script](../engine/scripts/evaluate_judged_transfer.py)
checks the public file digests, then reports only aggregates. The study
reused the same parsed histories and prior aggregates across arms. Supply
a directory containing the original compressed releases and a separate
output directory.

```bash
for phase in development validation test
do
  for tags in native sparse
  do
    args=()
    if [ "$tags" = sparse ]; then args+=(--no-read-subjects); fi
    uv run --project engine --locked python engine/scripts/evaluate_judged_transfer.py \
      "$AMAZON" --phase "$phase" "${args[@]}" > "$OUT/ratings-$phase-$tags.json"
  done
done
```
