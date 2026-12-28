# Recommendation decision evidence

Each recommendation run keeps a bounded copy of the inputs needed to replay the
online personalization, impression-fatigue, optional LLM reranking, and
discovery-slate stages deterministically without network calls. It stores the full
candidate snapshot in the base pool and compact stage deltas for the ordered
personalized and final pools (including `fatigue_penalty` when applied);
the interaction events used by the learner (including `release_date` and
`first_publication_year` for publication-era learning); unacted visible-day
counts and active impression-fatigue parameters; safe LLM reranker configuration
and validated adjustments or rank nudges; the actual cached float32 vectors
passed to those stages; safe policy diagnostics; and the request time and
pagination/exploration parameters. It also keeps independent copies of served
cards and later first-party events and outcomes. These copies survive ordinary
source refresh cleanup, which may remove the mutable catalog candidate and its
older telemetry rows.

Each successful scoring job now writes an immutable batch containing the exact
rated-read rows and vectors passed to the scorer, the full read identity
projection used for exclusion, candidate-scoped `to_read_candidate_ids` and
`to_read_candidate_sources` (recording only which scored candidates in that batch
matched imported `to-read` shelves and which tracker providers supplied them,
without copying raw shelf titles, authors, or ISBNs), candidate scorer inputs and
vectors, runtime source hashes/dependency versions across 31 ranking and
evidence modules, and both the pre-boost `base_score` and post-shelf `score` and
explanations written by that job. A candidate row points to the batch that
produced its current materialized score. Serving evidence checks that pointer
against the stored score and book identity, and separately reports whether the
candidate's serving-time embedding document still matches the original scorer
input. A later description or genre edit can make inputs stale while the archived
batch still reproduces the historical score.

The current policy `rank-candidates-short-local-history-v10` adds a
[short local history rule](short-history-results.md) at four to six
ratings. Replay uses recorded availability of all four public reference
files, even when the books in that batch matched none of them. Disabling
the reference or losing a file keeps the v9 weights for this rule.
Use `--policy v10` to compare verified v10 scores with v9.

The earlier policy `rank-candidates-short-semantic-history-v9` uses
[additional title and author evidence](semantic-transfer-results.md)
only for FastEmbed with `BAAI/bge-small-en-v1.5` and 6–24 distinct
rated works. Replay uses the recorded embedding target and archived
evidence. The policy marker prevents this change from affecting older
batches. Use `--policy v9` to compare with v8 after verifying replay.

The earlier policy `rank-candidates-personal-confidence-v8` gives
[direct rating evidence](sparse-catalog-study.md) more weight when
the identity of a book is stronger than its description. Replay uses
the archived local exact-word flags, identity confidence, metadata and
distinct ratings left after excluding the candidate. With fewer than
ten ratings, a direct community work estimate or semantic scoring, the
weights are unchanged. Use `--policy v8` in the
[outcome comparison](outcome-analysis.md) to recompute v7 on the
same inputs after the archived v8 scores have been verified.

The earlier policy `rank-candidates-topic-calibration-v7` uses
[joint title and topic evidence](topic-transfer.md) with the local text
matcher. The version and the archived exact-word and semantic switches
determine whether to apply the rule. Replay recomputes it from the
archived reads, subjects and candidates. Use `--policy v7` to compare
with v6 on the same verified inputs. Semantic scoring remains unchanged.

The earlier policy `rank-candidates-reader-model-v6` retains the v5
fields described below. A calibrated work estimate preserves its previous
`v5_points`. An interest adjustment records its points, explanation category,
catalog contribution and any inferred subject evidence. The policy identifies
the contributing model and catalog files by SHA-256. Separately,
`reference_availability` records whether the reference was enabled and the
checksums of the files loaded for that pass. A loaded file can contribute
no points, for example when a history has too few matches. Older archives
without that field leave availability unknown. Replay takes the actual
adjustments from the verified archive and needs no live lookup or provider
call. The [outcome comparison](outcome-analysis.md) with `--policy v6`
restores the v5 points, drops the extra interest adjustment and reapplies
v5 subject handling. It compares the same served, labeled books, so it
cannot measure the value of books that were never shown.

The base scoring policy `rank-candidates-rating-preferences-v5` records verified
read subjects in `catalog_subjects`, the `exact_word_similarity` and
`semantic_interests` switches and the candidate's verified `catalog_rating`
projection when available. Missing switches default to off during replay. A matched
candidate also carries the `book_reference` match type and point adjustment.
The policy records `book_reference_sha256` when a reference contributed.
Replay uses those saved adjustments and recomputes personal features from the
archived reads. A changed or disabled reference cannot alter the replay. V1
through v4 scoring batches retain the earlier vector and identity behavior.
The [offline comparison](reader-ranking.md#checking-outcomes-on-one-installation)
checks v4 and v5 against the same subsequent ratings or save and pass decisions.
It requires a verified v5 batch and a matching exposure.

Serving remains a separate policy. Archive loaders support schema v1, v2
full-pool snapshots and compact stage deltas. The archived `policy_version`
selects the applicable personalization rounding and explanation rules.
Composite policy v4 introduced post-clamp rounding and identifies LLM reductions as caveats.
Composite policy v5 added visible days from a linked listing hidden as
a duplicate. The current policy,
`rating-kernel-recency-era-confidence-interaction-installation-slate-v6`,
also requires a current embedding input for each candidate and feedback
vector used in a live run. Earlier runs sometimes used an older vector
from the same model after a text edit. Replay uses the exact vector set,
bytes and visible-day counts the run captured. It does not fill in a
missing vector from the current cache or drop one used by an older policy.
Scores without a valid complete batch link remain `unknown`, `incomplete`, or
`partial`. A serving run is complete when its own online stages are replayable,
regardless of older unlinked base scores. Runtime source hashes identify
installed pipeline files when no deployment build ID is available. Keep a
build artifact for exact reproduction.

Evidence is local to the profile database and may contain book descriptions,
interaction history, and actual vector bytes. It does not copy unscored Goodreads
shelf contents, session IDs, API keys, bearer tokens, URL paths/queries/fragments
or userinfo on LLM endpoints (persisting only scheme/host/port origin), or
general settings. Capture is bounded to 5,000 rows in
each candidate pool, 5,000 interaction events, 6,000 vectors, 8,192 dimensions
per vector, 32 MiB of vector bytes, and 8 MiB of serialized evidence per run.
Served exposures, archived events, and outcomes have per-run caps of 5,000,
2,000, and 2,000 rows. A scoring batch is capped at 10,000 history rows, 5,000
candidate inputs/outputs, 15,000 vectors, 8,192 dimensions per vector, 64 MiB of
vector bytes, and 16 MiB of serialized evidence. Both serving and scoring
evidence share a profile-wide 2 GiB logical budget that includes payloads,
deduplicated vector bytes, reference rows, explanation-read lineage links,
exposure/event/outcome data, and scoring-batch read links. Replay-evidence watermark rotation is conservatively
off by default (`AFTERWORD_EVIDENCE_ROTATION_ENABLED=false`) and decoupled from
scheduled operational/telemetry retention (`AFTERWORD_RETENTION_ENABLED=false`);
either can be opted into globally via environment variables or per profile in
Settings -> Backup & recovery. When evidence rotation is enabled and a new
capture sees usage cross the 80 percent high watermark of that 2 GiB quota,
Bookward rotates unreferenced scoring batches and the oldest unattributed
run-linked evidence down to 65 percent of quota. Runs with attributed outcomes
(`recommendation_outcomes` or `recommendation_evidence_outcomes`) or
non-`visible` user events (`recommendation_evidence_events`), active
`candidates.score_batch_id` batches, retained or attributed run score-batch
links (`recommendation_run_evidence_scoring_batches`), `recommendation_events`,
and `feedback` are never evicted by rotation or scheduled telemetry pruning.
When evidence rotation is off, or if protected attributed evidence alone fills
the 2 GiB budget, scoring writes its score outputs and a small `incomplete`
batch marker when possible; the normal recommendation request still serves and
marks its run snapshot incomplete only when that snapshot cannot fit. SQLite
page, index, and WAL overhead is outside this approximate logical-payload
budget.

Old scoring batches are compressed automatically on every install. Once 20
batches that no candidate or run refers to have accumulated (the newest 20 always
stay as they are), the background scheduler stores them as one LZMA archive and
deletes the separate rows, one group per poll. Nothing is lost:
`load_scoring_batch` returns an archived batch unchanged, erasure reaches inside
archives (an archive holding an erased book or read is removed; its other batches
are restored and compressed again later), their vectors are kept, and the budget
counts an archive at its compressed size. Retention and rotation delete archives,
oldest first, only when enabled. A database too old for incremental vacuum is
compacted once, in the background, after the backlog has been converted.

An intentional deletion must remove every archived copy that contains the
deleted identity. Run snapshots keep normalized links to every referenced
scoring batch so purging a batch also removes those run payloads, rather than
leaving stale score-lineage claims. Before deleting one candidate, call
`purge_recommendation_evidence(connection, candidate_ids=[...])` in the same
profile transaction; this removes every serving run and scoring batch that
contains that candidate, including shared pool/input text and vectors, clears
current score pointers for other candidates in those batches, and removes
ordinary feedback/events for the deleted candidate. Before deleting individual
read-history rows, pass their IDs as `read_ids=[...]`; each scoring batch that
copied any selected read is removed as a unit, including its candidate score
links and read/candidate vectors. Passing `read_ids=[...]` also removes scoring
batches indexed by those IDs, pre-promotion scoring batches that recorded a
Goodreads `to-read` boost for those read identities, serving runs linked to
those batches, and first-party read event/outcome copies keyed to the selected
ID while letting unrelated candidates' `recommendation_events.run_id` detach to
`NULL`. When shelf items are removed during shelf re-import or deleted without
being read, pass `shelf_items=[...]` to `purge_recommendation_evidence` in the
same transaction; this removes every tainted scoring batch, run replay snapshot
(`recommendation_run_evidence`), and shelf-boosted exposure snapshot
(`recommendation_evidence_exposures`), clears stale shelf-boost explanations on
matched live candidates, and schedules a background rescoring pass while
preserving served `recommendation_runs`, impressions, outcomes, first-party
`recommendation_events`, and user feedback rows. Shelf rows removed because a
book transitioned into `reads` (`import_csv`, `import_goodreads_rss`, and
`_apply_goodreads_shelves`) intentionally retain prior batches and runs so
`attribute_read_outcomes` and base-score provenance stay intact while the book
remains in `reads`. This is a
targeted cleanup helper, not a complete library-history privacy reset: legacy
or unlinked serving snapshots and materialized scores/explanations may still
reflect that history. A library or profile history reset must
call `purge_recommendation_evidence(connection, clear_all_evidence=True)` before
deleting live history; this clears all run snapshots, scorer batches, archived
events/outcomes/exposures, and live `recommendation_events` while preserving
user `feedback` (`save`/`reject`) curation rows. These helpers only purge
evidence; the route remains responsible for deleting the live source rows (and
explicitly deleting `feedback` alongside resetting `candidates.status` if
shortlist/dismissed curation is also being cleared) in the same transaction. A
read/history reset must also clear
or recompute materialized candidate scores and explanation strings derived
from the deleted reads before those candidates are served again; purging the
archive alone does not remove those live derived values. The current app exposes profile history reset via `POST /auth/account/reset-history`
(under **Account → Reset reading history**), which quiesces active connections
and advances `RESTORE_EPOCH_KEY` to fence concurrent workers, calls
`purge_recommendation_evidence(connection, clear_all_evidence=True)`, deletes
`feedback`, read/shelf/embedding/association history, and Goodreads RSS polling
settings (`goodreads_rss_url` and `goodreads_rss_last_*`), zeroes materialized
candidate scores and explanations while keeping `saved`/`imported` Shortlist
candidates and `librarr_imports` records, queues a fresh `score` job, and
preserves the profile's backup snapshots as restore points. It still has no per-candidate delete endpoint. Deleting an
account via `DELETE /auth/account` or `DELETE /admin/accounts/{account_id}`
removes the profile database, its decision evidence, and its per-profile backup
snapshots, scrubs the erased account from retained `auth-registry/` snapshots,
and writes a durable tombstone marker so restarts never recreate deleted profile
files; disabled profiles also have expired snapshots pruned on the scheduled
backup window.

Routine source refresh is not an intentional privacy deletion and leaves the
run-linked evidence in place. This distinction keeps audit history available
through catalog churn while preserving an explicit purge path for user-directed
deletion.
## Optional exploration

Exploration is off by default. When enabled with a positive probability,
it leaves the first eight ranked recommendations in place by default.
Operators can change that number with `EXPLORATION_STABLE_TOP_K` in
Compose or `AFTERWORD_EXPLORATION_STABLE_TOP_K` in the standalone engine.
Zero makes the whole list eligible for shuffling.

Replay and the production audit use the number recorded for that run.
When an older record omits the number, both assume the original standalone
default of four. A custom value missing from an old record cannot be recovered.
