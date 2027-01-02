import type { SubmitFunction } from "$app/forms";
import type { BackupStatus } from "#lib/backup-status.js";
import type { BookFormat } from "#lib/book-format.js";
import type { BookLoan } from "#lib/book-loans.js";
import type {
  CopyCondition,
  DispositionStatus,
  InventoryStatus,
} from "#lib/shelf-acquisition.js";
import type { BookAward } from "#lib/book-awards.js";
import type { BookCompanionLink } from "#lib/book-companion-links.js";
import type { BookComponent } from "#lib/book-components.js";
import type { BookCopy } from "#lib/book-copies.js";
import type { BookMood, BookPace } from "#lib/mood-pace.js";
import type { ReviewDimensions } from "#lib/review-dimensions.js";
import type { ExternalLinkTemplate } from "#lib/external-links.js";
import type { SavedFilterPreset } from "#lib/filter-presets.js";
import type { ReadingGoalsMap } from "#lib/reading-goals.js";
import type {
  ChallengeShortlistOption,
  ReadingChallenge,
} from "#lib/reading-challenges.js";
import type { FollowedAuthor, MutedAuthor } from "#lib/muted-authors.js";
import type { MutedGenre } from "#lib/muted-genres.js";
import type {
  ContentWarningMode,
  ContentWarningTerm,
} from "#lib/content-warnings.js";
import type { UndoFollowedAuthor } from "#lib/notification-channels.js";
import type { MutedSeries } from "#lib/muted-series.js";
import type {
  CatalogAuditStatus,
  CatalogQuality,
} from "#lib/catalog-quality.js";
import type {
  BookStatusDelta,
  CandidateEligibilityPatch,
  ReadHistoryDelta,
  SourceToggleDelta,
} from "#lib/page-state.js";
import type { OptimisticChange } from "#lib/reader-form-actions.js";
import type { PageServerData } from "../../../routes/$types.js";

export type OptimisticContext = {
  action: URL;
  submitter: HTMLElement | null;
};

export type ReaderPageData = PageServerData;
export type PageBook = ReaderPageData["books"][number];
export type PageSource = ReaderPageData["sources"][number];
export type PageHistoryItem = ReaderPageData["history"][number];
export type PageProfile = Omit<
  ReaderPageData["profile"],
  | "default_source_id"
  | "muted_authors"
  | "followed_authors"
  | "muted_series"
  | "muted_genres"
  | "content_warning_terms"
  | "content_warning_mode"
  | "snooze_months"
  | "external_link_templates"
  | "saved_filter_presets"
  | "reading_goals"
  | "feed_tokens"
  | "llm_scoring"
> & {
  default_source_id?: number | null;
  muted_authors?: MutedAuthor[];
  followed_authors?: FollowedAuthor[];
  muted_series?: MutedSeries[];
  muted_genres?: MutedGenre[];
  content_warning_terms?: ContentWarningTerm[];
  content_warning_mode?: ContentWarningMode;
  snooze_months?: number;
  external_link_templates?: ExternalLinkTemplate[];
  saved_filter_presets?: SavedFilterPreset[];
  reading_goals?: ReadingGoalsMap;
  feed_tokens?: FeedTokenEntry[];
  llm_scoring?: ReaderPageData["profile"]["llm_scoring"];
  embedding_last_status?: string;
  embedding_last_attempt_at?: string;
  embedding_last_success_at?: string;
  embedding_last_error?: string;
  embedding_failure_count?: number;
  embedding_next_retry_at?: string;
  embedding_last_failed_job_kind?: string;
  librarr_delivery_last_status?: string;
  librarr_delivery_last_attempt_at?: string;
  librarr_delivery_last_success_at?: string;
  librarr_delivery_last_error?: string;
  librarr_delivery_failure_count?: number;
  librarr_delivery_next_retry_at?: string;
};
export type PageBackupStatus = BackupStatus;
export type ApiTokenEntry = PageProfile["api_tokens"][number];
export type FeedTokenEntry = {
  id: number;
  name: string;
  token_prefix: string;
  expires_at?: string | null;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
};

export type ActionDeltaPayload = {
  books?: BookStatusDelta[];
  shortlistPositions?: Array<{ id: number; shortlist_position: number | null }>;
  read?: ReadHistoryDelta;
  sourceUpsert?: PageSource;
  sourceUpserts?: PageSource[];
  sourcePatch?: Partial<PageSource> & { id: number };
  sourceToggle?: SourceToggleDelta;
  sourceToggles?: SourceToggleDelta[];
  candidateEligibility?: CandidateEligibilityPatch[];
  apiTokenAdded?: ApiTokenEntry;
  apiTokenRevokedId?: number;
  feedTokenAdded?: FeedTokenEntry;
  feedTokenRevokedId?: number;
  profile?: Partial<PageProfile>;
  backupStatus?: Partial<PageBackupStatus>;
  catalogQuality?: CatalogQuality;
  catalogAuditPatch?: Partial<CatalogAuditStatus>;
  readingChallenges?: ReadingChallenge[];
  challengeShortlistBooks?: ChallengeShortlistOption[];
};

export type ActionResponseData = {
  message?: string;
  delta?: ActionDeltaPayload;
  reloadWorkspace?: boolean;
  job_id?: string;
  job_ids?: string[] | Record<string, string | null>;
  source_id?: number;
  pending?: boolean;
};

export type MediaType = "ebook" | "audiobook";

export type RatingPick = {
  key: string;
  title: string;
  author: string;
  reason?: string;
  genres: string[];
  matched_content_warnings: string[];
};

export type FormState =
  | {
      message?: string;
      error?: boolean;
      pending?: boolean;
      job_id?: string;
      job_ids?: string[];
      source_id?: number;
      status?: string;
      token?: string;
      feedToken?: string;
      id?: number;
      undo_id?: number;
      undo_decisions?: Array<{ id: number; decision_id: number }>;
      undo_muted_author?: MutedAuthor;
      undo_followed_author?: UndoFollowedAuthor;
      undo_muted_series?: MutedSeries;
      undo_muted_genre?: MutedGenre;
      undo_label?: string;
      editSource?: {
        id: number;
        label: string;
        url: string;
      };
      sourcePreview?: {
        id: number;
        url: string;
        count: number;
        rawCount: number;
        untaggedCount?: number;
        includeGenres: string;
        excludeGenres: string;
        sample?: Array<{
          title: string;
          author: string;
        }>;
      };
      zeroMatchConfirm?: {
        id: number;
        url: string;
        rawCount: number;
        includeGenres: string;
        excludeGenres: string;
      };
      sourceZeroMatchConfirm?: {
        label: string;
        url: string;
        lifecycle: "permanent" | "one_time";
        includeGenres: string;
        excludeGenres: string;
        rawCount: number;
      };
      editZeroMatchConfirm?: {
        id: number;
        rawCount: number;
      };
      opmlImport?: {
        imported: number;
        importedPaused?: number;
        reactivated?: number;
        duplicates: number;
        skipped: number;
        skipReasons: Array<{ url: string; reason: string }>;
      };
      bulkSourceToggle?: {
        enabled: boolean;
        updatedCount: number;
      };
      ratingPicks?: RatingPick[];
      ratingListImport?: { id: number; name: string; imported: number };
      ratingPicksError?: boolean;
      pastedSourcePreview?: {
        sourceId?: number;
        matched: number;
        totalLines: number;
        skipped: number;
        items: Array<{
          title: string;
          author: string;
          isbn?: string;
        }>;
        truncatedItems?: number;
        skipReasons: Array<{
          line: number;
          text: string;
          reason: string;
        }>;
        truncatedSkips?: boolean;
      };
      pastedSourcePreviewSourceId?: number;
      pastedSourceImport?: {
        id: number;
        name: string;
        imported: number;
        skipped?: number;
        skipReasons?: Array<{
          line: number;
          text: string;
          reason: string;
        }>;
      };
      pastedSourceAppend?: {
        id: number;
        name: string;
        added: number;
        duplicates: number;
        total: number;
        skipped: number;
        skipReasons: Array<{
          line: number;
          text: string;
          reason: string;
        }>;
      };
      pastedSourceAppendErrorId?: number;
      externalLinkFormError?: string;
      externalLinkLabel?: string;
      externalLinkUrl?: string;
      bookSearch?: {
        query: string;
        results: CatalogSearchResult[];
      };
      bookCheck?: BookCheckResult;
      csvPreview?: {
        source: string;
        provider: string;
        needsColumnMapping?: boolean;
        detectedHeaders?: string[];
        sampleColumns?: Array<{
          header: string;
          samples: string[];
          suggestedField: string;
        }>;
        suggestedColumnMap?: Record<string, string>;
        appliedColumnMap?: Record<string, string>;
        totalRows: number;
        readyToImport: number;
        matchedExisting?: number;
        matchedById?: number;
        newBooks?: number;
        shelves: Record<string, number>;
        shelfItems: number;
        activeLoans?: number;
        activeHolds?: number;
        collections?: {
          shortlist: number;
          decisions: number;
          challenges: number;
          lists: number;
          book_relationships: number;
          book_components: number;
          custom_field_definitions: number;
          quotes: number;
          completions: number;
          awards: number;
          companion_links: number;
        };
        duplicatesMerged: number;
        skipped: number;
        invalidRatings: number;
        importableInvalidRatings: number;
        uniqueTags?: number;
        taggedBooks?: number;
        items: Array<{
          title: string;
          author: string;
          rating?: number | null;
          readAt?: string | null;
          isbn?: string;
          tags?: string[];
          moods?: BookMood[];
          pace?: BookPace | null;
        }>;
        truncatedItems?: boolean;
        skipReasons: Array<{
          rowNumber: number;
          title: string;
          reason: string;
          rawValue?: string;
        }>;
        truncatedSkips?: boolean;
        invalidRatingRows: Array<{
          rowNumber: number;
          title: string;
          reason: string;
          rawValue?: string;
        }>;
        truncatedInvalidRatings?: boolean;
        duplicateRows: Array<{
          rowNumber: number;
          title: string;
          reason: string;
          rawValue?: string;
        }>;
        truncatedDuplicates?: boolean;
      };
      csvImport?: {
        imported: number;
        source: string;
        provider: string;
        totalRows: number;
        shelves: Record<string, number>;
        shelfItems: number;
        activeLoans?: number;
        activeHolds?: number;
        collections?: {
          shortlist: number;
          decisions: number;
          challenges: number;
          lists: number;
          book_relationships: number;
          book_components: number;
          custom_field_definitions: number;
          quotes: number;
          completions: number;
          awards: number;
          companion_links: number;
        };
        duplicatesMerged: number;
        skipped: number;
        invalidRatings: number;
        uniqueTags?: number;
        taggedBooks?: number;
        skipReasons: Array<{
          rowNumber: number;
          title: string;
          reason: string;
          rawValue?: string;
        }>;
        truncatedSkips?: boolean;
        invalidRatingRows: Array<{
          rowNumber: number;
          title: string;
          reason: string;
          rawValue?: string;
        }>;
        truncatedInvalidRatings?: boolean;
        duplicateRows: Array<{
          rowNumber: number;
          title: string;
          reason: string;
          rawValue?: string;
        }>;
        truncatedDuplicates?: boolean;
      };
    }
  | null
  | undefined;

export type LibraryStatus =
  | "read"
  | "currently-reading"
  | "did-not-finish"
  | "dnf"
  | "to-read"
  | "saved"
  | "imported"
  | "maybe_later"
  | "rejected";

export type CatalogSearchResult = {
  title: string;
  author: string;
  description: string;
  cover_url: string;
  genres: string[];
  release_date: string | null;
  date_kind?: string;
  publish_year: number | null;
  isbn13: string;
  isbn10: string;
  provider: string;
  provider_id: string;
  openlibrary_work_id?: string;
  library_status?: LibraryStatus | null;
  library_rating?: number | null;
  candidate_id?: number | null;
};

export type InitialBookCheckSearch = {
  query: string;
  results: CatalogSearchResult[];
  attempted: boolean;
  error: string | null;
};

export type BookCheckResult = {
  candidate_id: number;
  matched_candidate_id?: number | null;
  candidate_status?: string;
  title: string;
  author: string;
  description: string;
  cover_url: string;
  genres: string[];
  release_date?: string | null;
  date_kind?: string;
  isbn13?: string;
  isbn10?: string;
  score: number | null;
  verdict: string;
  explanation: string[];
  has_reads: boolean;
  library_status?: LibraryStatus | null;
  library_rating?: number | null;
};

export type ReadCompletion = {
  id: number;
  read_id: number;
  read_at: string | null;
  rating: number | null;
  review: string;
  source: string;
  created_at: string;
  book_format?: BookFormat | null;
  narrator?: string | null;
  audio_minutes?: number | null;
  review_dimensions?: ReviewDimensions | null;
};

export type BookQuoteLocationType = "page" | "chapter" | "percent";
export type BookQuoteReviewState = "active" | "mastered" | "archived";
export type BookQuoteReviewStateFilter =
  | ""
  | "all"
  | BookQuoteReviewState
  | "retired";
export type BookQuoteReviewAction =
  | "soon"
  | "later"
  | "someday"
  | "master"
  | "archive";

export type BookQuote = {
  id: number;
  read_id: number;
  quote_text: string;
  location_type: BookQuoteLocationType | null;
  location_value: string | null;
  note: string;
  tags?: string[];
  created_at: string;
  updated_at: string;
  last_surfaced_at?: string | null;
  review_state?: BookQuoteReviewState;
  review_interval_days?: number;
  review_count?: number;
  next_review_at?: string | null;
  last_reviewed_at?: string | null;
};

export type QuoteThemeTagCount = {
  tag: string;
  count: number;
};

export type BookQuoteSearchResult = BookQuote & {
  book_title: string;
  book_author: string;
};

export type QuoteImportSource =
  | "kindle_clippings"
  | "readwise_csv"
  | "kobo_sqlite"
  | "kobo_text"
  | "kobo_json"
  | "apple_books_sqlite"
  | "koreader_json"
  | "koreader_markdown";

export type QuoteImportUnmatchedBook = {
  title: string;
  author: string;
  quote_count: number;
};

export type QuoteImportPreviewItem = {
  read_id: number;
  book_title: string;
  book_author: string;
  quote_text: string;
  location_type: BookQuoteLocationType | null;
  location_value: string | null;
  note: string;
  tags?: string[];
  action: "import" | "merge_note" | "duplicate";
};

export type QuoteImportPreviewResponse = {
  source: QuoteImportSource;
  total_entries: number;
  matched_books: number;
  ready_to_import: number;
  duplicates: number;
  notes_merged: number;
  skipped_bookmarks: number;
  skipped_invalid: number;
  unmatched_quotes: number;
  unmatched_books: QuoteImportUnmatchedBook[];
  truncated_unmatched_books: number;
  items: QuoteImportPreviewItem[];
  truncated_items: number;
};

export type QuoteImportCommitResponse = {
  source: QuoteImportSource;
  total_entries: number;
  matched_books: number;
  imported: number;
  notes_merged: number;
  duplicates: number;
  skipped_bookmarks: number;
  skipped_invalid: number;
  unmatched_quotes: number;
  unmatched_books: QuoteImportUnmatchedBook[];
  truncated_unmatched_books: number;
  updated_read_ids: number[];
};

export type ReadingHistoryItem = {
  id: number;
  title: string;
  author: string;
  additional_authors?: string;
  isbn?: string | null;
  rating: number | null;
  read_at: string | null;
  source: string;
  created_at: string;
  review?: string;
  review_dimensions?: ReviewDimensions;
  exclude_from_recommendations?: boolean;
  is_favorite?: boolean;
  tags?: string[];
  owned?: boolean;
  book_format?: BookFormat | null;
  narrator?: string | null;
  translator?: string | null;
  original_language?: string | null;
  country?: string | null;
  publisher?: string | null;
  imprint?: string | null;
  audio_minutes?: number | null;
  shelf_location?: string | null;
  work_ddc?: string | null;
  work_lcc?: string | null;
  ddc?: string | null;
  lcc?: string | null;
  call_number?: string | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
  replacement_value?: string | null;
  copy_condition?: CopyCondition | null;
  inventory_status?: InventoryStatus | null;
  last_verified_at?: string | null;
  disposition_status?: DispositionStatus | null;
  deaccessioned_at?: string | null;
  disposal_proceeds?: string | null;
  recommended_by?: string | null;
  moods?: BookMood[];
  pace?: BookPace | null;
  active_loan?: BookLoan | null;
  awards?: BookAward[];
  copies?: BookCopy[];
  copy_count?: number;
  components?: BookComponent[];
  companion_links?: BookCompanionLink[];
  content_warnings?: string | null;
  page_count: number | null;
  genres: string[];
  setting_places?: string[];
  setting_periods?: string[];
  cover_url?: string | null;
  series_label?: string | null;
  series_name?: string | null;
  series_volume?: string | null;
  series_key?: string | null;
  completions?: ReadCompletion[];
  quotes?: BookQuote[];
  quote_count?: number;
  rank_score: number | null;
  algorithm_score: number | null;
  algorithm_explanation: string[];
  metadata_confidence: number | null;
};

export type StartedSeriesVolumeRole = "core" | "novella" | "omnibus";

export type StartedSeriesChecklistEntry = {
  title: string;
  volume: string | null;
  role: StartedSeriesVolumeRole | null;
  status: "read" | "candidate";
  first_publication_year: number | null;
};

export type StartedSeriesSummaryItem = {
  series_key: string;
  display_name: string;
  author: string;
  read_volumes: string[];
  latest_volume: string | null;
  missing_volumes?: string[];
  entries?: StartedSeriesChecklistEntry[];
  read_count: number;
  discover_count: number;
  shortlist_count: number;
  upcoming_count: number;
  next_candidate_title: string | null;
  next_candidate_volume: string | null;
  is_held?: boolean;
  note?: string;
  note_updated_at?: string | null;
};

export type RemoveReadBookItem = {
  id: number;
  title: string;
  author: string;
  source?: string;
};

export type { OptimisticChange };

export type OptimisticFactory = (
  formData: FormData,
  context?: OptimisticContext,
) => OptimisticChange | void;

export type SetPendingFn = (
  key: string,
  optimistic?: OptimisticFactory,
  options?: {
    fallbackSnapshots?: ReadonlyMap<number, PageBook>;
    previousBookStatuses?: ReadonlyMap<number, string>;
    onError?: (message: string) => void;
  },
) => SubmitFunction;
