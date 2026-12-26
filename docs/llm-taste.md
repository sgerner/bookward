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
batches in one scoring job. Unfamiliar or weakly matched books can receive more
of the bounded evidence allowance.

Taste predictions use a separate cache policy marker. Enabling or disabling the
setting makes predictions from the other policy ineligible for serving. The
existing scoring job, batch limits, small-run throttle and shared monthly
budget govern any refresh; enabling a policy can therefore make the current
eligible pool due for scoring. No per-book requests or separate spending path
are added. Check the budget before enabling the setting on a profile that
already has many eligible recommendations.

The offline prompt and cache checks use mocked provider responses:

```bash
UV_PYTHON=3.12 uv run --project engine --locked pytest -q \
  engine/tests/test_llm_taste.py engine/tests/test_llm_scoring.py
```

These tests check prompt bounds, topic calibration, rating contrasts,
counterexamples, policy separation and spending reservations. They do not claim
an improvement in reader outcomes; evaluate that separately on private,
chronological held-out data before relying on the signal.
