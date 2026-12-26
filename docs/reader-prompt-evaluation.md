# Local reader-prompt evaluation

`engine/scripts/evaluate_reader_prompts.py` compares full-history and
`taste-v1` prediction prompts, a shuffled-rating control, and the selective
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
schema requires one result per candidate in the batch. Batch size bounds prompt
length. Missing or invalid predictions fall back to the local v5
ordering; coverage and fallback counts remain visible. The pairwise arm starts
from v5 local order and calls the production selective adjacent pair selector,
score-free prompt builder and agreement-checked swap applier. Every selected
comparison appears in both A/B orientations. A separately seeded set of
random pool pairs measures orientation consistency and preference accuracy
without changing the ranked list. Historical relevance reports the share of
candidate prompts with selected history evidence and matching topic evidence.

The primary metric is the mean **count of actually held-out books rated at
least four stars in the first eight**. The report also includes judged-only
4-plus AUC, observed-only NDCG, low-rating counts, prediction coverage and MAE,
pairwise agreement/swaps, prompt/completion token counts, request and model
latency, and sanitized failure counts. Unjudged books are not counted as low
ratings. The initial one-profile runtime pilot did not establish a quality
gain: both rating prompts exhausted the local output allowance and produced no
parsed predictions. The evaluator now reports output-limit hits and requires
exact batch length in its local prediction schema.

The evaluator uses only `http://127.0.0.1:11434`, with environment proxies and
redirects disabled. Each request explicitly sets Ollama `num_ctx` to 8192 or
16384. Before inference it checks that the installed `qwen3.5:9b` digest is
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
  --batch-size 16 --context-size 8192 --checkpoint "$scratch/checkpoint.jsonl"
```

Larger runs can raise `--profiles`; profile count is intentionally not part of
the checkpoint fingerprint, so a checkpoint can be extended incrementally.
Keep phase, seed, batch size, context size, pinned data files and model digest
unchanged to resume. A checkpoint with a different fingerprint is rejected
instead of silently skipped. Validation uses its own phase fingerprint and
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
