# Reader model study

This plan separates the next set of ranking changes from the v5 evaluations in
[Reader ranking](reader-ranking.md). The comparator is Bookward at
`dd6249ae` with the community reference enabled. Keep the embeddings fixed
within every comparison. No personal Bookward account supplies training
examples or model-selection labels.

## Reader partitions and evidence

* Fit the collaborative reference only on the existing Goodbooks training
  users. Fit a second-stage ranker on separate Goodbooks development readers.
  Do not use item averages, popularity, rank in file, catalog ID, or future
  labels as features. Public lists can describe joint interest in two books.
  They do not establish satisfaction.
* Choose features and thresholds on development and validation partitions.
  Reuse the v5 test readers only for regression checks. For a fresh
  Goodbooks test, start with the v5 test partition. Remove the union of all
  four history-length studies, the following 2,000 readers in the shuffled
  audit and the following 1,200 in confirmation. This leaves 2,332 eligible
  histories of 25 ratings with 24 subsequent distinct works in file order.
  Use 96 unjudged alternatives. The order is approximate.
* Independently test on Amazon Reviews 2023 Books and Kindle Store. Exclude
  anyone with 49 or more events in **either** unfiltered category or the
  filtered Books release. Assign readers eligible for both to Kindle only.
  Split by the same reader hash as v5. Never train the bundled model on
  Amazon records. Use pre-2020 histories and inventory, ten prior reviews
  and up to eight later reviews from that inventory. Require all eight for
  the main comparison. Use 32 unjudged alternatives drawn by prior review
  frequency. Keep later reviews, including low ratings, out of selection
  features. Resolve duplicate editions and exclude earlier reads before
  sampling. Freeze the model before opening test scores.
* Evaluate optional prompts using a local model and public books, with
  the same history and candidates across arms. Treat this as an exploratory
  test of prompts, separate from evidence about any hosted model. Compare
  all selected cases including abstentions and failures.

## Decisions

The primary measure is the number of held-out four- or five-star books
among the first eight recommendations in a mixed pool. Report low ratings
(one or two stars) in the same positions, results for authors absent from
history, and discrimination among judged books only. A book without an
observed rating is never labeled a dislike. Resample whole readers for
paired 95% intervals. Inspect results by catalog and history. Do not pool
multiple runs on the same readers as independent observations.

A new default learned scorer should improve the primary measure in
validation. Require fresh confirmation of that gain, and investigate any
increase in low-rated books or loss of judged discrimination before
adoption. Leave unsupported changes experimental. Report any selection
that happens after looking at test results as exploratory and use new
evidence for confirmation. No offline comparison establishes that a reader
will finish or enjoy a particular recommendation. For that question use
[separate prospective outcomes](outcome-analysis.md).
