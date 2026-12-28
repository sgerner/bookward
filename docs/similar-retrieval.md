# Can Find similar surface the next book a reader enjoyed?

A reader starts with one book and asks for others like it. The catalog
may have a synopsis, only a title and author, or something in between.
This [offline study](../engine/scripts/evaluate_similar_retrieval.py)
compares a single proposed rule with the current local word matcher.
It uses no private reading history, hosted model or larger embedding
model. Validation and test both have to pass before enabling the rule.

## What counts as a match

The [previous local matcher](https://github.com/sgerner/bookward/blob/d7f12738d8dd03e40e4bad11b04a7698c06c3301/engine/afterword_engine/similar_books.py)
compares each seed's full embedding document, title, subject and
contributor vectors with weights 1, 0.7, 0.35 and 0.25. It also uses the
bundled community links when enabled. Listing documents include the
word “Subjects” when they have tags. Two otherwise unrelated books
can share that word or labels like “Kindle Store”. A zero score can
also fill a slot in the previous results.

The [proposal](../engine/afterword_engine/similar_books.py) changes
only Find similar with local `hashing-768`. Both endpoints still
need current cached vectors. It makes no remote requests.

* Compare the title, cleaned subject labels and up to 600 characters
  of description separately. Use unit-length vectors of words and
  adjacent pairs. Remove tokens made entirely of format words or
  numbers shorter than three digits. Combine the three vectors with
  weights 1, 0.35 and 0.9 and normalize the sum. Also retain a
  separate title vector.
* Use exact contributor keys. Normalize subjects with the existing
  topic aliases and remove broad catalog labels. For a direct
  Open Library or Seattle catalog match, add distinct subject codes
  with weight 0.45 when a listing already supplies topics and 1
  otherwise. Normalize the topic vector. Never infer additional
  topics from the title.
* Add the combined text, title, contributor and topic dot products
  with weights 1, 0.2, 0.5 and 0.17. For an inventory of `n ≥ 8`,
  multiply each text, title and topic contribution by
  `max(0.1, log((n+1)/(df+1)) / log((n+1)/2))`, where `df` counts
  distinct candidates containing that feature. Keep existing
  community links and average over valid seeds.
* Include a read's synopsis only after checking the read's identity,
  contributor evidence, field provenance, normalization version,
  synopsis kind and text digest. Supply it transiently after checking
  the original vector hash. No change to embedding text or dense
  similarity. Both public references are disabled by the existing
  community opt-out.
* Apply the same fit factor as before, bounded from 0.6 to 1.4.
  Omit exact-word scores of zero before pagination. Preserve the
  tie order by descending Discover score and candidate ID.

Compare the previous policy, the previous scores restricted to exactly
the proposal's supported titles, and the proposal. This
comparison of the two orders on the same titles isolates ordering
from returning fewer results. Both controls use the old read text.

## Readers and pools

Use the [pinned Amazon releases](reader-ranking.md#reproduction).
The [sampler](../engine/scripts/similar_retrieval_data.py) independently
selects Books and Kindle. Require exactly two reviews on distinct UTC
days in the matching unfiltered release. Use the existing account hash
split, first byte 0–50 for development, 51–101 for validation and
102–255 for test. Use only even last bytes, reserving odd last bytes
in both held-out partitions for separate research.

Keep up to 22,000, 80,000 and 160,000 eligible accounts respectively,
by smallest hash before exclusions. Remove anyone present in the other
format or in the filtered Books file. Require two distinct usable
works after catalog matching. Order the reviews by time. Use the
earlier book as the seed and the later book as the target.

Sort readers by target time and account hash. Greedily form complete
groups of 120 readers. Skip collisions so every target is distinct
and no target matches any seed in the group under the existing
work matcher, including edition and supported subtitle variants.
Order each shared pool of 120 targets by product hash. This fixes
tie order without using ratings. Report sampling losses and a digest
of the selected pairs.

The earlier reviews are from different accounts than the three-or-more
review studies. Accounts can still contribute to aggregate inventory
counts. Books can occur in other groups or earlier experiments. This
design selects lightly reviewing accounts with identifiable books.
It cannot identify all accounts belonging to a person. Reviews stand
in for reading choices and may be recorded late. Peer targets and
metadata may postdate a reader's cutoff. A small pool of reviewed
titles cannot represent every live catalog.

## Searches and controls

Run all four seed conditions with references enabled, then disabled.
To isolate retrieval, use neutral Discover fit for these eight cells.

1. **Candidate** uses the first book's listing, including any available
   description and topics.
2. **Read** uses its title, author, rating and subjects. Only the
   proposal can also use the first book's catalog description. These
   are Amazon descriptions, a proxy for having verified read metadata.
   The density and quality of live verified synopses may differ.
3. **Tags** uses the same read without attaching any description.
4. **Bare** strips all subjects and descriptions from the read.

The **fit/read** check repeats the second condition with
references on. Use up to 40 groups evenly spaced across the time
ordering, including its endpoints. Compute [v10](reader-ranking.md)
with the single earlier rating in the local exact-word profile.
Use the resulting scores for every arm with the same title, subject
and description inputs for the ordinary ranking. Publication era
and hosted predictions stay off. The proposal's additional synopsis
can affect only similarity.

The **mixed/list** check uses all groups with references and neutral
fit. Combine the reader's read with the next reader's seed as a
candidate listing, wrapping around within each group. Keep the same
owner's target. Score both seeds together, including the combined
community direction. This tests whether a second anchor overwhelms a
useful match. It cannot establish gains on real personal lists or
longer collections. The 120-book pools also leave performance and
quality on much larger inventories uncertain.

On development we explored 48 and 120 titles per pool, several
weights for title, author, surname, subject, description and reference
matches, with and without frequency adjustment. Development includes
earlier exploratory accounts with both hash parities. The results
informed the choice of one rule and its limits. They do not count
toward adoption.

## Decision fixed before validation

A high is a four- or five-star target. A low is a one- or two-star
target. For each high, credit reciprocal rank from positions 1–8,
zero for an omission or an empty response. The average is high MRR@8.
Peer-adjusted MRR subtracts the mean reciprocal rank of the same
target for the 119 other seeds. Other readers' choices remain
unjudged. A uniform random full page has expected high MRR@8 of
about 0.0226. A single target cannot measure within-reader rating AUC.

Report highs and lows per reader, recalls within rating groups,
the first position, shown slots and empty searches. Break out high
MRR and high and low recall by familiar versus unfamiliar author,
presence of seed and target descriptions, and high or low seed rating.
Use paired 95% percentile intervals from 2,000 resamples of entire
groups. Require at least 1,980 usable draws for each decision.
Intervals condition on the sampled inventory and do not adjust
for recurring books across groups, development tuning or multiple
comparisons.

Apply the [same criteria](../engine/scripts/similar_retrieval_decision.py)
to each format independently on validation, and only if both pass,
again on test. Require every cell. Except where specified, differences
are proposal minus previous, with rates expressed as fractions.

* Require at least 170 complete groups per format and all 40 fit
  groups. Each full sample needs 15,000 highs and 700 lows. Fit
  needs 3,000 highs and 150 lows.
* The primary cells are **native/candidate** and **native/read**
  with references on. In each, require a high MRR gain of at least
  0.005, with strictly positive lower bounds for both raw and
  peer-adjusted gains. Require a positive high MRR change against
  the same-support control and more high hits per reader. Allow at
  most 0.004 extra low hits per reader and at most one extra low
  per four additional highs. Require at least 8,000 unfamiliar-author
  highs and veto a high MRR interval entirely below zero for them.
* For every candidate, read and mixed-list cell, veto a high MRR interval wholly
  below zero or a lower endpoint below −0.005 (−0.015 on fit).
  Permit at most 5% empty searches.
* For tags and bare seeds, require a high MRR lower endpoint of
  at least −0.015 and at most 20% empty searches. We accept that
  omitting unsupported results can lose chance hits. These bounds
  limit the loss and do not demonstrate a gain on sparse records.
* In every cell veto a high MRR interval entirely below zero
  against the same-support control or a low hit change with lower
  endpoint above 0.004 against the original policy.

## Reproduction

Run at the frozen commit with the engine lockfile and one unused
output path per phase. Set `AMAZON` to the local release directory.
The [runner](../engine/scripts/evaluate_similar_retrieval.py) checks
the code, plan, releases, reference files and dependency versions.
It recomputes the validation verdict before loading test readers.
A missed gate writes the report, then returns a nonzero status.

```bash
set -e
export PYTHONHASHSEED=0 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
cmd=(uv run --project engine --locked python engine/scripts/evaluate_similar_retrieval.py --amazon "$AMAZON" --workers 4)
"${cmd[@]}" --phase validation --output local-validation.json
"${cmd[@]}" --phase test --validation local-validation.json --output local-test.json
```
