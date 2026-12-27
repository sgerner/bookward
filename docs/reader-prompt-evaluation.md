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
unchanged to resume. The current fingerprint also covers the engine source
and evaluation scripts. The evaluator rejects mismatched checkpoints.
Validation uses its own phase fingerprint and
never reads the test partition.

The optional JSONL checkpoint contains only profile-numbered metrics, token
counts and failure diagnostics. It does not contain reader identifiers, book
identifiers, titles, ratings, prompts or model responses. Keep it in a private
scratch directory and remove that directory after the run.

The public-data prompt and metric tests do not contact Ollama:

```bash
UV_PYTHON=3.12 uv run --project engine --locked pytest -q \
  engine/tests/test_reader_prompts.py
```
