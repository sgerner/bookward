# Shortlist and read history

Bookward is for book discovery. A recommendation can be shortlisted, passed on, or set aside for later. The shortlist has no reading-progress shelves or status filters.

Use **Mark Read** on a shortlisted book — or import completed reads via a supported reading-tracker CSV/TSV export or Goodreads RSS — to add it to the account's read history, with an optional rating up to five stars. Any matching `saved` or `imported` edition leaves the shortlist and transitions to `read`, appearing under **Read** in history.

A successful Librarr download or waitlist handoff keeps an unread book on the shortlist as `imported` (with the **Added to Librarr** badge) until you mark it Read or remove it. Shortlisted `imported` cards hide duplicate waitlist prompts while keeping **Find in Librarr** (when Librarr is connected, so you can grab another format or replacement file), **Mark Read**, and **Remove** (which returns eligible books to Discover—or holds books from paused sources, excluded source genres, or unaccepted catalog checks in dormant `new` status until eligible again—as a neutral `restore` decision with **Undo** support, leaving completed Librarr format handoffs intact and without adding a false read).

Bookward checks each download it sent to Librarr every few minutes. If Librarr reports a failure, or the book has not arrived after 24 hours, the shortlist shows the reason and a **Search again** button, and lists the book first (except in **Custom** order, which stays as you arranged it). A successful re-send, or a late arrival, clears the notice; a re-send that Librarr rejects shows its error and keeps it. Checking stops and the notice goes away 14 days after the book was sent. A download with no torrent hash or Librarr job ID (AudioBookBay, for example) is matched by title, and is never reported as not arrived when nothing in Librarr matches it. The book keeps its `imported` status throughout, so a failed download does not count against your taste. Waitlist handoffs, and downloads sent before this feature was added, are not checked.

The v22 SQLite migration removes the obsolete `reading_progress` table and its Up next, Reading, and Finished records. Read history is stored separately in `reads` and remains intact.

The v30 SQLite migration adds `additional_authors` (defaulting to `''`) to `reads` and `goodreads_shelf_items` with no historical backfill. Existing installations populate normalized secondary co-authors and imported Open Library `/works/OL...W` work IDs across supported CSV and TSV tracker exports only after re-importing the library export (previously stored SQLite rows are not migrated automatically, and Goodreads RSS feeds expose only the primary author). Candidate records do not store a separate `additional_authors` column, so structured secondary-author matching is asymmetric: reads and shelf items with `additional_authors` match secondary-author candidates, while single-author reads match co-authored candidates only when `candidates.author` lists the contributor inline or the rows share a valid ISBN or verified work ID. Partial contributor overlap requires an exact/genre-edition title match (so `"Dune"` by Frank Herbert matches `"Dune"` by Frank Herbert & Brian Herbert, while heuristic omitted-subtitle matching requires the full normalized contributor set to match so subtitled co-authored adaptations do not match solo-author works).

When a reimport or merge changes a book’s contributors, Bookward checks the saved catalog matches against the updated author list. A work and an ISBN can have different catalog evidence. A corrected coauthor can invalidate the description or subjects while leaving the edition and its library classification intact. For older work IDs without saved catalog authors, Bookward keeps the ID if the original primary author still matches. A lookup already in progress cannot write results for the old contributors over the correction.

SQLite upgrades 79–81 add quote tags and author or series notes, individual book copies, and Open Library setting places and periods. Existing books start with empty setting facets. Bookward fills them when an ordinary scan or enrichment request returns that information. The upgrade makes no extra requests, so books with complete metadata may keep empty facets.

## Shortlist API

List shortlisted recommendations (including both `saved` and Librarr-`imported` books) with a bearer token from Settings → API access:

```bash
curl 'https://your-bookward-host.example/api/v1/recommendations?status=saved' \
  -H 'Authorization: Bearer bkw_…'
```

Pass `status=imported` to return only Librarr-acquired shortlist books:

```bash
curl 'https://your-bookward-host.example/api/v1/recommendations?status=imported' \
  -H 'Authorization: Bearer bkw_…'
```

Use `POST /api/v1/recommendations/{id}/feedback` with `{"action":"save"}` to shortlist a recommendation, or `{"action":"restore"}` (followed optionally by `POST /api/v1/recommendations/{id}/undo`) to remove a `saved` or `imported` book from the shortlist and return it to Discover. The separate reading-list and reading-progress endpoints have been removed.

## Read history API and shown-score attribution

`GET /api/reading-history` and `GET /api/v1/reading-history` return the account's read entries with `rank_score` set to the score shown when Bookward last recommended the work before completion, or `null` when Bookward had not previously recommended it. Shown-score attribution shares the same indexed preceding-impression lookup (`idx_recommendation_impressions_effective_time`) and timing rules as `learning.py` outcome attribution:

- **Completion cutoff (`read_at`)**: Timestamped `read_at` values require `recommendation_impressions.presented_at < read_at` in UTC microseconds. Date-only completions (`YYYY-MM-DD` or `YYYY/MM/DD`) use `00:00:00Z` on that UTC date as the cutoff, strictly excluding same-day and post-read impressions because a day-precision import cannot establish that a same-day impression preceded finishing the book. Historical and synced tracker sources (`manual_history`, `goodreads_csv`, `goodreads_rss`, `storygraph_csv`, `bookwyrm_csv`, `calibre_csv`, `openlibrary_csv`, `openreads_csv`, `librarything_tsv`) without a valid `read_at`—as well as Discover cards explicitly triaged via **Already read** (`historical=true`)—never fall back to `created_at` (import/triage time) and return `rank_score: null` even if later impressions exist. Live non-historical reads (`manual`) fall back to `created_at` when `read_at` is omitted.
- **Visibility semantics (`presented_at` eligibility, `COALESCE(visible_at, presented_at)` recency)**: Viewport `visible_at` is optional for eligibility—an impression qualifies whenever `presented_at` strictly precedes the completion cutoff, preserving shown scores for `/api/v1/recommendations` callers, untracked viewports, and batched viewport `visible` events flushed at or after completion (`presented_at < cutoff <= visible_at`), while impressions served at or after completion (`presented_at >= cutoff`) are excluded even under clock-skewed `visible_at < cutoff`. Among eligible preceding impressions across matching catalog editions (matched asymmetrically via `ReadIdentityIndex`, verified `read_metadata` work IDs, and non-quarantined `candidate_quality` identities), Bookward selects the newest effective UTC microsecond exposure `COALESCE(visible_at, presented_at)` (falling back to `presented_at` when `visible_at` is `NULL`, blank, or malformed) and breaks exact microsecond ties by `recommendation_impressions.id DESC`.
