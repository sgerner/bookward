# Does separating the two book orders improve pairwise ranking?

**Keep selective comparisons opt-in and use one prompt.** Presenting the two
orders separately gave eight fewer correct answers on 324 unequal-rating
pairs. The interval includes no difference. Both formats put three more
highly rated books in the first eight across 192 readers. The split took
17% longer on this CPU.

## Design fixed before validation

A model shown a pair twice in one prompt can make its answers agree without
making a better choice. Compare the [single request](pairwise-reranking.md)
with two requests in separate contexts, one for each orientation. Both
require agreement on the same book to change the order. Keep base order
for an abstention, missing answer, invalid answer or disagreement, including
in the accuracy denominator. A valid answer for another pair still counts.

Use 192 Goodbooks-10k v1.0 validation readers at zero-based positions
432 through 623 in the [reader study](reader-model-results.md) order. The
first 192 were used for the [20-book prompt study](reader-prompt-evaluation.md)
and the next 240 reserved for [batch prediction](prompt-transfer.md).
The sample may overlap earlier non-LLM evaluations. Development calls
checked request format and runtime. The local protocol was recorded
on 27 December 2026 at 09:29 UTC before validation.

Each reader supplies 25 earlier ratings and 24 later reviewed books. Keep
the latter in the hash order from the mixed inventory and hide their stars.
Use the v7 exact-word scorer and all four public reference files. This
corpus supplies no synopses. Omit publication era and any separate LLM
prediction adjustment. Compare at most four disjoint adjacent pairs in
the first eight or across positions eight and nine at gaps up to 2.5 points.
Both arms get the same comparisons, opaque identifiers and evidence.

Set the judgment seed to 2612 + 91003 + reader index. Randomize arm and
split request order deterministically by reader. The single call came first
for 89 readers and the split for 103. Allow 768 output tokens in one call
or 384 in each of two calls.

The primary measure is split minus single-request accuracy, pooled over
all selected pairs with unequal observed stars. Score the higher-rated
book first as correct. Resample whole readers together across arms for
2,000 draws and use the 2.5th and 97.5th percentiles. Consider a larger
split study only with at least 100 unequal pairs, a gain of at least
two percentage points and positive lower bounds against both the single
request and base order. This diagnostic cannot enable either policy by
default.

## Results

| Order | Higher-rated book first | Accuracy | High hits in first 8 | Low hits in first 8 |
| --- | ---: | ---: | ---: | ---: |
| Base | 173/324 | 53.40% | 1,213 | 75 |
| One request | 181/324 | 55.86% | 1,216 | 75 |
| Two requests | 173/324 | 53.40% | 1,216 | 75 |

**The split failed the gate.** Its difference from one request was −2.47
percentage points (95% interval −6.55 to +1.55). Against base order the
split gained 0.00 points [−2.99, +3.00] and one request gained 2.47
[−1.24, +6.54].

Hit counts are after slate diversification. A high hit is four or five
stars and a low hit one or two. The per-reader high-hit differences from
base were +0.0156 [0.0000, +0.0313] for one request and +0.0156
[0.0000, +0.0365] for two. The split versus single difference was
0.0000 [−0.0156, +0.0156]. Neither format changed low hits for any reader.

| Outcome across 635 selected pairs | One request | Two requests |
| --- | ---: | ---: |
| Agreed with the base | 108 | 83 |
| Agreed on the reversal and swapped | 74 | 49 |
| Chose different books | 81 | 64 |
| At least one abstention | 372 | 439 |
| Missing answer | 0 | 0 |
| Repeated A / repeated B within disagreements | 27 / 54 | 48 / 16 |
| Correct among resolved unequal pairs | 54/102 | 28/68 |

The split resolved fewer pairs (20.8% versus 28.7%). The two resolved
subsets differ, so accuracy on those subsets alone would be misleading.
Even the pooled result measures ordering among books the reader reviewed.
It does not establish catalog discovery, satisfaction with an unseen book,
or how another model or runtime would perform.

| Resource | One request | Two requests |
| --- | ---: | ---: |
| Calls | 192 | 384 |
| Input bytes | 921,236 | 1,387,080 |
| Reported prompt tokens | 280,963 | 418,623 |
| Reported output tokens | 38,222 | 39,371 |
| Mean seconds per reader | 44.44 | 51.85 |
| p95 seconds per reader | 71.05 | 86.33 |

All calls reported token counts. Times sum request durations per reader
on one machine under concurrent load. They exclude data preparation.

## Reproduction

The original run used revision `2afa33f8b297faa11a6368c3462ebc71587ed9f1`.
Later identity changes can alter which pairs are selected. Copy the portable
runner into that revision for a matched comparison. An offline replay with
synthetic replies verified all 192 base orders, scores, pair selections,
576 request payloads and mock outcomes against the original runner. Rereading
the completed per-reader aggregates also reproduced the published point
estimates, intervals, counts, token use and timings. No inference was repeated
for those checks.

Use the verified [Goodbooks release files](reader-ranking.md) in
`$GOODBOOKS`, an existing local Qwen3.5 9B GGUF at `$MODEL_FILE` and a
compatible llama.cpp server executable at `$SERVER`. From the repository root
create an isolated directory on a filesystem with Unix socket support.

```bash
set -eu
umask 077
PRIVATE=$(mktemp -d)
export PRIVATE
git archive 2afa33f8b297faa11a6368c3462ebc71587ed9f1 engine |
  tar -x -C "$PRIVATE"
cp engine/scripts/evaluate_pair_order.py "$PRIVATE/engine/scripts/"
SERVER_SHA=$(sha256sum "$SERVER" | cut -d' ' -f1)
"$SERVER" --model "$MODEL_FILE" --alias qwen3.5:9b --device none -ngl 0 \
  -t 6 -tb 6 --offline --no-ui --host "$PRIVATE/server.sock" \
  --parallel 1 --ctx-size 8192 --cache-ram 0 --reasoning off \
  --no-warmup --log-disable --poll 0 &
server_pid=$!
trap 'kill "$server_pid" 2>/dev/null || true' EXIT
until curl -fsS --unix-socket "$PRIVATE/server.sock" http://localhost/health >/dev/null 2>&1
do
  kill -0 "$server_pid"
  sleep 1
done
uv run --project "$PRIVATE/engine" --locked python \
  "$PRIVATE/engine/scripts/evaluate_pair_order.py" \
  --data-dir "$GOODBOOKS" --checkpoint "$PRIVATE/metrics.jsonl" \
  --socket "$PRIVATE/server.sock" --model-file "$MODEL_FILE" \
  --server-file "$SERVER" --server-file-sha256 "$SERVER_SHA"
```

The runner verifies the GGUF and server files and local service alias.
The original manifest hash is provided for provenance. The operator
must ensure the running server actually uses those files and settings.
A different server binary has a different fingerprint. The client uses
only the Unix socket, schema-constrained replies, temperature zero and a
600-second timeout. Set `--profiles` below 192 for a smoke run with a
separate checkpoint. Only a complete registered sample can pass.

The checkpoint contains per-reader counts, timings, error categories,
sample positions and a run fingerprint. Transport and HTTP errors stop
the run before checkpointing the affected reader. Resume with the same
paths and inputs after restoring the service. The reader restarts with
both arms. Truncated or unusable model answers retain base order. Keep
the companion manifest and directory private. The portable
runner has its own fingerprint and cannot append to the original study.
Remove the scratch directory when finished after saving any reports needed.

| Original input | SHA-256 |
| --- | --- |
| Qwen3.5 9B model manifest | `6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7` |
| GGUF | `dec52a44569a2a25341c4e4d3fee25846eed4f6f0b936278e3a3c900bb99d37c` |
| llama-server | `dbfeea380cdc1de9bbfe32399befbcd8381a3c5ac83e573d79d0fa41bdc40037` |
| Study runner | `978f77faf6a23555350ed23ba1d53bdcb3e18c73252b5eca152bd2c1c49e5361` |
| Study fingerprint | `36131a6ff5f29167ee7a0a047af95d4575d46a0d4433c6d2654e961ebacaebcd` |
