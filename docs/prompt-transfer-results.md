# Local validation of the compact taste prompt

**Keep the compact prompt opt-in.** Its star estimates were closer to readers'
ratings, yet it put fewer of their four- and five-star books in the first eight.
Compared with the full-history prompt, the compact prompt placed 0.10 fewer such
books per page on Goodbooks and 0.25 fewer on Kindle 25. The 95% interval
includes zero on Goodbooks and lies below zero on Kindle 25.
Both samples missed the [predeclared
threshold](prompt-transfer.md#decision-and-sample-sizes-fixed-before-validation)
for a paid follow-up.

The study covers 720 reader cases and 2,160 local prediction calls. The results
describe this local model and these public retrospective pools. They do not
establish quality or cost for the hosted scoring provider.

## Design

The validation used the [revision 6 protocol](prompt-transfer.md) and
`engine/scripts/evaluate_prompt_transfer.py` at commit `68f8bd0b`. The local model
was `qwen3.5:9b`, digest
`6488c96fa5faab64bb65cbd30d4289e20e6130ef535a93ef9a49f42eda893ea7`. Each reader
supplied a fixed candidate pool. Each of three prompts saw the same books in the
same order, with prompt order rotated by reader using seed 2612. The model used
temperature zero, thinking disabled and a 32,768-token context. Candidate release
dates were omitted.

The full-history prompt used read titles, authors and ratings. The compact
`taste-v2` prompt used a locally derived taste profile and selected evidence,
including available topics. The shuffled compact control used the same
construction with permuted history ratings while the ranker retained the real
history. These are complete policies with different evidence as well as different
presentation. The model predicted stars and save interest. The public data lack
save and pass outcomes, so the ranking used only centered star adjustments.
Missing predictions contributed zero adjustment. Each arm ran at full and half
strength on the same v7 ranking and diversification pipeline. The v5 and v6
comparisons are diagnostics.

The Goodbooks sample used 240 readers after excluding the 192 validation readers
in the earlier 20-book study. Each had 25 history ratings and a pool of 24 judged
targets plus 76 alternatives sampled from the original 96 alternatives. File order
approximates chronology and the benchmark contains no Goodbooks synopses. Kindle
25 used 288 readers, the latest 25 earlier ratings, 24 later judged works and 16
alternatives from peers' later choices. Earlier works were excluded before
retaining the history. Descriptions were included where available. Books 10 and
Kindle 10 each used 96 readers, ten earlier ratings, eight judged targets and 32
alternatives sampled at pre-cutoff frequency. These short-history samples are
stress tests because the product requires at least 20 ratings.

The primary endpoint was high hits in the diversified first eight. Low hits are
one- or two-star judged books. AUC measures ordering of judged high and lower
ratings for readers with both classes. Paired 95% intervals use 2,000 reader
bootstrap draws. All readers remain in page metrics, including readers with failed
or incomplete predictions. AUC includes only readers for whom it is defined.

## Prespecified comparisons

Each entry is the paired mean difference in high hits per page, followed by its
95% interval. The second term in each heading is subtracted from the first term.

| Sample | Compact minus full history | Compact minus base | Full history minus base | Compact minus shuffled |
| --- | ---: | ---: | ---: | ---: |
| Goodbooks | −0.100 [−0.242, 0.037] | −0.250 [−0.383, −0.108] | −0.150 [−0.275, −0.021] | 0.046 [−0.088, 0.179] |
| Kindle 25 | −0.250 [−0.389, −0.108] | −0.191 [−0.316, −0.056] | 0.059 [−0.076, 0.194] | 0.139 [0.003, 0.274] |
| Books 10 | −0.135 [−0.406, 0.146] | 0.010 [−0.261, 0.281] | 0.146 [−0.083, 0.375] | −0.135 [−0.313, 0.052] |
| Kindle 10 | −0.229 [−0.459, 0.021] | −0.438 [−0.646, −0.229] | −0.208 [−0.479, 0.073] | 0.104 [−0.083, 0.292] |

For the safety checks, compact minus base low hits were −0.017 [−0.046, 0.013] on
Goodbooks and −0.003 [−0.042, 0.035] on Kindle 25. Compact minus full-history low
hits were −0.038 [−0.083, 0.004] and −0.021 [−0.062, 0.021]. None of these
intervals shows a clear increase in low hits.

Compact minus base high AUC was −0.021 [−0.032, −0.010] on Goodbooks and 0.018
[−0.011, 0.049] on Kindle 25. The respective AUC comparisons included 228 and 153
readers. Compact minus shuffled high AUC was −0.017 [−0.031, −0.003] on Goodbooks
and 0.022 [−0.003, 0.046] on Kindle 25. On Kindle the compact prompt retrieved
more high-rated books than the shuffled control. Its advantage in ordering the
judged books is uncertain.

The half-strength compact minus half-strength full-history high-hit changes were
−0.033 [−0.142, 0.075] for Goodbooks, −0.181 [−0.309, −0.056] for Kindle 25,
−0.063 [−0.271, 0.146] for Books 10 and −0.125 [−0.354, 0.104] for Kindle 10.
These sensitivity checks do not select a deployment weight.

## First-page results on v7

Values are means per reader. High, low and judged count rated books in the first
eight. New authors counts all slots on that page where the author was absent from
the reader’s history. AUC uses the judged books for readers with both high and
lower ratings. F denotes full strength and H denotes half strength.

| Sample | Arm | High | Low | Judged | New authors | High AUC |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Goodbooks | Base | 3.342 | 0.100 | 3.954 | 5.688 | 0.692 |
| Goodbooks | Full history F | 3.192 | 0.121 | 3.788 | 5.833 | 0.674 |
| Goodbooks | Compact F | 3.092 | 0.083 | 3.604 | 6.017 | 0.671 |
| Goodbooks | Shuffled F | 3.046 | 0.092 | 3.600 | 6.096 | 0.689 |
| Goodbooks | Full history H | 3.308 | 0.104 | 3.904 | 5.767 | 0.688 |
| Goodbooks | Compact H | 3.275 | 0.096 | 3.808 | 5.846 | 0.684 |
| Goodbooks | Shuffled H | 3.283 | 0.100 | 3.808 | 5.896 | 0.697 |
| Kindle 25 | Base | 6.208 | 0.156 | 6.698 | 4.226 | 0.562 |
| Kindle 25 | Full history F | 6.267 | 0.174 | 6.788 | 4.312 | 0.587 |
| Kindle 25 | Compact F | 6.017 | 0.153 | 6.486 | 4.674 | 0.580 |
| Kindle 25 | Shuffled F | 5.878 | 0.146 | 6.326 | 4.819 | 0.558 |
| Kindle 25 | Full history H | 6.326 | 0.184 | 6.875 | 4.188 | 0.589 |
| Kindle 25 | Compact H | 6.146 | 0.163 | 6.632 | 4.490 | 0.581 |
| Kindle 25 | Shuffled H | 6.062 | 0.149 | 6.535 | 4.559 | 0.562 |
| Books 10 | Base | 3.021 | 0.167 | 3.427 | 7.396 | 0.605 |
| Books 10 | Full history F | 3.167 | 0.177 | 3.594 | 7.438 | 0.607 |
| Books 10 | Compact F | 3.031 | 0.177 | 3.438 | 7.500 | 0.577 |
| Books 10 | Shuffled F | 3.167 | 0.146 | 3.479 | 7.479 | 0.607 |
| Books 10 | Full history H | 3.250 | 0.198 | 3.688 | 7.385 | 0.615 |
| Books 10 | Compact H | 3.188 | 0.188 | 3.615 | 7.427 | 0.587 |
| Books 10 | Shuffled H | 3.229 | 0.146 | 3.552 | 7.438 | 0.622 |
| Kindle 10 | Base | 2.740 | 0.198 | 3.188 | 7.385 | 0.532 |
| Kindle 10 | Full history F | 2.531 | 0.156 | 2.958 | 7.385 | 0.499 |
| Kindle 10 | Compact F | 2.302 | 0.156 | 2.781 | 7.438 | 0.489 |
| Kindle 10 | Shuffled F | 2.198 | 0.135 | 2.625 | 7.469 | 0.521 |
| Kindle 10 | Full history H | 2.583 | 0.188 | 3.042 | 7.385 | 0.541 |
| Kindle 10 | Compact H | 2.458 | 0.188 | 2.958 | 7.417 | 0.497 |
| Kindle 10 | Shuffled H | 2.490 | 0.135 | 2.917 | 7.406 | 0.504 |

For the v5 diagnostic, full history minus base high hits were −0.067 [−0.221,
0.083] on Goodbooks, 0.271 [0.114, 0.424] on Kindle 25, 0.062 [−0.188, 0.312] on
Books 10 and 0.125 [−0.146, 0.396] on Kindle 10. On v6, compact minus full history
was −0.100 [−0.242, 0.037], −0.285 [−0.427, −0.153], −0.135 [−0.406, 0.146] and
−0.229 [−0.459, 0.021], respectively.

## Prediction quality

Matched MAE uses only judged books with a valid prediction from every prompt,
averaged within reader and then across readers. Goodbooks contributed 238 readers
and 5,677 matched books. Kindle 25 contributed 288 readers and 6,732 books. Books
10 contributed 96 readers and 744 books. Kindle 10 contributed 96 readers and 748
books.

| Sample | Full history matched MAE | Compact matched MAE | Shuffled matched MAE | Full history raw MAE | Compact raw MAE | Shuffled raw MAE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Goodbooks | 0.894 | 0.802 | 0.804 | 0.894 | 0.801 | 0.803 |
| Kindle 25 | 0.679 | 0.594 | 0.624 | 0.678 | 0.594 | 0.624 |
| Books 10 | 0.762 | 0.721 | 0.722 | 0.762 | 0.718 | 0.718 |
| Kindle 10 | 0.787 | 0.764 | 0.744 | 0.786 | 0.758 | 0.744 |

Raw MAE uses each arm's own valid judged predictions, so its set of books can
differ by arm. The shuffled control nearly matched the compact prompt on Goodbooks
and Books 10, and had lower error on Kindle 10. Only Kindle 25 showed a clear
numerical advantage for the correctly paired ratings over the shuffled ratings.
Lower matched MAE alone cannot establish better first-page ranking.

## Coverage and local request measurements

All 2,160 calls were recorded as successful by the provider call counter. Two
Goodbooks responses had no valid predictions because of malformed JSON, one each
for compact and shuffled. Invalid-prediction diagnostics totaled 29, 4 and 3 for
Goodbooks full, compact and shuffled, respectively. The corresponding counts were
19, 6 and 8 for Kindle 25, 6, 0 and 0 for Books 10, and 2, 0 and 0 for Kindle 10.
Diagnostics are parser events, while missing counts below count missing or invalid
candidate predictions.

The table reports complete, partial and no-valid batches as C/P/N. Pool coverage
is valid candidate predictions divided by expected predictions. Prompt bytes,
input tokens and output tokens are mean counts per call. The last column divides
total output tokens by summed measured request latency. The end-to-end rate
includes input processing. The aggregate does not identify warm calls or record
hardware and runtime state, so a separate warm-only throughput estimate is
unavailable. Cached prefixes can be absent from Ollama's input-token counter.

| Sample | Arm | C/P/N | Missing | Pool coverage | Judged coverage | Bytes/call | Input tokens/call | Output tokens/call | p95 seconds | Output tokens per second |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Goodbooks | Full history | 203/37/0 | 61 | 99.75% | 99.51% | 14,315 | 3,853 | 2,498 | 51.62 | 49.33 |
| Goodbooks | Compact | 218/21/1 | 124 | 99.48% | 99.44% | 17,556 | 5,149 | 2,503 | 52.49 | 48.47 |
| Goodbooks | Shuffled | 217/22/1 | 124 | 99.48% | 99.50% | 17,620 | 5,166 | 2,499 | 52.60 | 48.49 |
| Kindle 25 | Full history | 117/171/0 | 192 | 98.33% | 98.18% | 13,756 | 3,414 | 987 | 21.42 | 47.85 |
| Kindle 25 | Compact | 131/157/0 | 166 | 98.56% | 98.52% | 14,986 | 3,939 | 990 | 21.75 | 47.71 |
| Kindle 25 | Shuffled | 139/149/0 | 156 | 98.65% | 98.58% | 15,001 | 3,943 | 991 | 21.80 | 47.97 |
| Books 10 | Full history | 20/76/0 | 85 | 97.79% | 97.27% | 15,008 | 3,576 | 981 | 21.58 | 46.73 |
| Books 10 | Compact | 58/38/0 | 39 | 98.98% | 98.70% | 16,314 | 4,037 | 993 | 22.07 | 46.81 |
| Books 10 | Shuffled | 48/48/0 | 51 | 98.67% | 97.79% | 16,296 | 4,032 | 990 | 21.99 | 46.95 |
| Kindle 10 | Full history | 31/65/0 | 67 | 98.26% | 97.79% | 14,321 | 3,450 | 985 | 20.73 | 48.60 |
| Kindle 10 | Compact | 70/26/0 | 26 | 99.32% | 99.61% | 15,884 | 4,018 | 997 | 21.17 | 48.22 |
| Kindle 10 | Shuffled | 67/29/0 | 29 | 99.24% | 98.96% | 15,893 | 4,022 | 996 | 21.25 | 48.52 |

The counters reported zero provider failures, zero near-limit calls and zero
output-limit calls. The compact prompts had more mean input bytes and recorded
input tokens than full history in all four samples. This local measurement does
not establish hosted-provider pricing or cache savings.

## Interpretation and reproduction

The rule required an average gain of at least 0.10 high hits per page and a
positive lower 95% bound in each primary sample. Both missed it. Goodbooks also
has clear reductions against base in both high hits and high AUC. Kindle 25 has a
clear high-hit reduction against both full history and base. The compact prompt
improved high hits over shuffled ratings on Kindle 25, with a lower bound close to
zero. No clear low-hit increase appeared in the prespecified comparisons.

These are fixed retrospective inventories with partially judged candidates. Kindle
25 alternatives may have been unavailable at the start of 2020. Validation readers
may overlap earlier non-LLM studies. Different pool constructions make raw page
counts unsuitable for cross-dataset comparison. The bootstrap intervals condition
on these shared inventories and do not account for book reuse across readers,
multiple comparisons or prior study selection. Candidate ordering and shared-table
evidence selection differ from production serving. Local Ollama output schema and
decoding differ from the hosted provider. See [optional paid
scoring](llm-taste.md) for provider controls and costs.

Use an isolated checkout of commit `68f8bd0b`, the locked engine environment, the
[pinned public releases](prompt-transfer.md#reproduction), and the model digest
above. Set `GOODBOOKS` and `AMAZON` to their public dataset directories and
`PRIVATE` to a local working directory. The local model service is required during
reproduction.

```bash
PYTHONHASHSEED=0 uv run --project engine --locked python engine/scripts/evaluate_prompt_transfer.py --data-dir "$GOODBOOKS" --dataset goodbooks --phase validation --profiles 240 --bootstrap 2000 --checkpoint "$PRIVATE/goodbooks.jsonl"
PYTHONHASHSEED=0 uv run --project engine --locked python engine/scripts/evaluate_prompt_transfer.py --data-dir "$AMAZON" --dataset kindle25 --phase validation --profiles 288 --bootstrap 2000 --checkpoint "$PRIVATE/kindle25.jsonl"
PYTHONHASHSEED=0 uv run --project engine --locked python engine/scripts/evaluate_prompt_transfer.py --data-dir "$AMAZON" --dataset books --phase validation --profiles 96 --bootstrap 2000 --checkpoint "$PRIVATE/books.jsonl"
PYTHONHASHSEED=0 uv run --project engine --locked python engine/scripts/evaluate_prompt_transfer.py --data-dir "$AMAZON" --dataset kindle --phase validation --profiles 96 --bootstrap 2000 --checkpoint "$PRIVATE/kindle.jsonl"
```

Use one writer per checkpoint. Checkpoints contain pseudonymous reader aggregates
and input digests that can be linked to public benchmark readers. Keep them
private. Preserve and inspect a partial last line before repairing an interrupted
revision 6 checkpoint. Match the original timeout and local Ollama runtime when
resuming, because that revision does not bind them in the fingerprint.
