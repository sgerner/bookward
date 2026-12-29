# Public ranking regression panel

[Run the comparison](../../docs/contributing-ranking.md) from the repository root.
The 491 KiB compressed fixture ships in Git. No accounts, services, GPU or
model downloads are needed after installing the engine dependencies.

## Contents and limitations

`goodbooks.json.gz` contains one UTF-8 JSON object with two keys.

* `catalog` maps release book keys to title, primary author, selected tags
  and an empty description. There are no review texts or reader IDs.
* `readers` contains 384 public rating samples. Each has an ordered
  `history` of [book key, stars] pairs, an ordered `pool` of 120 distinct
  book keys and a separate `ratings` map of 24 target keys to stars.
  The other 96 are unjudged. Only history stars reach the ranker.

These are reused Goodbooks **validation** readers. The existing reader
hash partition separates them from fitting on training and development
readers. Within validation we take readers with at least 49 release rows,
sort by reader hash, split round-robin across lengths 5, 25 and 100, then
take the first 128 eligible readers per length after work deduplication.
Each pool includes the next 24 works in release order plus titles sampled
by frequency from targets in that length's eligible cohort. A deterministic
book hash sets the initial order. Books can recur across readers.
There are no trustworthy read dates. The data favors popular titles and
active raters. A five-rating prefix simulates limited information about an
active reader. It cannot establish performance on actual newcomers.

This public panel is for regression checks. Never train on it, optimize a
threshold against it or describe it as fresh confirmation. No Bookward
account contributed data. Keep private exports out of Git.

## Rebuild from the pinned release

From the repository root in Bash, after installing the locked engine
dependencies, use a new directory outside the checkout. The loader checks
each CSV against [its SHA-256 pin](../../engine/scripts/goodbooks_data.py).
The original CSVs total about 89 MiB.

```bash
D=$(mktemp -d)
for file in books ratings book_tags tags; do
  curl --fail --location --output "$D/$file.csv" \
    "https://raw.githubusercontent.com/zygmuntz/goodbooks-10k/v1.0/$file.csv" || exit 1
done
uv run --project engine --locked python engine/scripts/build_ranking_fixture.py \
  "$D" "$D/rebuilt.json.gz"
cmp <(gzip -dc "$D/rebuilt.json.gz") <(gzip -dc benchmarks/ranking/goodbooks.json.gz)
```

Compare uncompressed bytes because gzip headers and compression libraries
can vary. The benchmark checks SHA-256
`5c9a1e11286efc386ba07a2127478f7e42df3d701a2015fdd135ca3172a5be5f`.
Propose any fixture change in a separate PR with a new version, digest,
sampling rationale and before/after coverage. Preserve the old revision
for reproduction.

## Attribution and reuse

The fixture is adapted from [Goodbooks-10k v1.0](https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0)
by Zygmunt Zając. Bookward selected and regrouped ratings, omitted reader
identifiers, normalized metadata and constructed candidate pools as
described above. The [original data](https://github.com/zygmuntz/goodbooks-10k/blob/master/LICENSE)
and this data adaptation are licensed under
[Creative Commons Attribution-ShareAlike 4.0 International](https://creativecommons.org/licenses/by-sa/4.0/).
Retain attribution, indicate changes and share adaptations under the same
license. No endorsement is implied. See the [separate notices for the four
bundled reference files](../../engine/afterword_engine/reference/NOTICE.md).
