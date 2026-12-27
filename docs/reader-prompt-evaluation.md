# Local reader-prompt evaluation

`engine/scripts/evaluate_reader_prompts.py` compares full-history and
compact taste prediction prompts, a shuffled-rating control, and the selective
pairwise reranker. It uses pinned public Goodbooks-10k v1.0 files, only the
development or validation partition, and one common pool of 120 candidates per
reader. The CLI defaults to two development profiles and accepts any positive
profile count. There is no `test` phase option, so the held-out test partition
stays sealed.

The rating arms call the production prompt builder with the same candidate
pool. The shuffled-rating control preserves the 25 history books and rating
values while reassigning the ratings with a fixed seed. Every prediction batch
uses the smaller of the production allowance and a shared per-candidate output
allowance (96 tokens per item plus 256 tokens of headroom). The local JSON
schema requires one result per candidate in the batch. Both prompts append the
same explicit JSON instructions. The evaluator declines batches whose UTF-8
input bytes plus 256 tokens for the chat template and the full output budget
would exceed the context size. The direct rating arms leave missing predictions
in their original v5 slots. The blended arms give missing predictions zero
adjustment. Coverage and fallback counts remain visible. The pairwise arm starts
from v5 local order and calls the production selective adjacent pair selector,
score-free prompt builder and agreement-checked swap applier. Every selected
comparison appears in both A/B orientations in one request. Agreement is a
consistency check, with both presentations visible to the same model. A separately seeded set of
random pool pairs measures orientation consistency and preference accuracy
without changing the ranked list. Historical relevance reports the share of
candidate prompts with selected history evidence and matching topic evidence.

The primary metric is the mean **count of actually held-out books rated at
least four stars in the first eight**. The report also includes judged-only
4-plus AUC, observed-only NDCG, low-rating counts, prediction coverage and MAE,
pairwise agreement/swaps, prompt/completion token counts, request and model
latency, and sanitized failure counts. Unjudged books are not counted as low
ratings. NDCG assigns gain only to the observations we have. It cannot tell
whether a reader would enjoy an unjudged book. Ollama may exclude cached
prefixes from its prompt counter. Use input bytes for prompt size and report
missing counters as unknown. These counters do not establish billing savings.

## Fixed validation comparison

The original study uses the frozen `taste-v1` evaluator and scorer in
revision `a4e35ce1`. The current script uses the installed taste policy
(`taste-v2`) and labels its results accordingly. Run the original revision
in a separate checkout to reproduce the old comparison. Keep checkpoints
separate between revisions. The shared table used in large batches is
evaluated separately.

Before opening validation results, fix the first 192 eligible validation
readers, batch size 20, context 16,384 and seed 2612. Keep every selected
reader, even on model failure. Compare the compact and full-history prompts
on held-out four- or five-star books in the first eight, using each prompt's
rating adjustment on top of v5. The public histories have no save or pass
labels, so the rating-only blend matches the information available in the
app. The rating-plus-save blend is a diagnostic. Compare direct predictions,
shuffled ratings, unadjusted v5 and v5 with selective comparisons separately.
Use 2,000 paired reader bootstrap samples and report low ratings, judged-only
AUC, prediction error, coverage, abstentions, A/B preference and p95 latency.
Only a gain of at least 0.10 books per eight with a positive lower 95% bound
and no evidence of worse judged discrimination warrants a larger study.
This local experiment cannot justify changing a hosted model's default.

## Results for the 20-book layout

**The compact prompt reduced rating error but missed the ranking criterion.**
Across all 192 readers, the difference in recovered favorites between
the two rating adjustments was +0.1302 per page of eight. The paired 95%
interval was −0.0521 to +0.3021. The compact prompt improved the count for
67 readers, reduced it for 50 and left 75 unchanged. Low hits changed by
−0.0208 [−0.0521, +0.0052] and judged AUC by +0.0161 [+0.0011, +0.0313].

High and low are counts of observed ratings of 4–5 and 1–2 respectively
in the first eight before diversification. Judged includes all observed
ratings at those positions. AUC uses the 183 readers with both high
and lower ratings in their targets.

| Ranking | High | Low | Judged | High AUC |
| --- | ---: | ---: | ---: | ---: |
| V5 without LLM | 2.964 | 0.063 | 3.521 | 0.6877 |
| V5 and full-history rating | 2.714 | 0.068 | 3.219 | 0.6540 |
| V5 and compact rating | 2.844 | 0.047 | 3.339 | 0.6701 |
| V5 and shuffled-history rating | 2.724 | 0.078 | 3.292 | 0.6460 |
| V5 and selective pairs | 2.974 | 0.057 | 3.536 | 0.6876 |
| Full-history rating alone | 1.974 | 0.099 | 2.661 | 0.5723 |
| Compact rating alone | 2.104 | 0.073 | 2.682 | 0.5847 |
| Shuffled-history rating alone | 1.786 | 0.141 | 2.406 | 0.5516 |

Relative to v5 without an LLM, full-history adjustment lost 0.2500 high
hits [−0.4323, −0.0677]. Compact adjustment lost 0.1198 [−0.3125,
+0.0573]. Both reduced judged AUC, by 0.0337 and 0.0176 respectively.
On their own, full-history predictions beat shuffled ratings by 0.1875
high hits [+0.0313, +0.3490]. Reader information had value, but combining
these local predictions with the existing score did not produce a
demonstrable benefit. Adding predicted saves as well as ratings gave
2.641 high hits for full history and 2.797 for compact. There were no
observed save labels to validate that prediction.

Mean absolute star error fell from 0.897 to 0.800 (paired change −0.0975
[−0.1206, −0.0748]). This compares available predictions within each
reader. Full history covered 4,594 of 4,608 judged targets, compact 4,589
and shuffled 4,601. The [large-batch study](prompt-transfer.md) also
checks error on exactly the same books. Here 97.5% of compact candidate
prompts included earlier examples and 70.6% had a topic match.

### Pair checks and request cost

Selective comparisons added two high hits across 192 pages. The change
per page was +0.0104 [−0.0313, +0.0521]. Nine readers gained and seven
lost. The model picked the same book in both orders for 240 of 704
selected pairs, triggering 128 swaps. Only 29 of those 240 had two
unequal observed ratings. The higher-rated book won 15 times. For
random pairs, the counts were 220 of 768 consistent and two of three
correct. This is too little evidence to establish preference accuracy.
The model saw both orders together. A later
[pair-order study](pair-order-study.md) tested separate calls on 192
other readers and a fully judged inventory.

| Pair selection | A | B | Uncertain | Missing | Truncated requests |
| --- | ---: | ---: | ---: | ---: | ---: |
| Selective | 454 | 471 | 415 | 68 | 4 |
| Random | 476 | 487 | 491 | 82 | 4 |

| Request | Calls | Total input bytes | Output tokens | p95 time per call |
| --- | ---: | ---: | ---: | ---: |
| Full history | 1,152 | 5,770,310 | 578,744 | 10.60 s |
| Compact | 1,152 | 11,445,940 | 579,341 | 11.37 s |
| Shuffled full history | 1,152 | 5,770,310 | 578,681 | 10.59 s |
| Selective pairs | 192 | 970,305 | 41,728 | 6.47 s |
| Random pairs | 192 | 1,008,497 | 45,671 | 6.27 s |

At 25 earlier books, repeating compact evidence per candidate **nearly
doubled** prompt bytes. Of 23,040 candidates, 71 full-history predictions,
81 compact and 20 shuffled fell back. No rating request hit the output
limit. These timings describe one local machine. The shared table,
longer libraries, current base scores and hosted Claude predictions can
behave differently. Both optional policies stay off by default.

## Reproduction

The evaluator uses only `http://127.0.0.1:11434`, with environment proxies and
redirects disabled. Each request explicitly sets Ollama `num_ctx`. The
original comparison supports 8,192 and 16,384. The current evaluator also
supports 32,768. Before inference it checks that the installed `qwen3.5:9b` digest is
exactly `6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7`.
It never pulls or changes a model. Every arm uses temperature zero and the
same seed; Qwen thinking is disabled. Local Ollama inference has no provider
charge.

Set `GOODBOOKS_DIR` to the directory holding the pinned public Goodbooks v1
CSV files. Run the small development pilot with a private scratch directory:

```bash
scratch=$(mktemp -d)
chmod 700 "$scratch"
UV_PYTHON=3.12 TMPDIR="$scratch" uv run --project engine --locked \
  python engine/scripts/evaluate_reader_prompts.py \
  --data-dir "$GOODBOOKS_DIR" --phase development --profiles 1 \
  --batch-size 20 --context-size 16384 --checkpoint "$scratch/checkpoint.jsonl"
```

Larger runs can raise `--profiles`; profile count is intentionally not part of
the checkpoint fingerprint, so a checkpoint can be extended incrementally.
Keep phase, seed, batch size, context size, pinned data files and model digest
and timeout unchanged to resume. The current fingerprint also covers the engine
source and evaluation scripts, but not the local Ollama runtime version; keep
the runtime unchanged. The evaluator rejects mismatched checkpoints.
Validation uses its own phase fingerprint and
never reads the test partition.

The optional JSONL checkpoint contains only profile-numbered metrics, token
counts and failure diagnostics. It does not contain raw reader or book
identifiers, titles, ratings, prompts or model responses. Profile numbers are
pseudonymous and can be linked to readers using the pinned public files. Keep
the checkpoint in a private scratch directory, do not share it, and remove it
after the run.

Use only one writer for a checkpoint; concurrent writers can overwrite progress.
The current evaluator writes each complete update to a private temporary file,
syncs it and atomically replaces the checkpoint. It rejects malformed records;
it does not silently discard them. A process killed during an update can leave
a private temporary file, which can be removed after verifying the writer has
stopped. The frozen original revision uses append-only writes and does not have
these interruption safeguards. Preserve its checkpoint before inspecting or
repairing a partial final line. Checkpoints from different evaluator revisions
have different fingerprints and cannot be mixed.

The public-data prompt and metric tests do not contact Ollama:

```bash
UV_PYTHON=3.12 uv run --project engine --locked pytest -q \
  engine/tests/test_reader_prompts.py
```
