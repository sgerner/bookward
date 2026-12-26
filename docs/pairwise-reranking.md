# Selective pairwise LLM reranking

Selective pairwise reranking is an opt-in experiment inside the existing LLM
reranker. It compares at most four disjoint adjacent pairs near the first eight
results and the visible boundary. A pair is eligible only when its base-score
gap is at most `2.5`; scores are used for selection and safety checks, and are
never sent in the prompt. Each selected pair is shown twice with A and B
reversed in one batched request.

The model must choose the same book in both orientations. `uncertain`, a
missing answer, a disagreement between orientations, a changed ordered head, or
a score gap above `2.5` leaves that pair in its original order. Accepted
preferences can swap only the two adjacent books in their pair. The base scores
stay unchanged, and the disjoint-pair cap means a book can move by at most one
slot. Candidate IDs are used only by the local adapter to validate and apply
the response; the prompt uses opaque comparison IDs and book metadata.

## Local deployment

The feature stays off unless `LLM_PAIRWISE_ENABLED=true`. The normal LLM
reranker must also be enabled for the active profile. Pairwise mode accepts only
the Ollama adapter, a local endpoint whose hostname is present in
`LLM_RERANK_ALLOWED_HOSTS`, and a model name that does not end in `-cloud` or
`:cloud`. Unsupported settings return the existing personalized base order;
they do not fall back to a cloud model.

For a Compose Ollama service, configure the equivalent values in the local
`.env` file:

```dotenv
LLM_RERANK_ENABLED=true
LLM_PAIRWISE_ENABLED=true
LLM_RERANK_MODE=ollama
LLM_RERANK_API_URL=http://ollama:11434
LLM_RERANK_ALLOWED_HOSTS=ollama
LLM_RERANK_MODEL=qwen2.5:7b
```

Add every trusted local endpoint hostname to `LLM_RERANK_ALLOWED_HOSTS`.
Pairwise uses the current background-on-cache-miss path, so the request serves
the base slate while one bounded provider call runs. Results remain scoped by
profile, database path, and restore epoch, and exact decision evidence can
replay the recorded adjacent swaps without a provider call.

## Offline evaluation interface

The prompt builder and applier are pure functions suitable for an evaluation
script. They do not enable provider calls or depend on account settings:

```python
from afterword_engine.llm_reranker import (
    apply_pairwise_preferences,
    build_pairwise_rerank_prompt,
    select_pairwise_comparisons,
)

pairs = select_pairwise_comparisons(candidates, top_k=24)
messages = build_pairwise_rerank_prompt(
    reads,
    candidates,
    interaction_events=events,
    top_k=24,
    comparisons=pairs,
)
# Feed `messages` to an offline evaluator and retain its comparison records.
reranked, diagnostics = apply_pairwise_preferences(
    candidates,
    pairs,
    comparison_records,
    top_k=24,
)
```

For public-data scoring, compute the returned order against the observed reader
outcomes; do not use the model's rationale as an evaluation label. The prompt
includes the same reader-specific history used by the existing grounded
reranker, and it excludes active decisions about works present in the slate.

Run the focused offline coverage with:

```bash
UV_PYTHON=3.12 uv run --project engine --locked pytest -q \
  engine/tests/test_llm_pairwise_reranking.py engine/tests/test_llm_reranker.py
```
