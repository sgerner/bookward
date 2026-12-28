# Local prompt transfer on full prediction batches

**[Validation results](prompt-transfer-results.md)** support keeping the
compact prompt opt-in. It estimated stars more closely but ranked fewer
highly rated books in the first eight on both primary samples.

The [20-book study](reader-prompt-evaluation.md) used a separate prompt
layout. With 21–100 candidates Bookward uses a shared table of earlier
examples so each matching book can refer to both positive and negative
evidence. This study tests the production **taste-v2** prompt layout on
larger batches. It compares **complete prediction policies**. The compact
prompt can use topics from earlier reads, while the standard prompt presents
their titles, authors and stars. A difference could be due to the evidence
available as well as its presentation.

## Frozen inputs and policies

Use `engine/scripts/evaluate_prompt_transfer.py` at `68f8bd0b`. This is
evaluation script revision 6. The ranking comparisons include both v6
and [v7](topic-transfer.md). The local model is the same pinned
`qwen3.5:9b` used in the 20-book experiment. The production prompt
builder supplies instructions and book data, but the local study uses
Ollama's output schema and decoding. It does not send them to a hosted
provider, change the embedding model or use any private library.

Each reader supplies one fixed pool. Present the same candidates to all
three prompts in the same order. Rotate prompt order by reader, with
seed 2612. Run one request per prompt at temperature zero, thinking off,
with an explicit 32,768-token context. Exclude release dates. Keep
all readers, including failures. The model predicts stars and save
interest, but these public histories lack save and pass decisions.
Only the centered star adjustment affects scores. Missing predictions
receive zero adjustment. Keep the same archived public indexes, local
text matcher and diversification policy for every comparison.

The production prompt builder uses the same shared-table layout at 100
books, but this benchmark orders pool items by a stable hashed work key.
Serving selects pending books by prediction status and base score, and
centers predictions over active Discover candidates, which may differ from
the study pool. Example IDs and some shared-table choices depend on candidate
order. This comparison therefore does not establish full serving parity.

* **Goodbooks** uses 25 earlier ratings and 100 candidates. Keep the
  24 observed targets and sample 76 alternatives from the 96 in the
  original pool. Skip the first 192 validation readers who took part in
  the 20-book experiment. File order approximates chronology. Goodbooks
  has no synopses in this benchmark.
* **Kindle 25** uses 25 earlier ratings, real descriptions where available
  and 40 candidates. Select [judged validation histories](judged-transfer.md)
  with 24 distinct post-cutoff works. Exclude every earlier work before
  retaining the latest 25 for scoring. Mix the 24 with 16 alternatives
  drawn from peers' later choices. This is a retrospective pool. Some
  items may not have been available at the start of 2020.
* **Books 10** and **Kindle 10** use ten earlier ratings and pools of
  eight observed choices with 32 alternatives drawn at pre-cutoff
  frequency. The product requires at least 20 ratings for prediction.
  These shorter histories are stress tests only.

The validation readers can overlap earlier non-LLM studies. Do not
compare raw first-page hits across the different pools or extrapolate
to a present-day inventory. No ratings from a reader's targets enter
their prompts.

## Comparison

Compare the standard and compact rating adjustments at full strength
on v7. The primary endpoint is the paired change in four- or five-star
books in the first eight after diversification. Compare each separately
with the same base ranking without an LLM. A high count measures recovery
of observed favorites. It does not measure enjoyment of unseen choices.
Report low hits (one or two stars), counts of judged positions, unfamiliar
authors, high AUC among rated books with both classes, and intervals from
2,000 paired reader bootstrap draws.

Use shuffled history ratings in the compact prompt as a control while
keeping the actual history in the base score. Report half strength for
each arm as a sensitivity check. Do not pick a weight retrospectively.
Compare mean absolute error only on the intersection of judged books with
valid predictions from all three prompts for each reader. Give readers
equal weight and report the number of readers and books contributing.
Quality summaries for each arm also retain its own raw error, which can
use a different set of books. Report partial and failed batches, coverage,
input bytes, output tokens if known and measured p95 request latency.
Cached prefixes can be missing from Ollama's prompt token counter.

A difference can justify further testing on the intended provider. It
cannot establish savings, quality or eligibility for a different model.
These results alone will not enable a paid feature.

### Decision and sample sizes fixed before validation

Use the next 240 Goodbooks readers after the exclusion above and the
first 288 eligible Kindle 25 readers. Analyze each separately. To justify
a follow-up on the intended provider, require the compact prompt to add
at least 0.10 high hits per page over the full prompt on **both**,
with a positive lower 95% limit on each. Require no clear reduction in
high AUC or high hits versus the base ranker and no clear increase in low
hits relative to either comparator. Here a clear change means that the
whole paired 95% interval is on one side of zero. Check separately
whether the compact prompt improves on shuffled ratings.

Use the first 96 eligible readers apiece for Books 10 and Kindle 10.
These checks, the half-strength variants and v5 and v6 comparisons are
diagnostics. Use the local pilots only for timing and batch coverage.
Keep every reader in every comparison where the metric is defined.
Intervals are conditional on the shared inventories and the models in
this study. No interval accounts for reuse of the same books across
readers, multiple comparisons or selection in previous studies.

## Reproduction

Use a private working directory, the revision above and the
[pinned releases](reader-model-study.md#reader-partitions-and-evidence).
The checkpoint contains per-reader aggregates. Keep the files local.
Profile numbers and input digests are pseudonymous: someone with the pinned
public files can link them to benchmark readers. Do not share checkpoints.
For Goodbooks, set `DATA` to the Goodbooks directory and run the
following command. For the other comparisons use the Amazon directory
and substitute `kindle25` and 288, `books` and 96 or `kindle` and 96.

```bash
PYTHONHASHSEED=0 uv run --project engine --locked python \
  engine/scripts/evaluate_prompt_transfer.py --data-dir "$DATA" \
  --dataset goodbooks --phase validation --profiles 240 --bootstrap 2000 \
  --checkpoint "$PRIVATE/goodbooks.jsonl"
```

Choose a different checkpoint path for each dataset. An interrupted
run can resume with the same inputs and its original checkpoint. Use one
writer per checkpoint; concurrent runs can overwrite each other's progress.
The frozen revision above appends JSONL and can leave a partial last line if
interrupted during a write. Preserve the file and inspect it before repairing
an incomplete final line; malformed records are rejected rather than skipped.
Newer evaluator revisions atomically replace and sync each complete checkpoint,
but have different fingerprints and cannot resume the frozen revision's file.
Keep the same timeout and local Ollama runtime when resuming. The frozen
revision does not bind the timeout or runtime version; newer fingerprints bind
the timeout but still do not record the runtime version. Context-bound refusals
count as zero-latency calls, so check their counts before comparing latency.
