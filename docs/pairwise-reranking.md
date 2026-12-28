# Selective pairwise LLM reranking

Selective pairwise reranking is an opt-in experiment inside the existing LLM
reranker. It compares at most four disjoint adjacent pairs near the first eight
results and the visible boundary. A pair is eligible only when its base-score
gap is at most `2.5`; scores are used for selection and safety checks, and are
never sent in the prompt. Each selected pair is shown twice with A and B
reversed in one batched request. Pair order and presentation order are shuffled;
the model receives distinct opaque response IDs and randomized initial A/B
orientation. The adapter retains the local mapping needed to validate answers.

The two reversed presentations form one position-bias consistency check, not
independent evidence. The model must choose the same book in both orientations.
`uncertain`, a missing answer, a disagreement between orientations, a changed
ordered head, or a score gap above `2.5` leaves that pair in its original order.
Accepted preferences can swap only the two adjacent books in their pair. The
base scores stay unchanged, and the disjoint-pair cap means a book can move by
at most one slot. Candidate IDs are used only by the local adapter to validate
and apply the response; the prompt uses short opaque response IDs and book
metadata. A rationale is limited to eight words or can be empty; applied
rationales are clipped to that length.

Pairwise order is applied before discovery-slate diversification. Diversity
constraints can therefore override a pairwise preference when they justify a
later slate reorder. Exact decision evidence records and replays the pairwise
stage result; it also stores the pre-rerank head and reason for failed or
ineligible pairwise calls so an unchanged order can replay exactly.

The [pair-order study](pair-order-study.md) compared this single request
with separate calls for each orientation. Separating the calls took longer
and showed no accuracy advantage on 324 unequal-rating pairs.

## Local deployment

The feature stays off unless `LLM_PAIRWISE_ENABLED=true`. The normal LLM
reranker must also be enabled for the active profile. Pairwise mode accepts only
the Ollama adapter, a local endpoint whose hostname is present in
`LLM_RERANK_ALLOWED_HOSTS`, and a model name that does not end in `-cloud` or
`:cloud`. Pairwise mode also rejects a configured API key. Unsupported settings
return the existing personalized base order; they do not fall back to a cloud
model. `LLM_PAIRWISE_ENABLED` is deployment-wide, while reranker settings are
profile-specific. If the global pairwise toggle is enabled for a deployment and
a profile uses a non-Ollama mode, that profile's request fails closed to its
personalized base order without making the profile's normal listwise provider
request. Keep the toggle off when existing cloud/listwise profiles must continue
to rerank; enable it only when all active reranker profiles are intended to use
allowlisted local Ollama.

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
Pairwise uses the current background-on-cache-miss path, so the recommendation
request serves the base slate while one bounded provider call runs. The
provider timeout remains capped at 25 seconds, the Ollama response is capped
at 768 generated tokens, and each request compares at most four disjoint pairs
in both orientations.

Validated outcomes can be reused from the per-profile SQLite database for up to
24 hours, with a cap of 32 entries per profile. The in-memory reranker cache
keeps its existing 15 minute lifetime. The durable table stores only candidate
IDs, their adjacent positions, and a winner ID or abstention; it stores no
prompts, titles, rationales, API keys, or reading history. Its digest key
covers the profile and database, restore epoch, prompt, compared book content,
configuration, active history, and ordered slate IDs. Score changes are omitted
from that key, then the current score gap is checked again before any swap.
Persisted decisions also have to match the current compared IDs and positions,
and application rechecks the full ordered head. A changed prompt, relevant
history, ordered slate, or restore epoch cannot reuse a result.

Only the background worker writes new outcomes. Requests make a bounded
read-only lookup. An unavailable outcome is a cache miss. If Bookward cannot
verify that the inputs are current, it keeps the base order. Profile deletion,
history reset and relevant LLM settings changes clear stored outcomes in the
same transaction. Other changes to the slate make old entries unreachable.
Subsequent writes prune expired entries and enforce the size limit.

## Changes between pages or during a request

Both rerankers check the profile's input generation before sending a prompt
and after receiving the reply. Excluding, editing a rating, deleting a read,
undoing feedback or reversing a preference advances that generation and
clears stored outcomes. A prompt already sent to a provider cannot be
recalled. Bookward discards a reply if the inputs changed during the call.

Later pages can reuse the first page's order when you add a read or follow a
save with a library import. If earlier evidence is withdrawn, a continuation
falls back to the base order. This also applies to older runs without a
recorded generation. Start again at page one for a new ranking. Historical
decision replay still uses the original evidence without a provider call.

## Offline evaluation interface

The prompt builder and applier are pure functions suitable for an evaluation
script. They do not enable provider calls or depend on account settings:

```python
from afterword_engine.llm_reranker import (
    apply_pairwise_preferences,
    build_pairwise_rerank_prompt,
    select_pairwise_comparisons,
    shuffle_pairwise_comparisons,
)

pairs = shuffle_pairwise_comparisons(
    select_pairwise_comparisons(candidates, top_k=24),
    seed=20261226,
)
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

For public-data scoring, apply the same presentation transform to selective
and random-control pairs before building prompts and parsing output. Use the
transformed records for both `build_pairwise_rerank_prompt` and
`apply_pairwise_preferences`. Each pair record's `forward_first_is_a` field
maps the original first candidate to A in its first orientation; the reverse
orientation uses the complement. Combine the two answers into one pair-level
consistency result; do not count them as independent judgments. For a randomized
control, use a different seed. Compute returned orders against observed reader
outcomes and do not use rationales as evaluation labels. The prompt includes
the same reader-specific history used by the existing grounded reranker, and it
excludes active decisions about works present in the slate.

In a [local public-data trial](reader-prompt-evaluation.md#pair-checks-and-request-cost)
the 128 swaps added two highly rated books across 192 pages. The interval
included both improvements and losses. Selective comparisons stay opt-in.

Run the focused offline tests with the following command.

```bash
UV_PYTHON=3.12 uv run --project engine --locked pytest -q \
  engine/tests/test_pairwise_cache.py \
  engine/tests/test_llm_pairwise_reranking.py \
  engine/tests/test_llm_reranker.py
```
