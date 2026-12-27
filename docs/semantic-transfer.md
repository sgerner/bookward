# Can a small semantic model keep more evidence from a short library?

Suppose the reader liked a book by an author whose new book has a
one-line listing. Text similarity has little to work with. This test
asks whether a bounded adjustment for that author's earlier books and
the closest title matches helps the reader find more favorites.

This is a **comparison plan written before validation scoring**. Use
`engine/scripts/evaluate_semantic_transfer.py` and the offline,
checksum-pinned FastEmbed snapshot of `BAAI/bge-small-en-v1.5`. It has
384 dimensions. Keep the existing model, document text, neighborhood
kernel, subject labels, public reference, tie order and variety pass.
No LLM calls, era adjustment, production data or book-specific tuning
enter the comparison.

## What changes

The comparator is v8. Its [sparse text rule](sparse-catalog-results.md)
applies only to local word matching. Its semantic behavior is unchanged
from v6. For the experimental arm only, outside direct community work
matches, use the following rule when **6 to 24 distinct rated books**
remain after candidate exclusions.

* Support is the smaller of one and history size divided by ten. Multiply
  by a fade factor of one through 15 books, then decrease that factor by
  one tenth per book until zero at 25.
* On direct preference and interest points, recover the positive gap
  between book identity and text confidence, scaled by support. For
  positive points recover three quarters of that amount. For positive
  points on familiar authors also apply the v8 familiar-author discount.
* Compare the candidate's set of title words with each earlier title
  using the size of the intersection divided by the geometric mean of
  the two set sizes. The title contribution is three times the best
  liked match minus three times the best disliked match. Add one for
  any liked book by the same author and subtract one for any disliked
  one. Liked means 3.5 stars or more, disliked means 2.5 or less.
  When the nearest negative is closer than the nearest positive, cap
  the title and author contributions separately at zero. The tokenizer
  removes publishing terms, but genre words can still match.
* If an author-level community estimate is available, add up to half
  its signed contribution after text shrinkage, keeping the estimate
  within six points either way. Limit the combined title, author and
  extra estimate to ±4 and multiply by support and identity confidence.
  No extra evidence applies when identity confidence is absent.

Development considered variations and component
diagnostics on reused public development samples. These included
blending sparse and dense similarity, recency, centered distances,
author, title and topic overlap, the nearest likes and dislikes,
and different confidence and support curves. Broader boosts for
familiar authors could displace unfamiliar authors on longer histories.
Restrict any adoption to the tested range and FastEmbed model. Other
embedding providers and the local [exact-word matcher](reader-ranking.md)
are outside this decision. Cached Qwen 4B comparisons are diagnostic.

## Public readers

Use the [pinned Amazon releases](reader-ranking.md#reproduction). Use
the existing reader hash partitions. Each primary account has 10–17
raw reviews in unfiltered Books or Kindle. Exclude accounts with 18
or more reviews in either Books release. In Books, also exclude accounts
with at least six Kindle reviews. Require at least one review before
2020. Exclude readers with at least five before 2020 and at least one
from 2020 on. These restrictions keep the two primary samples separate
and exclude the previously used short and long cohorts.

Sort by timestamp and use the hashed work key to break ties. Retain
distinct works with usable metadata. Require at least ten and a UTC
day boundary before the last four. Keep everything before those four
as history. Sort by first target time and then reader hash. Form groups
of twelve in order. Skip an account if any target overlaps a prior
member's history or targets or any earlier work overlaps a prior target.
Drop a final incomplete group. Each group gives all members **the same
48 candidates** in hashed key order. No rating affects membership or
tie-breaking. Every member has four known later reviews. The remaining
44 are unjudged. The resulting histories contain **6–13 ratings**.
Sampling checks found 6,828 Books and 14,784 Kindle readers in
validation before any comparison on those readers.

Score every complete group on Books and Kindle. Repeat on the same
256 groups per catalog (seed 2741) for three checks. The sparse condition
hides direct history subjects and sets candidate identity confidence
to 0.85. The reference-off condition withholds all four public
references. The diagnostic shuffles earlier stars within each history
using seed 2741 plus the selected reader index. History vectors contain
only the same title and author text as in ordinary scoring.

For a separate safety test, reuse 256 groups of 16 per catalog from
the [sparse catalog study](sparse-catalog-study.md) with the original
targets and alternatives. Use seed 2741 to select the groups. Report
the subset with 14–24 earlier works within these groups. Those readers
were used to evaluate local ranking on these pools, so they cannot
provide fresh confirmation.

Use an independent second sample for **14–24 ratings**. Require 18–28
raw events, with ten or more before 2020 and eight or more since.
Those counts excluded these accounts from the sparse catalog study.
Exclude accounts with at least five events in the other category or 49
in filtered Books. Exclude anyone with eight or more later events on
works reviewed by anyone in the category during 2019. This reserves
every possible participant in the earlier ten-rating study, even before
removing duplicates or works with missing metadata. Require at least
18 usable distinct works. Apply the same day boundary, grouping by
twelve, and target rules as above. Use every complete group. Eligibility
checks found only 228 Books and 588 Kindle readers in validation. This
comparison can flag a reversal, but has limited power to measure gains.

## Measures and gates

Use the same first-eight counts, unfamiliar-author filter, fractions and
AUC definitions as the [v8 comparison](sparse-catalog-study.md#measures-and-decision).
High means four or five stars and low means one or two. The individual
95% intervals use 2,000 paired bootstrap draws of whole groups. AUC
includes only readers with both classes. Also report each reader's
high and low hits **minus the mean number of those same hits on the
eleven other readers' pages**. A universally popular book found by all
twelve contributes zero to this contrast.

Both primary samples must meet all of the following, separately in
validation and in one test pass. All changes are challenger minus v8.

| Measure | Requirement |
| --- | --- |
| High hits per eight | Gain at least 0.025 and positive lower bounds on high and high minus low |
| High hits relative to peers | Positive lower bound |
| High by unfamiliar authors | Positive lower bounds on mixed and unfamiliar-only pages |
| Low hits | Upper bound below +0.009 and fewer than one extra low for ten extra high |
| Fractions among judged results | High lower bound above −0.007 and low upper bound below +0.004 |
| Preference among judgments | High AUC change at least −0.002 with lower bound above −0.008, avoid-low AUC lower bound above −0.012 |

In sparse, reference-off, transfer and independent medium safety checks, hold if a loss
has an upper bound below zero and exceeds 0.01 high, 0.02 high by
unfamiliar authors on the mixed page, or 0.01 in either AUC. The
separate unfamiliar-only page has a gate only on the primary samples.
Also hold if the low count
increases by over 0.012 with positive lower limits on low count and
fraction. For the 14–24 subset apply the same high and high AUC checks,
with loss limits of 0.025 for unfamiliar high and 0.015 for avoid-low
AUC. An increase above 0.015 low with a positive lower bound in this
subset also blocks adoption.

Require 400 primary groups and 500 readers with high AUC and 150 with
avoid-low AUC. The sparse, reference-off and transfer samples each need
256 groups and at least 100 and 50 readers respectively for those
AUCs. Each transfer subset with 14–24 ratings needs 300 readers and
the same AUC support. Each independent medium sample needs at least
15 groups and 30 and 10 readers respectively for the two AUCs. Require
at least 1,980 valid draws per required bound. A diagnostic cannot
promote a change. If validation fails, leave the new test readers
unopened. Do not adjust the rule after validation.

If all requirements pass in both phases, use the rule for 6–13 ratings.
Extend through 24 ratings only if in **each catalog in both phases**
the independent medium sample gains high hits and high hits relative
to peers, and the 14–24 subset of the transfer sample has a positive
lower bound for high hits. Without that agreement, stop at 13. The
point estimate requirements on the small samples cannot establish a
statistically significant benefit for 14–24 ratings. The primary
recovery claim applies only to 6–13.

## Reproduction

Install the locked engine dependencies and point `BGE_CACHE` at the
existing FastEmbed cache containing the snapshot identified by
[the file digests](../engine/scripts/semantic_embeddings.py). FastEmbed
runs on CPU. The program checks the model and tokenizer before use. No
model is downloaded. The complete vector matrices are fingerprinted in
the output. The short suite reuses the same vectors across all four
conditions, including the shuffled diagnostic. Use the same frozen
engine and script sources for both phases.

```bash
PYTHONHASHSEED=0 HF_HUB_OFFLINE=1 uv run --project engine --locked python \
  engine/scripts/evaluate_semantic_transfer.py "$AMAZON" --cache "$BGE_CACHE" \
  --population books --phase validation --condition short-suite
```

Repeat for `kindle` and run `--condition transfer` and `--condition
medium` on both catalogs. Redirect each JSON output to a separate file
prefixed with its phase. For test, supply the six files after
`--validation`. The program checks all ten required non-diagnostic
reports before loading data. Use the frozen sources for the final
decision as well. Missing, mismatched or failed comparisons stop it.

```bash
uv run --project engine --locked python engine/scripts/evaluate_semantic_transfer.py \
  --decide --validation validation-*.json --test test-*.json
```

The inventory is retrospective. Some groups precede 2020, others span
it, and review time is a proxy for reading time. Catalog and list
metadata can postdate the reviews. The sample conditions on later
activity. Repeated works across groups and multiple comparisons are
not reflected in the intervals. A gain in finding a later choice does
not establish better predictions of how a reader will rate a book
they have yet to choose.
