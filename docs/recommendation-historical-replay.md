# Historical 1–5 star recommendation replay

`engine/scripts/evaluate_historical_ratings.py` hides each rated book from its own reading history, scores it with the production ranker using books read on strictly earlier days, and compares the score with its actual 1–5 star rating. Books completed on the same day are hidden together. The script uses the existing content-hash checks and work deduplication, and prints aggregate results only.

Run against a private read-only snapshot containing reads and their cached embeddings.

```sh
cd engine
uv run python scripts/evaluate_historical_ratings.py /path/to/private-snapshot.json \
  --backend ollama --model qwen3-embedding:4b
```

The default `--policy v10` evaluates the current ranker. The
[local short-history rule](short-history-results.md) requires four to six
usable ratings after excluding the target, exact-word matching and all
four public reference files eligible on the target date. The usual
minimum history of 100 excludes this range. Use `--min-history 4` to
include shorter histories. The `short_local_history_in_range` count
checks range and resource availability before the direct-work exclusion.

Use `--policy v9` to omit that rule. V9 and v10 include
[short-history evidence](semantic-transfer-results.md) for FastEmbed
with `BAAI/bge-small-en-v1.5` and 6–24 distinct usable ratings. Select
`--policy v8` for the earlier policy. All three include the
v6 reader calibration, author and reader-interest features, and v7's calibrated
topic and author adjustments for exact local word matching. For that local
word path, v8 applies personal confidence only when at least 10 distinct usable
ratings remain after candidate exclusions. Semantic-interest and legacy policy
replays do not apply that confidence threshold. Use `--policy v7` to reproduce
the prior topic-calibration policy, `--policy v6` for its uncalibrated reader
interests, or `--policy v5` for the earlier base policy with its own reader
preferences.
The public rating reference and reader model are withheld through the
[September 19, 2017 dataset release](https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0).
They are eligible only for later target days. Reader history and reader
interests use strictly earlier-day reads, with all reads from a target day
hidden together. By default, both library indexes are withheld through their
December 26, 2026 build date. The report counts eligible targets under
`local_features.catalog_available_targets` and omits the index digests
when that count is zero. Availability alone does not mean a book matched.
Use `--retrospective-catalog` to test today's catalog on older decisions.
This sensitivity check may include subjects and lists added after the
reader finished a book. Use `--without-community-ratings` to omit the public
reference, reader model and library indexes even when enabled in the engine. The report records the
selected policy, resource digests, release cutoff, active local features and
split-level coverage. All policies use cached read embeddings and make no
embedding or scoring provider calls. They omit source weights, paid
predictions and later save and pass decisions. Here `earlier` means the
original formula before neighborhood scoring. For v4 and v5 on the same
exposed books, use the
[scoring outcomes comparison](reader-ranking.md#checking-outcomes-on-one-installation).

The replay splits distinct dated rated works chronologically at whole-day 60/20/20 boundaries. The first period supplies expanding-history calibration examples. The second selects the formula and linear or isotonic star calibration by mean absolute error. The final period reports star MAE/RMSE, Spearman correlation, graded NDCG@20 and AUC. A prior-history mean and median are reference predictors. The median can minimize star error while carrying no useful book ordering, so read error and ranking metrics together.

The `raw_ranking` section reports the uncalibrated scorer's Spearman correlation, graded NDCG@20, high-rating AUC and low-rating AUC (with the score direction reversed). **Fractional ratings matter.** The historical replay retains whole-star field names but counts 3½ stars and above as high, and positive ratings up to 2½ as low. Each primary AUC compares one group with the rest. A separate high-versus-low AUC excludes the middle range. The [impression comparison](reader-ranking.md#checking-outcomes-on-one-installation) uses a stricter four-star threshold.

The report also counts high ratings in the top 20 and low ratings in the bottom 20 and summarizes ascending score deciles. AUC is undefined when either class is absent. The top and bottom counts share tied slots. Deciles preserve input order for ties. Equal scores do not establish a preference between tied books. The legacy `validation` and `test` sections retain metrics on calibrated predictions for compatibility. A linear calibration can learn a negative slope, and isotonic calibration can create ties, so use `raw_ranking` for ordering quality.

The `coverage` section reports scored targets and, for each chronological split,
the counts and fractions with an exact public-reference match, a reader-model
adjustment, an Open Library work match, a reader-interest adjustment and
reader-interest evidence that used Open Library catalog data. A configured
resource can have low target coverage even when it is loaded successfully.

Replay assumes that each eventual rating was available on the book's read date. Imports and rating updates do not retain a reliable historical rating-availability timestamp, so this is a retrospective assumption, not a reconstruction of what the engine knew then. The held-out block is a synthetic group of books selected by the reader, not an actual recommendation slate. These diagnostics cannot establish live recommendation benefit or generalize to other readers.

On the 2026-09-22 private production snapshot, 1,773 distinct rated works passed date and vector validation; the usable split was 963 calibration examples, 355 validation books, and 355 later books. A 140-configuration similarity-kernel sweep selected 40 nearest rated books with positive cosine similarities raised to the eighth power by validation graded NDCG@20. The serving change adds 10 score points per star of difference between that neighbor-weighted rating and the reader's earlier average rating. It ramps the term up over the first 100 rated works. A 10-point strength was chosen from a small inspected grid to limit score movement while retaining an improvement in both validation and later-period metrics.

| Period | Formula | Star MAE ↓ | Star RMSE ↓ | Spearman ↑ | Graded NDCG@20 ↑ | 4–5-star AUC ↑ |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Validation | Previous production | 0.579 | 0.774 | 0.104 | 0.390 | 0.523 |
| Validation | Kernel adjustment | **0.575** | **0.771** | **0.108** | **0.488** | **0.528** |
| Later period | Previous production | 0.694 | 0.895 | 0.092 | 0.408 | 0.564 |
| Later period | Kernel adjustment | **0.688** | **0.889** | **0.110** | **0.455** | **0.581** |

Both formulas received their own linear score-to-star calibration fitted on earlier examples. On the later period, a paired book bootstrap gave a 95% interval of −0.0120 to −0.0001 stars for the MAE change and −0.0020 to +0.0362 for AUC. The AUC interval includes zero. The new formula lowered MAE in both halves of that later period and for books by previously seen and unseen authors. Error on 1–2-star books rose from 1.163 to 1.172 stars (53 books), while error on 4–5-star books fell from 1.061 to 1.038 (152 books); the aggregate gain favors highly rated books. Discrimination of 1–2-star books from the rest fell slightly (AUC 0.530 to 0.520), and the number of low-rated books in the bottom 20 fell from four to three. On a broader diagnostic pool of 863 active-status candidates with valid vectors, four of the previous top eight remained in the new top eight; this is a meaningful slate change, and the pool was not a reconstruction of every production eligibility rule.

The prior-history median still had lower later-period MAE (**0.687**) than either ranking formula, but no discriminating rank signal (AUC **0.500**). This is why the benchmark reports both rating error and ordering quality.

This is one installation's historical record. Its books were selected by the reader, and current cached embeddings may postdate some read dates. The later period had already been inspected during earlier research, and the kernel/strength grid involved many comparisons, so the result is exploratory rather than untouched confirmation. The book bootstrap ignores temporal dependence. The replay tests preference among read books, not candidate retrieval or benefit to other readers. No private titles, ratings, or embeddings are committed with this document.
