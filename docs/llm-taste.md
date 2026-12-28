# Optional LLM taste profile

LLM taste context is off by default. It applies only when the existing Claude
scoring path is configured with `ANTHROPIC_API_KEY` and `LLM_SCORING_MODEL`.
Enable it explicitly with `LLM_TASTE_ENABLED=true` in Compose, or
`AFTERWORD_LLM_TASTE_ENABLED=true` for a standalone engine. The provider model
and existing monthly spending limit stay the same.

When enabled, Bookward rebuilds a compact profile locally from eligible ratings,
current save/reject decisions and verified catalog subjects. It uses shrinkage
toward the reader's average, separates distinct topics, and records same-topic
high/low rating examples and counterexamples. The derived profile is not stored
separately. Raw personal notes and unrelated identity fields are not queried or
sent. The prompt contains the compact topic evidence, a few locally selected
reader examples for each candidate, and the candidate's existing title, author,
year, genres and description. The same profile prefix is cacheable across the
batches in one scoring job. Batches of up to 20 candidates keep the inline
evidence format and share its 12,000-character allowance evenly. Larger batches
list each candidate's relevant evidence IDs beside that candidate and render
the selected reader examples once in a shared table within the same
12,000-character evidence allowance. An asterisk marks a matching author.
When both a favorite and a dislike are relevant, the table prioritizes
that contrast for each book. If space is tight it drops optional topic
labels before shortening titles further. Repeated examples share one row.
If an unusually large batch cannot
fit the references and table, Bookward uses compact inline evidence instead.
It leaves a book's evidence empty when no relevant examples exist. Output
reservations include room for
[thinking tokens](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/prompting-claude-sonnet-5-6),
with up to 16,000 tokens for a full batch. Actual usage replaces the reservation on
a completed request. A timed-out request can still be billed, so its reservation
is retained. An incomplete response is logged with token counts, excluding the
reader's prompt and response.

Bookward checks for missing predictions after scoring, after rebuilding
embeddings and on scheduled syncs even if the sources have not changed.
It waits for a current score batch if an edit superseded scoring. For
transient provider failures the scheduler can retry after 15 minutes,
one hour and four hours. Each attempt reserves its own budget. After
the third retry, ordinary triggers wait at least four hours after the
last failure. The provider SDK's own retries are disabled.

### Changes while scoring

A job plans up to 20 batches of 100 books. Before each request Bookward
checks the planned books, ratings and decisions together in a fresh
database snapshot. It drops books that are no longer eligible or whose
title or author changed. It uses revised ratings, omits deleted or excluded
reads, and stops if fewer than 20 of the original rated reads remain.
An undone or superseded decision drops out. Decision history is used only
when at least ten saves and ten rejections remain.

New examples wait for a later job. A new save alone won't evict an older
example from the current job's 1,000-decision limit or force a new prompt
cache write. Editing or removing an example can change the cached prefix
and increase the cost of the next request. If a reset takes away the job
while Bookward is reserving budget, it releases the unsent reservation.

Edits after the snapshot can still race that request. A reply already
in flight can be billed and saved if the job and book identity are still
valid. Individual history edits do not force another paid assessment of
every book. A saved prediction becomes eligible for a history refresh
when the total changes by at least 50 since that prediction, counting
each rated read once and each included decision twice. Replacing an
example without changing that total can leave a prediction cached.

### Spending and saved predictions

For either prompt the engine reserves the full output ceiling and estimates
input conservatively from UTF-8 bytes, including the schema, extra framing
space and a cache miss. A large history can therefore pause a run near the
monthly limit even when it would have cost less on a cache hit. The local
ledger uses the [standard Claude API rates](https://platform.claude.com/docs/en/about-claude/pricing)
for the two supported models, including 1.25× base input for five-minute
cache writes and 0.05× for cache hits. The ledger covers Bookward's prediction
jobs, with no accounting for other applications that use the key.

Taste predictions use a separate, versioned cache policy marker. This prompt
layout is `taste-v2`; enabling or disabling the setting changes which
predictions the next scoring pass uses. The first run
under a different model or prompt can **charge for the entire eligible pool**
over successive batches. The existing small-run throttle and shared monthly
limit still apply. A score can temporarily lose its LLM adjustment while that
policy's prediction is pending. Switching back reuses still-current predictions
from the original policy. Removing a book or correcting its identity clears
all of its predictions. Clearing reading history clears the cache.

The engine also keeps a copy for versions that predate taste profiles.
When both policies have predictions for the same model, the older version
can still use its full-history prediction immediately after a rollback.
Books with only a taste prediction can still incur a first full-history
charge on that version.

After a change, restart the engine. Profiles with existing scores from a
different policy get a background scoring job. A successful source refresh
also checks for a policy change. When Claude scoring is configured, either
path can queue billable predictions. The engine does not call the scoring
provider while serving a recommendation request.

The offline prompt and cache checks use mocked provider responses:

```bash
UV_PYTHON=3.12 uv run --project engine --locked pytest -q \
  engine/tests/test_llm_taste.py engine/tests/test_llm_scoring.py
```

These tests cover prompt bounds, rating contrasts, counterexamples, policy
separation and spending reservations. The [20-book evaluation](reader-prompt-evaluation.md)
and [shared table comparison](prompt-transfer.md) use public histories
and a different local model. In the [larger batches](prompt-transfer-results.md)
the compact profile reduced star prediction error but put fewer highly rated
books in the first eight. The results cannot establish a quality gain for a
hosted provider.
