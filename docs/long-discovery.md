# Established tastes and unfamiliar authors

Does using more of a long history help people find books they will rate
highly? Does it leave room for new authors? The [reader study](reader-model-study.md)
added this check after an inconclusive [5-core Books pilot](prolific-temporal-transfer.md).
It uses a separate group from the unfiltered Kindle Store release.

## Protocol

1. Verify the pinned Amazon files and split by the same reader hash as
   the other studies. Exclude readers with 49 or more raw events in either
   Books file. Also exclude everyone who could have entered the earlier
   Kindle study, which required 25 reviews before 2022 and 24 from 2022 on.
   Keep readers with at least 100 reviews before 2020 and eight later ones.
   This conditions on later activity and excludes the heaviest recent
   reviewers. The short-history studies exclude these readers.
2. Resolve works and take the first eight distinct identifiable books from
   2020 onward. In each phase, use separate groups for 100–249 and 250+
   distinct earlier works. Score the latest 100 or 250 respectively and
   compare both with v6 using only their most recent 25 prior works.
3. Sort by quarter of the first target, breaking ties by reader hash.
   Keep complete groups of 16 and mix the eight targets with 32 distinct
   alternatives from other readers' choices in that group. Exclude **all**
   earlier works from each pool. The targets can span later quarters.
   The alternatives and current catalog metadata depend on information
   unavailable in 2019. No popularity forecast or retrieval is tested.
4. Use the local text matcher with history subjects, no LLM or year
   adjustment, and the standard variety pass. Score unfamiliarity against
   all earlier identifiable books, including in the recent-25 arm. Also
   run the Discover **New authors** filter before diversification. Report
   4–5 and 1–2 star hits among eight slots. Estimate AUC from judged books
   with both outcomes. Resample whole groups of 16 in 2,000 paired draws.
   Some readers share alternatives, so treating their observations as
   independent could give too little uncertainty.

## Model selection

The first v6 candidate lost high hits at both history lengths. A component
check showed that extra subject and title evidence could crowd out books by
authors the reader repeatedly enjoyed. Development comparisons tested
weaker subject points, uniform weighting across known and new authors,
recency, repeated-choice strength and consistency requirements. We kept
a bounded adjustment for repeated likes at least as strong as the reader's
average. On 528 development histories of 100 books, high hits rose from
3.703 to 3.848. On 96 histories of 250 books they rose from 4.000 to 4.240.

The following validation figures include that adjustment. These readers
helped select the policy. Intervals are for v6 long minus v5 long.

| Earlier works | Measure | v5 long | v6 recent 25 | v6 long | Change [95% interval] |
| --- | --- | ---: | ---: | ---: | ---: |
| 100 | High hits | 3.710 | 3.250 | 3.875 | +0.165 [+0.101, +0.232] |
| 100 | Low hits | 0.067 | 0.087 | 0.075 | +0.008 [−0.008, +0.022] |
| 100 | High hits by unfamiliar authors | 0.716 | 0.925 | 0.819 | +0.103 [+0.063, +0.141] |
| 100 | High hits with filter | 0.948 | 1.145 | 1.071 | +0.123 [+0.071, +0.179] |
| 100 | Low hits with filter | 0.046 | 0.083 | 0.059 | +0.012 [+0.002, +0.022] |
| 100 | Judged AUC | 0.663 | 0.606 | 0.654 | −0.009 [−0.027, +0.006] |
| 250 | High hits | 3.973 | 2.946 | 4.143 | +0.170 [−0.027, +0.375] |
| 250 | Low hits | 0.027 | 0.054 | 0.018 | −0.009 [−0.027, 0.000] |
| 250 | High hits by unfamiliar authors | 0.411 | 0.598 | 0.473 | +0.063 [0.000, +0.125] |
| 250 | High hits with filter | 0.759 | 0.777 | 0.777 | +0.018 [−0.063, +0.116] |
| 250 | Low hits with filter | 0.036 | 0.045 | 0.036 | 0.000 [0.000, 0.000] |
| 250 | Judged AUC | 0.639 | 0.629 | 0.661 | +0.022 [−0.015, +0.051] |

There were 496 and 112 validation readers in 31 and seven groups. Only
146 and 32 had informative within-reader AUC comparisons. The filter filled
all eight slots here. A shorter history recovered more unfamiliar-author
hits, but also more low hits and fewer high hits overall. Among the 100-book
readers, v6 increased filtered low hits compared with v5. These tradeoffs
matter when interpreting the additional high hits.

## Fresh Kindle results

The [locked comparison](reader-model-study.md#locked-confirmation-plan)
used 1,552 readers in 97 groups at 100 earlier books and 320 readers
in 20 groups at 250 books. At 100 books the change cleared both
requirements. The lower bound on high hits was positive, and unfamiliar
authors also gained high hits. This compares the complete scoring
policies. The study cannot attribute that improvement to a single
feature. The 250-book results are exploratory.

| Earlier works | Measure | v5 long | v6 recent 25 | v6 long | Change vs v5 long [95% interval] |
| --- | --- | ---: | ---: | ---: | ---: |
| 100 | High hits | 3.6153 | 3.1688 | 3.7410 | +0.1256 [+0.0883, +0.1624] |
| 100 | Low hits | 0.0773 | 0.0844 | 0.0831 | +0.0058 [−0.0019, +0.0135] |
| 100 | High hits by unfamiliar authors | 0.7075 | 0.9137 | 0.7848 | +0.0773 [+0.0522, +0.1037] |
| 100 | Low hits by unfamiliar authors | 0.0432 | 0.0567 | 0.0509 | +0.0077 [+0.0006, +0.0155] |
| 100 | High hits with filter | 0.9175 | 1.1147 | 1.0496 | +0.1321 [+0.1031, +0.1604] |
| 100 | Low hits with filter | 0.0535 | 0.0689 | 0.0612 | +0.0077 [+0.0006, +0.0155] |
| 100 | Judged AUC | 0.6188 | 0.5719 | 0.6207 | +0.0019 [−0.0091, +0.0123] |
| 250 | High hits | 4.3094 | 3.0688 | 4.4156 | +0.1062 [+0.0156, +0.1907] |
| 250 | Low hits | 0.0250 | 0.0312 | 0.0281 | +0.0031 [0.0000, +0.0094] |
| 250 | High hits by unfamiliar authors | 0.4062 | 0.5375 | 0.4250 | +0.0187 [−0.0344, +0.0656] |
| 250 | Low hits by unfamiliar authors | 0.0156 | 0.0219 | 0.0187 | +0.0031 [0.0000, +0.0094] |
| 250 | High hits with filter | 0.6844 | 0.6813 | 0.6844 | 0.0000 [−0.0375, +0.0375] |
| 250 | Low hits with filter | 0.0281 | 0.0250 | 0.0250 | −0.0031 [−0.0187, +0.0094] |
| 250 | Judged AUC | 0.6482 | 0.6133 | 0.6462 | −0.0020 [−0.0196, +0.0173] |

With 100 previous books, v6 found about one extra highly rated book per
eight slates. Unfamiliar authors accounted for over half the increase.
There was also about one extra **low** hit by an unfamiliar author per
129 slates. With the New authors filter, v6 gained both high and low
hits at 100 books. At 250 books, the two policies found the same number
of filtered high hits. All filtered slates filled eight slots.

Truncating v6 to 25 earlier books favored unfamiliar authors but reduced
overall high hits at both history lengths. Within-reader AUC, available
for 481 and 86 readers respectively, was inconclusive. The evidence is
stronger for recovering highly rated choices than for telling whether
a reader will enjoy one judged book more than another.

## Reproduction

Use a private temporary directory. The stage includes public reading
sequences that could identify people. Supply the digest printed by the first
command to the second. Do not publish or commit a stage.

```bash
uv run --project engine --locked python engine/scripts/evaluate_long_discovery.py \
  prepare "$AMAZON" "$OUT/long.json" --phase validation
uv run --project engine --locked python engine/scripts/evaluate_long_discovery.py \
  score "$OUT/long.json" --stage-sha256 "$STAGE_SHA256" --bootstrap 2000
```

The validation stage SHA-256 was
`91e9ab1e353d1dd7fbc21941bb7af3859fde5b9c0500e34bc4b4b1f4d1451227`.
To reproduce the fresh groups use `--phase test` with a new output path.
The test stage SHA-256 was
`e7ea60e0300fb9c4b5ebe6ac20205daae670c07a08746cf3e7acac50d62126d1`.
