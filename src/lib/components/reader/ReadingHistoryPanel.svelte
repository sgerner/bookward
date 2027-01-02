<script module lang="ts">
  import {
    clientFetchErrorMessage,
    ensureTerminalPunctuation,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import {
    createReadingHistoryScoreController,
    READING_HISTORY_SCORE_BATCH_SIZE,
    type ReadingHistoryScoreControllerState,
    type ReadingHistoryScorePatch,
    type ReadingHistorySort,
  } from "#lib/page-state.js";
  import type {
    CachedReadingHistoryEntry,
    CommittedReadingHistoryPatch,
  } from "./shared-rating-session.js";
  import type { ReadingHistoryItem } from "./types.js";

  type MountedScoreHost = {
    getItems: () => readonly ReadingHistoryItem[];
    setItems: (next: ReadingHistoryItem[]) => void;
    getContext: () => {
      isOpen: boolean;
      ready: boolean;
      sort: ReadingHistorySort;
      visibleItems: readonly ReadingHistoryItem[];
      matchingItems: readonly ReadingHistoryItem[];
    };
    getProfileHeaders: () => Record<string, string>;
    onStateChange: (snapshot: ReadingHistoryScoreControllerState) => void;
  };

  type ScoreBundle = {
    controller: ReturnType<
      typeof createReadingHistoryScoreController<ReadingHistoryItem>
    >;
    attach: (host: MountedScoreHost) => () => void;
  };

  const scoreBundles = new WeakMap<CachedReadingHistoryEntry, ScoreBundle>();

  function getOrCreateScoreBundle(
    entry: CachedReadingHistoryEntry,
  ): ScoreBundle {
    const existing = scoreBundles.get(entry);
    if (existing) return existing;

    let currentHost: MountedScoreHost | null = null;
    let lastProfileHeaders: Record<string, string> = {};

    const controller = createReadingHistoryScoreController<ReadingHistoryItem>({
      getItems: () => (currentHost ? currentHost.getItems() : entry.items),
      setItems: (next) => {
        entry.items = next;
        currentHost?.setItems(next);
      },
      getContext: () => {
        if (!currentHost) {
          return {
            isOpen: false,
            ready: entry.state === "ready",
            sort: "recent",
            visibleItems: [],
            matchingItems: [],
          };
        }
        return currentHost.getContext();
      },
      batchSize: READING_HISTORY_SCORE_BATCH_SIZE,
      fetchBatch: async (ids) => {
        if (currentHost) {
          lastProfileHeaders = currentHost.getProfileHeaders();
        }
        const response = await fetch(
          `/api/reading-history/scores?ids=${ids.join(",")}`,
          { headers: lastProfileHeaders },
        );
        const payload = (await response.json().catch(() => ({}))) as {
          scores?: ReadingHistoryScorePatch[];
          message?: string;
          detail?: string;
        };
        return {
          ok: response.ok,
          status: response.status,
          scores: payload.scores,
          message: response.ok
            ? payload.message
            : payloadErrorMessage(
                payload,
                "Reading history scores could not be loaded.",
              ),
        };
      },
      onStateChange: (snapshot) => {
        currentHost?.onStateChange(snapshot);
      },
    });

    const bundle: ScoreBundle = {
      controller,
      attach: (host) => {
        currentHost = host;
        lastProfileHeaders = host.getProfileHeaders();
        entry.isPanelMounted = true;
        host.onStateChange(controller.getState());
        return () => {
          if (currentHost === host) {
            currentHost = null;
            entry.isPanelMounted = false;
          }
        };
      },
    };

    scoreBundles.set(entry, bundle);
    return bundle;
  }
</script>

<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import { flushSync, onDestroy, tick, untrack } from "svelte";
  import { ArrowRight, BookOpen, Bookmark, Check, ChevronDown, ChevronUp, Download, Heart, Library, ListOrdered, Pencil, Plus, Quote, RefreshCw, RotateCcwClock, Search, SlidersHorizontal, Sparkles, Star, Tag, Trash, TriangleAlert, Upload, UserCheck, UserPlus, VolumeX, Wrench, X } from "@lucide/svelte";
  import {
    CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE,
    MAX_CONTENT_WARNINGS_NOTE_LENGTH,
    normalizeContentWarningsNote,
  } from "#lib/content-warnings.js";
  import FormField from "#lib/components/FormField.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import SavedViewsBar from "./SavedViewsBar.svelte";
  import {
    normalizeFilterPresetFilters,
    normalizeReadingHistorySort,
    type SavedFilterPreset,
    type SavedFilterPresetFilters,
  } from "#lib/filter-presets.js";
  import { focusFirstInvalidControl } from "#lib/form-errors.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import SegmentedTabs from "#lib/components/SegmentedTabs.svelte";
  import FilterSlot from "./FilterSlot.svelte";
  import BookCustomFieldsSection from "./BookCustomFieldsSection.svelte";
  import BookTraitMixer from "./BookTraitMixer.svelte";
  import type { TraitMixerSelection } from "#lib/book-trait-mixer.js";
  import CustomFieldFilterControl from "./CustomFieldFilterControl.svelte";
  import {
    defaultCustomFieldFilterOperator,
    matchesCustomFieldFilter,
    type CustomFieldDefinition,
    type CustomFieldFilterOperator,
    type CustomFieldValuesMap,
  } from "#lib/custom-fields.js";
  import LabeledSelect from "#lib/components/LabeledSelect.svelte";
  import DuplicateReviewModal from "./DuplicateReviewModal.svelte";
  import SeriesBacklistModal from "./SeriesBacklistModal.svelte";
  import type { MergeReadResponse } from "#lib/reading-history-duplicates.js";
  import StarRating from "#lib/components/StarRating.svelte";
  import { formatReadingHistoryStatus } from "#lib/live-status.js";
  import {
    isScoreReadingHistorySort,
    sortReadingHistory,
  } from "#lib/page-state.js";
  import {
    resolveFocusTarget,
    type FocusTarget,
  } from "#lib/actions/modal-focus.js";
  import {
    buildReadHistoryDateFocusFallbacks,
    buildReadHistoryReviewFocusFallbacks,
    captureReadHistoryDateFocus,
    captureReadHistoryReviewFocus,
    captureRetryFocusContext,
    isDocumentFocusLost,
    reconcileReadHistoryDateFocus,
    reconcileReadHistoryReviewFocus,
    reconcileRetryFocusAfterUpdate,
  } from "#lib/pending-focus.js";
  import {
    applyDateOverrides,
    applyReadingHistoryDatePatch,
    compareRecentReadsOrder,
    formatDateRollbackError,
    formatHistoryDate,
    formatLocalIsoDate,
    isReadDateSaveDisabled,
    parseOptionalReadAtInput,
    resolveBrowserTimeZone,
    toReadAtInputValue,
    type DateOverridePatch,
  } from "#lib/reading-history-dates.js";
  import { applyRatingOverrides } from "#lib/reading-history-ratings.js";
  import {
    MAX_READ_REVIEW_LENGTH,
    REVIEW_LENGTH_VALIDATION_MESSAGE,
    normalizeReadReview,
  } from "#lib/reading-history-reviews.js";
  import {
    BOOK_QUOTE_LOCATION_OPTIONS,
    MAX_BOOK_QUOTE_LOCATION_LENGTH,
    MAX_BOOK_QUOTE_NOTE_LENGTH,
    MAX_BOOK_QUOTE_TEXT_LENGTH,
    MAX_ENTITY_NOTE_LENGTH,
    buildQuotesExportUrl,
    formatQuoteLocationBadge,
    formatQuoteReviewDate,
    formatQuoteTimestamp,
    parseBookQuoteLocation,
    parseBookQuoteNote,
    parseBookQuoteTagInput,
    parseBookQuoteText,
    parseEntityNote,
    type BookQuoteExportFormat,
  } from "#lib/reading-history-quotes.js";
  import {
    BOOK_FORMAT_OPTIONS,
    formatBookFormatLabel,
    normalizeBookFormat,
    type BookFormat,
    type BookFormatFilter,
  } from "#lib/book-format.js";
  import {
    MAX_BULK_CURATION_IDS,
    type BulkReadingHistoryEditResponse,
    type BulkReadingHistoryRestoreItem,
    parseBulkTagInput,
    pruneBulkSelectionToVisible,
  } from "#lib/bulk-curation.js";
  import {
    MAX_PERSONAL_TAGS,
    MAX_PERSONAL_TAG_LENGTH,
    addExcludedTagFilter,
    addIncludedTagFilter,
    addPersonalTag,
    collectUniqueTags,
    matchesPersonalTagFilters,
    normalizePersonalTags,
    removePersonalTag,
  } from "#lib/personal-tags.js";
  import {
    MAX_CONTRIBUTOR_CREDIT_LENGTH,
    formatReadContributors,
    matchesReadingHistorySearch,
    normalizeContributorCredit,
  } from "#lib/reading-history-metadata.js";
  import { normalizeCoverUrl } from "#lib/cover-url.js";
  import {
    COMMON_COUNTRY_OPTIONS,
    COMMON_LANGUAGE_OPTIONS,
    MAX_COUNTRY_LENGTH,
    MAX_ORIGINAL_LANGUAGE_LENGTH,
    normalizeCountry,
    normalizeOriginalLanguage,
    parseCountryPayload,
    parseOriginalLanguagePayload,
  } from "#lib/world-coverage.js";
  import {
    MAX_IMPRINT_LENGTH,
    MAX_PUBLISHER_LENGTH,
    normalizeImprint,
    normalizePublisher,
  } from "#lib/publisher-metadata.js";
  import {
    MISSING_METADATA_FIELD_OPTIONS,
    computeMetadataCompletenessSummary,
    matchesMissingMetadataFilter,
    type MissingMetadataField,
    type MissingMetadataFilter,
  } from "#lib/metadata-completeness.js";
  import type {
    ChallengeShortlistOption,
    ReadingChallenge,
  } from "#lib/reading-challenges.js";
  import AssignToPromptControl from "./AssignToPromptControl.svelte";
  import CopyCitationControl from "./CopyCitationControl.svelte";
  import ExportReferencesControl from "./ExportReferencesControl.svelte";
  import ReadingChallengesSection from "./ReadingChallengesSection.svelte";
  import type { SpendingSourceItem } from "#lib/book-spending.js";
  import type {
    SegmentComparisonDnfItem,
    SegmentComparisonShortlistItem,
  } from "#lib/segment-stats-comparison.js";
  import BookSpendingSection from "./BookSpendingSection.svelte";
  import ReadingWrapUpSection from "./ReadingWrapUpSection.svelte";
  import {
    computeReadingHistoryTasteSummary,
    computeYearlyReadingGoalMetadataGaps,
    computeYearlyReadingGoalProgress,
    matchesAuthorFilter,
    matchesGenreFilter,
    matchesLengthFilter,
    matchesRatingFilter,
    matchesYearFilter,
    STAR_BAND_DEFINITIONS,
    type ReadingHistoryLengthBucketKey,
    type ReadingHistoryLengthFilter,
    type ReadingHistoryRatingFilter,
    type ReadingHistoryStarBandKey,
    type ReadingHistoryYearFilter,
  } from "#lib/reading-history-taste-summary.js";
  import {
    formatAudioDuration,
    formatListeningHours,
    normalizeAudioMinutes,
    parseAudioDurationInput,
  } from "#lib/audio-duration.js";
  import {
    isValidReadingGoalYear,
    normalizeReadingGoals,
    READING_GOAL_MAX_BOOKS,
    READING_GOAL_MAX_HOURS,
    READING_GOAL_MAX_PAGES,
    READING_GOAL_MIN_BOOKS,
    READING_GOAL_MIN_HOURS,
    READING_GOAL_MIN_PAGES,
    validateReadingGoalInput,
    type ReadingGoalsMap,
  } from "#lib/reading-goals.js";
  import { formatReadingSourceLabel } from "#lib/reading-sources.js";
  import type { ExternalLinkTemplate } from "#lib/external-links.js";
  import {
    splitContributorCredit,
    buildFollowedAuthorKeySet,
    isAuthorFollowed,
    type FollowedAuthor,
  } from "#lib/muted-authors.js";
  import ExternalLookupControl from "./ExternalLookupControl.svelte";
  import BookLoanControls from "./BookLoanControls.svelte";
  import BookAwardControls from "./BookAwardControls.svelte";
  import BookCompanionLinksControl from "./BookCompanionLinksControl.svelte";
  import BookComponentsControl from "./BookComponentsControl.svelte";
  import BookCoverPicker from "./BookCoverPicker.svelte";
  import StarRatingBadge from "#lib/components/StarRatingBadge.svelte";
  import BookCoverTrigger from "#lib/components/BookCoverTrigger.svelte";
  import BookShelfAcquisitionControls from "./BookShelfAcquisitionControls.svelte";
  import BookMoodPaceControls from "./BookMoodPaceControls.svelte";
  import {
    normalizeBookCopies,
    type BookCopy,
    type BookCopyInput,
    type BookCopySyncSummary,
  } from "#lib/book-copies.js";
  import {
    normalizeBookAward,
    normalizeBookAwards,
    type BookAward,
    type BookAwardInput,
  } from "#lib/book-awards.js";
  import {
    normalizeBookComponents,
    type BookComponent,
    type BookComponentInput,
  } from "#lib/book-components.js";
  import BookReviewDimensionsControls from "./BookReviewDimensionsControls.svelte";
  import {
    MOOD_OPTIONS,
    PACE_OPTIONS,
    matchesMoodsAndPaceFilter,
    normalizeMoods,
    normalizePace,
    type BookMood,
    type BookMoodPaceMetadata,
    type BookPace,
    type BookPaceFilter,
  } from "#lib/mood-pace.js";
  import {
    REVIEW_DIMENSION_OPTIONS,
    areReviewDimensionsEqual,
    hasReviewDimensions,
    normalizeReviewDimensions,
    type ReviewDimensionKey,
    type ReviewDimensions,
  } from "#lib/review-dimensions.js";
  import {
    collectSettingFacetOptions,
    matchesSettingPeriodFilter,
    matchesSettingPlaceFilter,
    normalizeSettingFacets,
  } from "#lib/setting-facets.js";
  import RemoveReadModal from "./RemoveReadModal.svelte";
  import {
    COPY_CONDITION_LABELS,
    COPY_CONDITION_VALUES,
    MAX_RECOMMENDED_BY_LENGTH,
    collectDistinctMetadataValues,
    computeShelfAuditSummary,
    matchesCopyConditionFilter,
    matchesInventoryStatusFilter,
    matchesMetadataFilter,
    normalizeAcquiredAt,
    normalizeAcquisitionSource,
    normalizeCopyCondition,
    normalizeInventoryStatus,
    MAX_SHELF_LOCATION_LENGTH,
    SHELF_FILTER_UNASSIGNED,
    matchesShelfLocationFilter,
    normalizeLastVerifiedAt,
    normalizePurchasePrice,
    normalizeRecommendedBy,
    normalizeShelfLocation,
    parseShelfLocationPath,
    parseShelfLocationPayload,
    rewriteShelfLocationPrefix,
    type CopyCondition,
    type InventoryStatus,
    type InventoryStatusFilter,
    type ShelfAcquisitionMetadata,
  } from "#lib/shelf-acquisition.js";
  import {
    isBorrowedOrLentLoan,
    isLibraryHold,
    normalizeBookLoan,
    type BookHoldCheckoutInput,
    type BookLoan,
    type BookLoanInput,
  } from "#lib/book-loans.js";
  import {
    getOrCreateReadingHistoryCacheEntry,
    getSharedDateSession,
    getSharedExclusionSession,
    getSharedRatingSession,
    getSharedReviewSession,
    markCachedReadingHistoryDate,
    markCachedReadingHistoryFavorite,
    markCachedReadingHistoryItem,
    markCachedReadingHistoryScoreRefreshNeeded,
    markCachedReadingHistoryMetadata,
    markCachedReadingHistoryTags,
    notifyCachedReadingHistoryItems,
    patchCachedReadingHistoryBulk,
    renameCachedReadingHistoryShelfLocation,
    subscribeCachedReadingHistoryItems,
    type ExclusionSessionState,
    type ReviewSessionState,
  } from "./shared-rating-session.js";
  import {
    buildMutedSeriesMap,
    isStartedSeriesItemMuted,
    type MutedSeries,
  } from "#lib/muted-series.js";
  import BookRelationshipsControl from "./BookRelationshipsControl.svelte";
  import ShelfPathBrowser, {
    type ShelfRenameResult,
  } from "./ShelfPathBrowser.svelte";
  import CustomListPicker from "./CustomListPicker.svelte";
  import CustomListsPanel from "./CustomListsPanel.svelte";
  import {
    normalizeBookRelationships,
    type BookRelationshipBookRef,
    type BookRelationshipRecord,
  } from "#lib/book-relationships.js";
  import {
    normalizeCustomLists,
    type CustomListSummary,
  } from "#lib/custom-lists.js";
  import type {
    BookQuote,
    BookQuoteLocationType,
    BookQuoteReviewAction,
    BookQuoteReviewStateFilter,
    BookQuoteSearchResult,
    QuoteThemeTagCount,
    OptimisticFactory,
    QuoteImportCommitResponse,
    QuoteImportPreviewResponse,
    QuoteImportSource,
    ReadCompletion,
    RemoveReadBookItem,
    SetPendingFn,
    StartedSeriesChecklistEntry,
    StartedSeriesSummaryItem,
    StartedSeriesVolumeRole,
  } from "./types.js";

  let {
    cacheKey,
    sessionKey,
    isOpen = true,
    serverHistory,
    decisionsSearch,
    visibleCount = $bindable(30),
    statusMessage = $bindable(""),
    immediate = $bindable(false),
    todayIsoDate = "",
    browserTimeZone = "",
    onRefreshToday,
    profileHeaders,
    scoreRefreshVersion = 0,
    announceActionSuccess,
    announceActionError,
    onHistoryItemRated,
    onHistoryItemDateChanged,
    onHistoryCountriesChanged = undefined,
    onHistoryItemLoanChanged = undefined,
    onDuplicatesMerged = undefined,
    onShelfRenamed = undefined,
    onScanShelf = undefined,
    onRequestRemoveRead,
    onFindSimilar,
    onFindSimilarList = undefined,
    onApplyTraitMixer = undefined,
    onFindSimilarFavorites = undefined,
    onFavoritesChanged = undefined,
    onOpenSeriesInView,
    onDiscoverUnreadCountries = undefined,
    onOpenAuthorModal = undefined,
    onOpenContributorModal = undefined,
    mutedSeries = [],
    readingGoals = {},
    readingChallenges = [],
    challengeShortlistBooks = [],
    onReadingChallengesUpdated = undefined,
    onSearchChallengePrompt = undefined,
    onOptimisticMuteSeries,
    externalLinkTemplates = [],
    onManageExternalLinks,
    onManageTags,
    followedAuthors = [],
    profileId = undefined,
    activeView = "decisions",
    setPending = undefined,
    isPending = undefined,
    optimisticFollowAuthor = undefined,
    optimisticUnfollowAuthor = undefined,
    beginScoreMutation,
    onScoreJobQueued,
    customLists = undefined,
    customListsLoading = false,
    customListsError = "",
    onRefreshCustomLists = undefined,
    bookRelationships = undefined,
    onRefreshBookRelationships = undefined,
    onNavigateToLinkedBook = undefined,
    customFieldDefinitions = [],
    customFieldReadValues = {},
    onReadCustomFieldValuesSaved = undefined,
    onClearSearch = undefined,
    focusReadId = null,
    detailsNotice = null,
    onReadFocused = undefined,
    dnfDecisions = [],
    decisionsHasMore = false,
    shortlistBooks = [],
    shortlistCount = 0,
    shortlistLoaded = true,
    duplicateReviewOpenRequestVersion = 0,
    savedFilterPresets = [],
    onSetSearch = undefined,
  }: {
    cacheKey: object;
    sessionKey: object;
    isOpen?: boolean;
    serverHistory: unknown;
    decisionsSearch: string;
    visibleCount?: number;
    statusMessage?: string;
    immediate?: boolean;
    todayIsoDate?: string;
    browserTimeZone?: string;
    onRefreshToday?: () => string;
    profileHeaders: Record<string, string>;
    scoreRefreshVersion?: number;
    announceActionSuccess: (message: string) => void;
    announceActionError: (message: string) => void;
    onHistoryItemRated?: (id: number, rating: number | null) => void;
    onHistoryItemDateChanged?: (id: number, patch: DateOverridePatch) => void;
    onHistoryCountriesChanged?: (
      updates: Array<{ id: number; country: string | null }>,
    ) => void;
    onHistoryItemLoanChanged?: (
      id: number,
      activeLoan: BookLoan | null,
      previousLoan: BookLoan | null,
    ) => void;
    onDuplicatesMerged?: (result: MergeReadResponse) => void;
    onShelfRenamed?: (result: ShelfRenameResult) => void;
    onScanShelf?: (branchPath: string, opener: HTMLElement | null) => void;
    onRequestRemoveRead?: (request: {
      item: RemoveReadBookItem;
      surface: "history";
      listIds: number[];
      opener: HTMLElement;
      modalComponent: typeof RemoveReadModal;
    }) => void;
    onFindSimilar?: (book: { id: number; title: string; author: string }) => void;
    onFindSimilarList?: (list: {
      id: number;
      name: string;
      itemCount: number;
    }) => void;
    onApplyTraitMixer?: (
      item: ReadingHistoryItem,
      selection: TraitMixerSelection,
    ) => void;
    onFindSimilarFavorites?: () => void;
    onFavoritesChanged?: (favoriteCount: number) => void;
    onOpenSeriesInView?: (view: "discover" | "saved", seriesName: string) => void;
    onDiscoverUnreadCountries?: () => void;
    onOpenAuthorModal?: (
      author: string,
      opener: HTMLElement | null,
      key?: string | null,
    ) => void;
    onOpenContributorModal?: (
      role: "narrator" | "translator",
      name: string,
      opener: HTMLElement | null,
    ) => void;
    mutedSeries?: readonly MutedSeries[];
    readingGoals?: ReadingGoalsMap;
    readingChallenges?: ReadingChallenge[];
    challengeShortlistBooks?: ChallengeShortlistOption[];
    onReadingChallengesUpdated?: (payload: {
      challenges: ReadingChallenge[];
      shortlistBooks?: ChallengeShortlistOption[];
    }) => void;
    onSearchChallengePrompt?: (
      targetView: "saved" | "discover",
      promptTitle: string,
    ) => void;
    profileId?: string | null;
    activeView?: string;
    setPending?: SetPendingFn;
    isPending?: (key: string) => boolean;
    onOptimisticMuteSeries?: (seriesName: string, author?: string | null) => OptimisticFactory;
    externalLinkTemplates?: readonly ExternalLinkTemplate[];
    onManageExternalLinks?: () => void;
    onManageTags?: () => void;
    followedAuthors?: readonly FollowedAuthor[];
    optimisticFollowAuthor?: (
      authorName: string,
    ) => () => { rollback: () => void } | undefined;
    optimisticUnfollowAuthor?: (
      key: string,
    ) => () => { rollback: () => void } | undefined;
    beginScoreMutation?: (actionKey: string) => {
      seq: number;
      finish: () => void;
    };
    onScoreJobQueued?: (
      actionKey: string,
      payload: unknown,
      trackedSeq?: number,
    ) => void;
    customLists?: readonly CustomListSummary[];
    customListsLoading?: boolean;
    customListsError?: string;
    onRefreshCustomLists?: () => Promise<void> | void;
    bookRelationships?: readonly BookRelationshipRecord[];
    onRefreshBookRelationships?: () => Promise<void> | void;
    onNavigateToLinkedBook?: (book: BookRelationshipBookRef) => void;
    customFieldDefinitions?: readonly CustomFieldDefinition[];
    customFieldReadValues?: Record<string, CustomFieldValuesMap>;
    onReadCustomFieldValuesSaved?: (
      readId: number,
      values: CustomFieldValuesMap,
    ) => void;
    focusReadId?: number | null;
    /** Latest page notice, repeated inside the details dialog. */
    detailsNotice?: { id: number | string; message: string; isError: boolean } | null;
    onReadFocused?: () => void;
    onClearSearch?: () => void;
    dnfDecisions?: readonly SegmentComparisonDnfItem[];
    decisionsHasMore?: boolean;
    shortlistBooks?: readonly (SpendingSourceItem & SegmentComparisonShortlistItem)[];
    shortlistCount?: number;
    shortlistLoaded?: boolean;
    duplicateReviewOpenRequestVersion?: number;
    savedFilterPresets?: readonly SavedFilterPreset[];
    onSetSearch?: (query: string) => void;
  } = $props();

  let duplicateReviewOpen = $state(false);
  let duplicateReviewOpenerEl = $state<HTMLButtonElement | null>(null);
  let lastDuplicateReviewOpenVersion = untrack(
    () => duplicateReviewOpenRequestVersion,
  );

  $effect(() => {
    if (
      duplicateReviewOpenRequestVersion > lastDuplicateReviewOpenVersion &&
      isOpen
    ) {
      lastDuplicateReviewOpenVersion = duplicateReviewOpenRequestVersion;
      duplicateReviewOpen = true;
    }
  });

  async function handleDuplicatesMerged(result: MergeReadResponse) {
    const mergedRow = result.merged;
    const absorbedSet = new Set(
      result.absorbed_ids.filter((id) => id !== mergedRow.id),
    );
    const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    const updateList = (items: ReadingHistoryItem[]) =>
      items
        .filter((row) => !absorbedSet.has(row.id))
        .map((row) =>
          row.id === mergedRow.id
            ? {
                ...row,
                title: mergedRow.title,
                author: mergedRow.author,
                additional_authors: mergedRow.additional_authors,
                isbn: mergedRow.isbn,
                rating: mergedRow.rating,
                read_at: mergedRow.read_at,
                source: mergedRow.source,
                review: mergedRow.review,
                exclude_from_recommendations:
                  mergedRow.exclude_from_recommendations,
                tags: mergedRow.tags,
                owned: mergedRow.owned,
                book_format: mergedRow.book_format,
                content_warnings: mergedRow.content_warnings,
                completions: mergedRow.completions,
              }
            : row,
        );
    entry.items = updateList(entry.items);
    readingHistory = updateList(readingHistory);
    notifyCachedReadingHistoryItems(cacheKey);
    onDuplicatesMerged?.(result);
    if (result.job_id) {
      onScoreJobQueued?.("reading-history-merge", { job_id: result.job_id });
    }
    void refreshHistoryCustomLists();
    void refreshHistoryBookRelationships();
    void loadReadingHistory();
  }

  let localCustomLists = $state<CustomListSummary[]>([]);
  let localCustomListsLoaded = $state(false);
  let localCustomListsLoading = $state(false);
  let localCustomListsError = $state("");
  let localCustomListsFetchSeq = 0;
  let historyListsPanelOpen = $state(false);
  let selectedHistoryListId = $state<number | null>(null);
  let historyListsPanelRef = $state<{
    reloadDetail: (id?: number | null) => Promise<void>;
  } | null>(null);

  let effectiveCustomLists = $derived<readonly CustomListSummary[]>(
    customLists !== undefined ? customLists : localCustomLists,
  );
  let effectiveCustomListsLoading = $derived(
    customLists !== undefined ? customListsLoading : localCustomListsLoading,
  );
  let effectiveCustomListsError = $derived(
    customLists !== undefined ? customListsError : localCustomListsError,
  );

  function syncSelectedHistoryListId(lists: readonly CustomListSummary[]) {
    if (
      selectedHistoryListId !== null &&
      !lists.some((entry) => entry.id === selectedHistoryListId)
    ) {
      selectedHistoryListId = lists[0]?.id ?? null;
    }
  }

  let lastObservedCustomLists = untrack(() => customLists);

  async function refreshHistoryCustomLists() {
    if (onRefreshCustomLists) {
      await onRefreshCustomLists();
    } else {
      const seq = ++localCustomListsFetchSeq;
      localCustomListsLoading = true;
      localCustomListsError = "";
      try {
        const response = await fetch("/api/lists", {
          headers: { ...profileHeaders },
        });
        const payload = (await response.json().catch(() => ({}))) as Record<
          string,
          unknown
        >;
        if (seq !== localCustomListsFetchSeq) return;
        if (!response.ok) {
          localCustomListsError = payloadErrorMessage(
            payload,
            "Custom lists could not be loaded.",
          );
          return;
        }
        localCustomLists = normalizeCustomLists(payload.lists);
        localCustomListsLoaded = true;
        localCustomListsError = "";
      } catch (error) {
        if (seq !== localCustomListsFetchSeq) return;
        localCustomListsError = clientFetchErrorMessage(
          error,
          "Custom lists could not be loaded.",
        );
        return;
      } finally {
        if (seq === localCustomListsFetchSeq) {
          localCustomListsLoading = false;
        }
      }
    }
    syncSelectedHistoryListId(effectiveCustomLists);
    if (customLists !== undefined) {
      lastObservedCustomLists = customLists;
    }
    if (historyListsPanelOpen && historyListsPanelRef) {
      await historyListsPanelRef.reloadDetail();
    }
  }

  $effect(() => {
    const current = customLists;
    if (current === undefined || current === lastObservedCustomLists) return;
    lastObservedCustomLists = current;
    untrack(() => {
      syncSelectedHistoryListId(current);
      if (historyListsPanelOpen && historyListsPanelRef) {
        void historyListsPanelRef.reloadDetail();
      }
    });
  });

  $effect(() => {
    if (
      customLists === undefined &&
      isOpen &&
      !localCustomListsLoaded
    ) {
      void refreshHistoryCustomLists();
    }
  });

  let localBookRelationships = $state<BookRelationshipRecord[]>([]);
  let localBookRelationshipsLoaded = $state(false);

  let effectiveBookRelationships = $derived<readonly BookRelationshipRecord[]>(
    bookRelationships !== undefined
      ? bookRelationships
      : localBookRelationships,
  );

  async function refreshHistoryBookRelationships() {
    if (onRefreshBookRelationships) {
      await onRefreshBookRelationships();
      return;
    }
    try {
      const response = await fetch("/api/relationships", {
        headers: { ...profileHeaders },
      });
      if (response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          relationships?: unknown;
        };
        localBookRelationships = normalizeBookRelationships(
          payload.relationships,
        );
        localBookRelationshipsLoaded = true;
      }
    } catch {
      // Non-fatal: inline errors are shown on relationship actions.
    }
  }

  $effect(() => {
    if (
      bookRelationships === undefined &&
      isOpen &&
      !localBookRelationshipsLoaded
    ) {
      void refreshHistoryBookRelationships();
    }
  });

  function handleNavigateToLinkedBook(book: BookRelationshipBookRef) {
    if (book.book_type === "read" && book.read_id) {
      void focusLinkedRead(book.read_id);
      return;
    }
    onNavigateToLinkedBook?.(book);
  }

  function resetAllReadingHistoryFilters() {
    clearTasteFilters();
    clearSeriesFilter();
    readingHistorySourceFilter = "all";
    readingHistoryExclusionFilter = "all";
    readingHistoryIncludedTags = [];
    readingHistoryExcludedTags = [];
    readingHistoryOwnedOnly = false;
    readingHistoryFavoritesOnly = false;
    readingHistoryFormatFilter = "";
    readingHistoryShelfFilter = "";
    readingHistoryInventoryFilter = "all";
    readingHistoryConditionFilter = "";
    readingHistoryAcquisitionSourceFilter = "";
    readingHistoryRecommendedByFilter = "";
    readingHistoryPublisherFilter = "";
    readingHistoryImprintFilter = "";
    readingHistoryOnLoanOnly = false;
    readingHistoryOnHoldOnly = false;
    readingHistoryMissingFilter = "";
    readingHistorySettingPlaceFilter = "";
    readingHistorySettingPeriodFilter = "";
    readingHistoryCustomFieldSlug = "";
    readingHistoryCustomFieldOperator = "eq";
    readingHistoryCustomFieldValue = "";
    onClearSearch?.();
  }

  async function focusLinkedRead(readId: number) {
    if (!filteredReadingHistory.some((entry) => entry.id === readId)) {
      // The linked book is hidden by a filter, so show everything.
      resetAllReadingHistoryFilters();
      await tick();
    }
    ensureReadHistoryItemVisible(readId);
    await tick();
    await openReadDetails(readId);
    const targetEl = document.querySelector<HTMLElement>(
      `[data-book-relationships-toggle="read-${readId}"]`,
    );
    targetEl?.scrollIntoView({ block: "center" });
    targetEl?.focus({ preventScroll: true });
  }

  // A link followed from the shortlist waits here until history has loaded.
  $effect(() => {
    const readId = focusReadId;
    if (!readId || !isOpen) return;
    if (!synchronizedReadingHistory.some((entry) => entry.id === readId)) return;
    untrack(() => {
      onReadFocused?.();
      void focusLinkedRead(readId);
    });
  });

  const initialCache = untrack(() =>
    getOrCreateReadingHistoryCacheEntry(cacheKey),
  );
  let activeCacheKey: object = untrack(() => cacheKey);
  let activeScoreBundle = getOrCreateScoreBundle(initialCache);
  const initialScoreSnapshot = activeScoreBundle.controller.getState();

  let readingHistory = $state<ReadingHistoryItem[]>(initialCache.items);
  let readingHistoryState = $state<"idle" | "loading" | "ready" | "error">(
    initialCache.state === "loading" ? "idle" : initialCache.state,
  );
  let readingHistoryError = $state(initialCache.error);
  let readingHistoryScoreState = $state<"idle" | "loading" | "ready" | "error">(
    initialScoreSnapshot.state,
  );
  let readingHistoryScoreError = $state(initialScoreSnapshot.error);
  let readingHistoryGeneration = 0;
  let scoredReadingHistoryCount = $state(initialScoreSnapshot.scoredCount);
  let bufferedReadingHistoryScoreCount = $state(
    initialScoreSnapshot.bufferedCount,
  );
  let attemptedReadingHistoryScoreIds = $state<ReadonlySet<number>>(
    initialScoreSnapshot.attemptedIds,
  );
  let readingHistoryRatingFilter = $state<ReadingHistoryRatingFilter>("all");
  let readingHistoryLengthFilter = $state<ReadingHistoryLengthFilter>("all");
  let readingHistoryGenreFilter = $state<string | null>(null);
  let readingHistoryAuthorFilter = $state<string | null>(null);
  let readingHistoryYearFilter = $state<ReadingHistoryYearFilter>("all");
  let readingHistorySeriesFilter = $state<string | null>(null);
  let historyTab = $state<"books" | "stats">("books");
  let moreFiltersOpen = $state(false);
  let savedViewsOpen = $state(false);
  let toolsOpen = $state(false);
  const followedAuthorKeySet = $derived(
    buildFollowedAuthorKeySet(followedAuthors),
  );
  const noopSubmit: SubmitFunction = () => {};
  type StartedSeriesOrderMode = "volume" | "publication";
  let startedSeriesOpen = $state(true);
  let startedSeries = $state<StartedSeriesSummaryItem[]>([]);
  let startedSeriesSortByKey = $state<Record<string, StartedSeriesOrderMode>>({});
  let editingSeriesNoteKey = $state<string | null>(null);
  let seriesNoteDraft = $state("");
  let seriesNoteSavingKey = $state<string | null>(null);
  let seriesNoteError = $state("");
  let startedSeriesState = $state<"idle" | "loading" | "ready" | "error">(
    "idle",
  );
  let startedSeriesError = $state("");
  let startedSeriesGeneration = 0;
  let seriesBacklistTarget = $state<StartedSeriesSummaryItem | null>(null);
  let seriesBacklistOpenerEl = $state<HTMLElement | null>(null);

  function openSeriesBacklistModal(
    series: StartedSeriesSummaryItem,
    opener: HTMLElement | null,
  ): void {
    seriesBacklistOpenerEl = opener;
    seriesBacklistTarget = series;
  }

  function formatMissingVolumesLabel(missingVolumes: readonly string[]): string {
    if (missingVolumes.length === 0) return "";
    if (missingVolumes.length <= 3) {
      return `Missing ${missingVolumes.map((vol) => `#${vol}`).join(", ")}`;
    }
    const preview = missingVolumes
      .slice(0, 3)
      .map((vol) => `#${vol}`)
      .join(", ");
    return `Missing ${preview} +${missingVolumes.length - 3} more`;
  }

  function seriesRoleLabel(role: StartedSeriesVolumeRole | null): string {
    if (role === "core") return "Core";
    if (role === "novella") return "Novella";
    if (role === "omnibus") return "Omnibus";
    return "";
  }

  function seriesRoleBadgeClass(role: StartedSeriesVolumeRole | null): string {
    if (role === "novella") return "preset-tonal-tertiary";
    if (role === "omnibus") return "preset-tonal-secondary";
    return "preset-tonal-surface";
  }

  function sortStartedSeriesEntries(
    entries: readonly StartedSeriesChecklistEntry[],
    mode: StartedSeriesOrderMode,
  ): StartedSeriesChecklistEntry[] {
    if (mode !== "publication") {
      return [...entries];
    }
    return entries
      .map((entry, index) => ({ entry, index }))
      .sort((left, right) => {
        const leftYear = left.entry.first_publication_year;
        const rightYear = right.entry.first_publication_year;
        const leftHasYear = typeof leftYear === "number" && Number.isFinite(leftYear);
        const rightHasYear = typeof rightYear === "number" && Number.isFinite(rightYear);
        if (leftHasYear && rightHasYear && leftYear !== rightYear) {
          return leftYear - rightYear;
        }
        if (leftHasYear !== rightHasYear) {
          return leftHasYear ? -1 : 1;
        }
        return left.index - right.index;
      })
      .map((item) => item.entry);
  }

  function setStartedSeriesSortMode(
    seriesKey: string,
    mode: StartedSeriesOrderMode,
  ): void {
    startedSeriesSortByKey = {
      ...startedSeriesSortByKey,
      [seriesKey]: mode,
    };
  }
  const mutedSeriesMap = $derived(buildMutedSeriesMap(mutedSeries));
  const visibleStartedSeries = $derived(
    startedSeries.filter((entry) => !isStartedSeriesItemMuted(entry, mutedSeriesMap)),
  );
  let previousMutedSeriesCount = untrack(() => mutedSeries.length);
  $effect(() => {
    const nextCount = mutedSeries.length;
    const shrank = nextCount < previousMutedSeriesCount;
    previousMutedSeriesCount = nextCount;
    if (
      readingHistorySeriesFilter !== null &&
      !visibleStartedSeries.some(
        (entry) => entry.series_key === readingHistorySeriesFilter,
      )
    ) {
      readingHistorySeriesFilter = null;
    }
    if (shrank && isOpen && readingHistoryState === "ready") {
      void loadStartedSeries();
    }
  });
  let readingHistorySourceFilter = $state("all");
  let readingHistoryExclusionFilter = $state<"all" | "included" | "excluded">(
    "all",
  );
  let readingHistoryIncludedTags = $state<string[]>([]);
  let readingHistoryExcludedTags = $state<string[]>([]);
  let readingHistoryOwnedOnly = $state(false);
  let readingHistoryFavoritesOnly = $state(false);
  let pendingFavoriteIds = $state<Set<number>>(new Set());
  let readingHistoryFormatFilter = $state<BookFormatFilter>("");
  let readingHistoryShelfFilter = $state("");
  let readingHistoryShelfFilterMode = $state<"substring" | "branch">(
    "substring",
  );
  let readingHistoryShelfBrowserOpen = $state(false);
  let readingHistoryInventoryFilter = $state<InventoryStatusFilter>("all");
  let readingHistoryConditionFilter = $state("");
  let readingHistoryAcquisitionSourceFilter = $state("");
  let readingHistoryRecommendedByFilter = $state("");
  let readingHistoryPublisherFilter = $state("");
  let readingHistoryImprintFilter = $state("");
  let readingHistoryOnLoanOnly = $state(false);
  let readingHistoryOnHoldOnly = $state(false);
  let readingHistoryPaceFilter = $state<BookPaceFilter>("");
  let readingHistoryMoodFilters = $state<BookMood[]>([]);
  let readingHistoryMissingFilter = $state<MissingMetadataFilter>("");
  let metadataAuditOpen = $state(false);
  // A missing-details filter opens Tools, where it is shown; the reader can still close it.
  $effect(() => {
    if (readingHistoryMissingFilter !== "") toolsOpen = true;
  });
  let readingHistorySettingPlaceFilter = $state("");
  let readingHistorySettingPeriodFilter = $state("");
  let readingHistoryCustomFieldSlug = $state("");
  let readingHistoryCustomFieldOperator = $state<CustomFieldFilterOperator>("eq");
  let readingHistoryCustomFieldValue = $state("");
  const activeReadingHistoryCustomFieldDef = $derived(
    customFieldDefinitions.find(
      (def) => def.slug === readingHistoryCustomFieldSlug,
    ),
  );
  const hasActiveReadingHistoryCustomFieldFilter = $derived(
    Boolean(
      activeReadingHistoryCustomFieldDef &&
        readingHistoryCustomFieldValue.trim(),
    ),
  );
  let pendingReadMetadataIds = $state<Set<number>>(new Set());
  let readMetadataErrors = $state<Record<number, string>>({});
  let pendingReadLoanIds = $state<Set<number>>(new Set());
  let readLoanErrors = $state<Record<number, string>>({});
  let pendingReadAwardIds = $state<Set<number>>(new Set());
  let readAwardErrors = $state<Record<number, string>>({});
  let pendingReadComponentIds = $state<Set<number>>(new Set());
  let readComponentErrors = $state<Record<number, string>>({});
  let pendingReadCopyIds = $state<Set<number>>(new Set());
  let readCopyErrors = $state<Record<number, string>>({});
  let readingHistorySort = $state<ReadingHistorySort>("recent");
  let readDateDrafts = $state<Record<number, string>>({});
  let readDateErrors = $state<Record<number, string>>({});
  let openReadTagsIds = $state<Set<number>>(new Set());
  let readTagInputs = $state<Record<number, string>>({});
  let readTagErrors = $state<Record<number, string>>({});
  let pendingReadTagsIds = $state<Set<number>>(new Set());
  let historySelectMode = $state(false);
  let selectedHistoryIds = $state<Set<number>>(new Set());
  let historyBulkTagInput = $state("");
  let historyBulkRemoveTag = $state("");
  let historyBulkOriginalLanguage = $state("");
  let historyBulkCountry = $state("");
  let historyBulkShelfLocation = $state("");
  let historyBulkPending = $state(false);
  let historyBulkError = $state("");
  let historyBulkUndoPending = $state(false);
  let historyBulkUndoBanner = $state<{
    message: string;
    restoreItems: BulkReadingHistoryRestoreItem[];
  } | null>(null);
  let historySelectToggleButtonEl = $state<HTMLButtonElement | null>(null);
  let historyBulkBarEl = $state<HTMLElement | null>(null);
  let historyBulkSelectAllButtonEl = $state<HTMLButtonElement | null>(null);
  let historyBulkClearButtonEl = $state<HTMLButtonElement | null>(null);
  let historyBulkDoneButtonEl = $state<HTMLButtonElement | null>(null);
  type ReadthroughDraft = {
    read_at: string;
    rating: number | null;
    review: string;
    book_format: BookFormat | "";
    narrator: string;
    audio_minutes_input: string;
    review_dimensions: ReviewDimensions;
  };
  type EditingCompletionDraft = ReadthroughDraft & { id: number };

  const COMPLETION_RUBRIC_SCORES: readonly number[] = Array.from(
    { length: 20 },
    (_, idx) => (idx + 1) * 0.25,
  );

  let openReadHistoryIds = $state<Set<number>>(new Set());
  let openNewReadthroughIds = $state<Set<number>>(new Set());
  let newReadthroughDrafts = $state<Record<number, ReadthroughDraft>>({});
  let newReadthroughErrors = $state<Record<number, string>>({});
  let editingCompletionByReadId = $state<Record<number, EditingCompletionDraft>>({});
  let editCompletionErrors = $state<Record<number, string>>({});
  let completionActionErrors = $state<Record<number, string>>({});
  let pendingCompletionReadIds = $state<Set<number>>(new Set());

  type QuoteDraft = {
    quote_text: string;
    location_type: BookQuoteLocationType | "";
    location_value: string;
    note: string;
    tagsText: string;
  };
  type EditingQuoteDraft = QuoteDraft & { id: number };

  let openBookQuotesIds = $state<Set<number>>(new Set());
  let openNewQuoteIds = $state<Set<number>>(new Set());
  let newQuoteDrafts = $state<Record<number, QuoteDraft>>({});
  let newQuoteErrors = $state<Record<number, string>>({});
  let editingQuoteByReadId = $state<Record<number, EditingQuoteDraft>>({});
  let editQuoteErrors = $state<Record<number, string>>({});
  let quoteActionErrors = $state<Record<number, string>>({});
  let pendingQuoteReadIds = $state<Set<number>>(new Set());

  let quotesSearchOpen = $state(false);
  let quotesSearchQuery = $state("");
  let quotesSearchTag = $state("");
  let quotesSearchState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let quotesSearchResults = $state<BookQuoteSearchResult[]>([]);
  let quotesSearchTotal = $state(0);
  let quotesSearchError = $state("");
  let quotesExportPending = $state<string | null>(null);
  let quotesExportError = $state("");
  let quotesSearchReviewState = $state<
    Exclude<BookQuoteReviewStateFilter, "all">
  >("");
  let quotesSearchRequestSeq = 0;
  let quotesSearchAbortController: AbortController | null = null;
  let quoteThemeTags = $state<QuoteThemeTagCount[]>([]);
  let quoteThemeTagsRequestSeq = 0;
  let quoteThemeTagsAbortController: AbortController | null = null;
  let restoringQuoteId = $state<number | null>(null);

  const MAX_QUOTE_IMPORT_BYTES = 10_000_000;
  const MAX_QUOTE_IMPORT_FILES = 2;
  let quotesImportOpen = $state(false);
  let quotesImportFiles = $state<File[]>([]);
  let quotesImportFileName = $state("");
  let quotesImportState = $state<
    "idle" | "previewing" | "ready" | "committing" | "done" | "error"
  >("idle");
  let quotesImportError = $state("");
  let quotesImportPreview = $state<QuoteImportPreviewResponse | null>(null);
  let quotesImportResult = $state<QuoteImportCommitResponse | null>(null);
  let quotesImportRequestSeq = 0;
  let quotesImportAbortController: AbortController | null = null;
  let quotesImportInputEl = $state<HTMLInputElement | null>(null);

  let resurfacedQuote = $state<BookQuoteSearchResult | null>(null);
  let resurfacedQuoteTotal = $state(0);
  let resurfacedQuoteDueCount = $state(0);
  let resurfacedQuoteRetiredCount = $state(0);
  let resurfacedQuoteMasteredCount = $state(0);
  let resurfacedQuoteArchivedCount = $state(0);
  let resurfacedQuoteIsDue = $state(true);
  let resurfacedQuoteNextDueAt = $state<string | null>(null);
  let previewUpcomingQuote = $state(false);
  let resurfacedQuoteState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let resurfacedQuoteError = $state("");
  let resurfacedQuoteRequestSeq = 0;
  let resurfacedQuoteAbortController: AbortController | null = null;

  type ReadingAnniversaryEntry = {
    completion_id: number;
    read_id: number;
    title: string;
    author: string;
    read_at: string;
    anniversary_date: string;
    day_offset: number;
    years_ago: number;
    rating: number | null;
    review_excerpt: string;
  };
  let anniversariesWindow = $state<"day" | "week">("week");
  let anniversariesExpanded = $state(true);
  let anniversariesItems = $state<ReadingAnniversaryEntry[]>([]);
  let anniversariesHasWeekMatches = $state(false);
  let anniversariesState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let anniversariesError = $state("");
  let anniversariesRequestSeq = 0;
  let anniversariesAbortController: AbortController | null = null;

  function getItemQuotes(item: ReadingHistoryItem): BookQuote[] {
    return Array.isArray(item.quotes) ? item.quotes : [];
  }

  function getItemQuoteCount(item: ReadingHistoryItem): number {
    if (Array.isArray(item.quotes)) return item.quotes.length;
    return typeof item.quote_count === "number" ? item.quote_count : 0;
  }

  function applyBookQuotesUpdate(
    requestCacheKey: object,
    readId: number,
    nextQuotes: BookQuote[],
    mounted: boolean,
  ) {
    const entry = getOrCreateReadingHistoryCacheEntry(requestCacheKey);
    const nextCount = nextQuotes.length;
    const updateList = (items: ReadingHistoryItem[]) =>
      items.map((row) =>
        row.id === readId
          ? { ...row, quotes: nextQuotes, quote_count: nextCount }
          : row,
      );
    entry.items = updateList(entry.items);
    if (mounted) {
      readingHistory = updateList(readingHistory);
    }
    notifyCachedReadingHistoryItems(requestCacheKey);
  }

  function toggleBookQuotesPanel(readId: number) {
    const next = new Set(openBookQuotesIds);
    if (next.has(readId)) {
      next.delete(readId);
    } else {
      next.add(readId);
    }
    openBookQuotesIds = next;
  }

  function clearNewQuoteError(readId: number) {
    if (!(readId in newQuoteErrors)) return;
    const next = { ...newQuoteErrors };
    delete next[readId];
    newQuoteErrors = next;
  }

  function clearEditQuoteError(readId: number) {
    if (!(readId in editQuoteErrors)) return;
    const next = { ...editQuoteErrors };
    delete next[readId];
    editQuoteErrors = next;
  }

  function clearQuoteActionError(readId: number) {
    if (!(readId in quoteActionErrors)) return;
    const next = { ...quoteActionErrors };
    delete next[readId];
    quoteActionErrors = next;
  }

  async function openNewQuoteForm(item: ReadingHistoryItem) {
    const nextOpenQuotes = new Set(openBookQuotesIds);
    nextOpenQuotes.add(item.id);
    openBookQuotesIds = nextOpenQuotes;

    const nextOpenForm = new Set(openNewQuoteIds);
    nextOpenForm.add(item.id);
    openNewQuoteIds = nextOpenForm;

    if (!Object.prototype.hasOwnProperty.call(newQuoteDrafts, item.id)) {
      newQuoteDrafts = {
        ...newQuoteDrafts,
        [item.id]: {
          quote_text: "",
          location_type: "",
          location_value: "",
          note: "",
          tagsText: "",
        },
      };
    }
    clearNewQuoteError(item.id);
    clearQuoteActionError(item.id);
    void loadQuoteThemeTags();
    await tick();
    if (typeof document !== "undefined") {
      document.getElementById(`new-book-quote-text-${item.id}`)?.focus();
    }
  }

  async function closeNewQuoteForm(readId: number, restoreFocus = false) {
    if (openNewQuoteIds.has(readId)) {
      const next = new Set(openNewQuoteIds);
      next.delete(readId);
      openNewQuoteIds = next;
    }
    if (readId in newQuoteDrafts) {
      const nextDrafts = { ...newQuoteDrafts };
      delete nextDrafts[readId];
      newQuoteDrafts = nextDrafts;
    }
    clearNewQuoteError(readId);
    if (restoreFocus) {
      await tick();
      if (typeof document !== "undefined") {
        (
          document.querySelector(
            `[data-add-book-quote="${readId}"]`,
          ) as HTMLElement | null
        )?.focus({ preventScroll: true });
      }
    }
  }

  async function openEditQuoteForm(item: ReadingHistoryItem, quote: BookQuote) {
    editingQuoteByReadId = {
      ...editingQuoteByReadId,
      [item.id]: {
        id: quote.id,
        quote_text: quote.quote_text,
        location_type: quote.location_type ?? "",
        location_value: quote.location_value ?? "",
        note: quote.note ?? "",
        tagsText: Array.isArray(quote.tags) ? quote.tags.join(", ") : "",
      },
    };
    clearEditQuoteError(item.id);
    clearQuoteActionError(item.id);
    void loadQuoteThemeTags();
    await tick();
    if (typeof document !== "undefined") {
      document
        .getElementById(`edit-book-quote-text-${item.id}-${quote.id}`)
        ?.focus();
    }
  }

  async function closeEditQuoteForm(
    readId: number,
    restoreQuoteId?: number,
  ) {
    const previousQuoteId =
      restoreQuoteId ?? editingQuoteByReadId[readId]?.id;
    if (readId in editingQuoteByReadId) {
      const next = { ...editingQuoteByReadId };
      delete next[readId];
      editingQuoteByReadId = next;
    }
    clearEditQuoteError(readId);
    if (previousQuoteId) {
      await tick();
      if (typeof document !== "undefined") {
        (
          (document.querySelector(
            `[data-edit-book-quote="${previousQuoteId}"]`,
          ) as HTMLElement | null) ??
          (document.querySelector(
            `[data-add-book-quote="${readId}"]`,
          ) as HTMLElement | null)
        )?.focus({ preventScroll: true });
      }
    }
  }

  async function submitNewQuote(item: ReadingHistoryItem) {
    if (pendingQuoteReadIds.has(item.id)) return;
    const draft = newQuoteDrafts[item.id];
    if (!draft) return;

    const parsedText = parseBookQuoteText(draft.quote_text);
    if (!parsedText.ok) {
      newQuoteErrors = { ...newQuoteErrors, [item.id]: parsedText.message };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(`new-book-quote-text-${item.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedLocation = parseBookQuoteLocation(
      draft.location_type || null,
      draft.location_value || null,
    );
    if (!parsedLocation.ok) {
      newQuoteErrors = {
        ...newQuoteErrors,
        [item.id]: parsedLocation.message,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(`new-book-quote-location-value-${item.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedNote = parseBookQuoteNote(draft.note);
    if (!parsedNote.ok) {
      newQuoteErrors = { ...newQuoteErrors, [item.id]: parsedNote.message };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(`new-book-quote-note-${item.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedTags = parseBookQuoteTagInput(draft.tagsText);
    if (!parsedTags.ok) {
      newQuoteErrors = { ...newQuoteErrors, [item.id]: parsedTags.message };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(`new-book-quote-tags-${item.id}`)
        ?.focus({ preventScroll: true });
      return;
    }

    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    clearNewQuoteError(item.id);
    clearQuoteActionError(item.id);
    const nextPending = new Set(pendingQuoteReadIds);
    nextPending.add(item.id);
    pendingQuoteReadIds = nextPending;

    try {
      const response = await fetch(`/api/reading-history/${item.id}/quotes`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          quote_text: parsedText.value,
          location_type: parsedLocation.location_type,
          location_value: parsedLocation.location_value,
          note: parsedNote.value,
          tags: parsedTags.value,
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        quote?: BookQuote;
        quotes?: BookQuote[];
        quote_count?: number;
        message?: string;
        detail?: string;
      };
      if (!response.ok || !Array.isArray(payload.quotes)) {
        throw new Error(
          payloadErrorMessage(payload, "Quote could not be saved."),
        );
      }
      const mounted = !isStale();
      applyBookQuotesUpdate(requestCacheKey, item.id, payload.quotes, mounted);
      if (mounted) {
        const remaining = new Set(pendingQuoteReadIds);
        remaining.delete(item.id);
        pendingQuoteReadIds = remaining;
        await closeNewQuoteForm(item.id, true);
        void loadQuoteThemeTags();
        if (quotesSearchOpen) {
          void runQuotesSearch(quotesSearchQuery, quotesSearchTag);
          void loadResurfacedQuote({ markSurfaced: false, tag: quotesSearchTag });
        }
      }
      announceActionSuccess(`Saved quote for ${item.title}.`);
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Quote could not be saved.",
      );
      if (!isStale()) {
        newQuoteErrors = { ...newQuoteErrors, [item.id]: message };
      }
      announceActionError(message);
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingQuoteReadIds);
        remaining.delete(item.id);
        pendingQuoteReadIds = remaining;
      }
    }
  }

  async function submitEditQuote(item: ReadingHistoryItem) {
    if (pendingQuoteReadIds.has(item.id)) return;
    const draft = editingQuoteByReadId[item.id];
    if (!draft) return;

    const parsedText = parseBookQuoteText(draft.quote_text);
    if (!parsedText.ok) {
      editQuoteErrors = { ...editQuoteErrors, [item.id]: parsedText.message };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(`edit-book-quote-text-${item.id}-${draft.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedLocation = parseBookQuoteLocation(
      draft.location_type || null,
      draft.location_value || null,
    );
    if (!parsedLocation.ok) {
      editQuoteErrors = {
        ...editQuoteErrors,
        [item.id]: parsedLocation.message,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(
          `edit-book-quote-location-value-${item.id}-${draft.id}`,
        )
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedNote = parseBookQuoteNote(draft.note);
    if (!parsedNote.ok) {
      editQuoteErrors = { ...editQuoteErrors, [item.id]: parsedNote.message };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(`edit-book-quote-note-${item.id}-${draft.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedTags = parseBookQuoteTagInput(draft.tagsText);
    if (!parsedTags.ok) {
      editQuoteErrors = { ...editQuoteErrors, [item.id]: parsedTags.message };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      document
        .getElementById(`edit-book-quote-tags-${item.id}-${draft.id}`)
        ?.focus({ preventScroll: true });
      return;
    }

    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    clearEditQuoteError(item.id);
    clearQuoteActionError(item.id);
    const nextPending = new Set(pendingQuoteReadIds);
    nextPending.add(item.id);
    pendingQuoteReadIds = nextPending;

    try {
      const response = await fetch(
        `/api/reading-history/${item.id}/quotes/${draft.id}`,
        {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify({
            quote_text: parsedText.value,
            location_type: parsedLocation.location_type,
            location_value: parsedLocation.location_value,
            note: parsedNote.value,
            tags: parsedTags.value,
          }),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        quote?: BookQuote;
        quotes?: BookQuote[];
        quote_count?: number;
        message?: string;
        detail?: string;
      };
      if (!response.ok || !Array.isArray(payload.quotes)) {
        throw new Error(
          payloadErrorMessage(payload, "Quote could not be updated."),
        );
      }
      const mounted = !isStale();
      applyBookQuotesUpdate(requestCacheKey, item.id, payload.quotes, mounted);
      if (mounted) {
        const remaining = new Set(pendingQuoteReadIds);
        remaining.delete(item.id);
        pendingQuoteReadIds = remaining;
        await closeEditQuoteForm(item.id, draft.id);
        void loadQuoteThemeTags();
        if (quotesSearchOpen) {
          void runQuotesSearch(quotesSearchQuery, quotesSearchTag);
          void loadResurfacedQuote({ markSurfaced: false, tag: quotesSearchTag });
        }
      }
      announceActionSuccess(`Updated quote for ${item.title}.`);
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Quote could not be updated.",
      );
      if (!isStale()) {
        editQuoteErrors = { ...editQuoteErrors, [item.id]: message };
      }
      announceActionError(message);
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingQuoteReadIds);
        remaining.delete(item.id);
        pendingQuoteReadIds = remaining;
      }
    }
  }

  async function submitDeleteQuote(
    item: ReadingHistoryItem,
    quote: BookQuote,
  ) {
    if (pendingQuoteReadIds.has(item.id)) return;
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    clearQuoteActionError(item.id);
    const nextPending = new Set(pendingQuoteReadIds);
    nextPending.add(item.id);
    pendingQuoteReadIds = nextPending;

    try {
      const response = await fetch(
        `/api/reading-history/${item.id}/quotes/${quote.id}`,
        {
          method: "DELETE",
          headers: { ...profileHeaders },
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        deleted_id?: number;
        quotes?: BookQuote[];
        quote_count?: number;
        message?: string;
        detail?: string;
      };
      if (!response.ok || !Array.isArray(payload.quotes)) {
        throw new Error(
          payloadErrorMessage(payload, "Quote could not be deleted."),
        );
      }
      const mounted = !isStale();
      applyBookQuotesUpdate(requestCacheKey, item.id, payload.quotes, mounted);
      if (mounted) {
        const remaining = new Set(pendingQuoteReadIds);
        remaining.delete(item.id);
        pendingQuoteReadIds = remaining;
        if (editingQuoteByReadId[item.id]?.id === quote.id) {
          const nextEditing = { ...editingQuoteByReadId };
          delete nextEditing[item.id];
          editingQuoteByReadId = nextEditing;
          clearEditQuoteError(item.id);
        }
        await tick();
        if (typeof document !== "undefined") {
          const fallbackTarget =
            (document.querySelector(
              `[data-book-quotes-section="${item.id}"] [data-edit-book-quote]`,
            ) as HTMLElement | null) ??
            (document.querySelector(
              `[data-add-book-quote="${item.id}"]`,
            ) as HTMLElement | null);
          fallbackTarget?.focus({ preventScroll: true });
        }
        void loadQuoteThemeTags();
        if (quotesSearchOpen) {
          void runQuotesSearch(quotesSearchQuery, quotesSearchTag);
          void loadResurfacedQuote({ markSurfaced: false, tag: quotesSearchTag });
        }
      }
      announceActionSuccess(`Removed quote from ${item.title}.`);
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Quote could not be deleted.",
      );
      if (!isStale()) {
        quoteActionErrors = { ...quoteActionErrors, [item.id]: message };
      }
      announceActionError(message);
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingQuoteReadIds);
        remaining.delete(item.id);
        pendingQuoteReadIds = remaining;
      }
    }
  }

  async function loadQuoteThemeTags() {
    const seq = ++quoteThemeTagsRequestSeq;
    quoteThemeTagsAbortController?.abort();
    const controller = new AbortController();
    quoteThemeTagsAbortController = controller;
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      seq !== quoteThemeTagsRequestSeq ||
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    try {
      const response = await fetch("/api/quotes/tags", {
        headers: { ...profileHeaders },
        signal: controller.signal,
      });
      if (!response.ok) return;
      const payload = (await response.json().catch(() => null)) as {
        tags?: QuoteThemeTagCount[];
      } | null;
      if (isStale() || !payload || !Array.isArray(payload.tags)) return;
      quoteThemeTags = payload.tags.filter(
        (entry): entry is QuoteThemeTagCount =>
          Boolean(entry && typeof entry.tag === "string" && typeof entry.count === "number"),
      );
    } catch {
      // Theme tag suggestions are non-fatal enhancements; keep current list on abort/network error.
    }
  }

  async function runQuotesSearch(
    rawQuery: string,
    rawTag: string = quotesSearchTag,
    rawReviewState: Exclude<BookQuoteReviewStateFilter, "all"> = quotesSearchReviewState,
  ) {
    const seq = ++quotesSearchRequestSeq;
    quotesSearchAbortController?.abort();
    const controller = new AbortController();
    quotesSearchAbortController = controller;
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      seq !== quotesSearchRequestSeq ||
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    quotesSearchState = "loading";
    quotesSearchError = "";

    const params = new URLSearchParams();
    const trimmed = rawQuery.trim();
    if (trimmed) {
      params.set("q", trimmed);
    }
    const trimmedTag = rawTag.trim().toLowerCase();
    if (trimmedTag) {
      params.set("tag", trimmedTag);
    }
    if (rawReviewState) {
      params.set("review_state", rawReviewState);
    }
    params.set("limit", "50");

    try {
      const response = await fetch(`/api/quotes?${params.toString()}`, {
        headers: { ...profileHeaders },
        signal: controller.signal,
      });
      const payload = (await response.json().catch(() => ({}))) as {
        quotes?: BookQuoteSearchResult[];
        total?: number;
        message?: string;
        detail?: string;
      };
      if (!response.ok || !Array.isArray(payload.quotes)) {
        throw new Error(
          payloadErrorMessage(payload, "Quotes could not be searched."),
        );
      }
      if (isStale()) return;
      quotesSearchResults = payload.quotes;
      quotesSearchTotal =
        typeof payload.total === "number"
          ? payload.total
          : payload.quotes.length;
      quotesSearchState = "ready";
    } catch (error) {
      if (controller.signal.aborted || isStale()) return;
      quotesSearchError = clientFetchErrorMessage(
        error,
        "Quotes could not be searched.",
      );
      quotesSearchState = "error";
    }
  }

  function formatQuoteReviewActionAnnouncement(
    action: BookQuoteReviewAction,
    reviewedQuote?: BookQuoteSearchResult | null,
  ): string {
    const state = reviewedQuote?.review_state;
    const expected =
      action === "master" ? "mastered" : action === "archive" ? "archived" : "active";
    if (state && state !== expected) {
      return `Quote was already ${state} and was not changed.`;
    }
    if (action === "master") {
      return "Quote marked as mastered and removed from resurfacing.";
    }
    if (action === "archive") {
      return "Quote archived and removed from resurfacing.";
    }
    const days = reviewedQuote?.review_interval_days;
    if (typeof days === "number" && days > 0) {
      return `Quote scheduled for review in ${days} ${days === 1 ? "day" : "days"}.`;
    }
    return "Quote review schedule updated.";
  }

  // Quote buttons disable or unmount while a request runs, dropping focus to
  // the page. Put it back, unless the reader has already moved elsewhere.
  async function refocusQuoteControl(...selectors: string[]) {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) return;
    for (const selector of selectors) {
      const target = document.querySelector<HTMLElement>(`${selector}:not(:disabled)`);
      if (target) {
        target.focus();
        return;
      }
    }
  }

  async function loadResurfacedQuote(options?: {
    excludeId?: number | null;
    markSurfaced?: boolean;
    tag?: string;
    quoteId?: number | null;
    action?: BookQuoteReviewAction;
  }) {
    const seq = ++resurfacedQuoteRequestSeq;
    resurfacedQuoteAbortController?.abort();
    const controller = new AbortController();
    resurfacedQuoteAbortController = controller;
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      seq !== resurfacedQuoteRequestSeq ||
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const focusedControl = document.activeElement?.closest("[data-rediscover-quote-card]")
      ? document.activeElement
      : null;
    const refocusSelectors = [
      ...(focusedControl?.hasAttribute("data-rediscover-quote-next")
        ? ["[data-rediscover-quote-next]"]
        : []),
      "[data-rediscover-quote-card]",
      "[data-rediscover-quote-empty]",
    ];

    resurfacedQuoteState = "loading";
    resurfacedQuoteError = "";

    const excludeId =
      options?.excludeId && options.excludeId > 0 ? options.excludeId : null;
    const action = options?.action ?? null;
    const quoteId =
      options?.quoteId && options.quoteId > 0 ? options.quoteId : null;
    const isPost = Boolean(options?.markSurfaced) || action !== null;
    const activeTag = (
      options?.tag !== undefined ? options.tag : quotesSearchTag
    )
      .trim()
      .toLowerCase();

    try {
      let response: Response;
      if (isPost) {
        const postBody: Record<string, unknown> = {};
        if (excludeId !== null) {
          postBody.exclude_id = excludeId;
        }
        if (activeTag) {
          postBody.tag = activeTag;
        }
        if (action !== null && quoteId !== null) {
          postBody.quote_id = quoteId;
          postBody.action = action;
          // Lets the engine ignore a rating from an out-of-date card.
          if (resurfacedQuote?.id === quoteId) {
            postBody.review_count = resurfacedQuote.review_count ?? 0;
          }
        }
        response = await fetch("/api/quotes/resurface", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify(postBody),
          signal: controller.signal,
        });
      } else {
        const params = new URLSearchParams();
        if (excludeId !== null) {
          params.set("exclude_id", String(excludeId));
        }
        if (activeTag) {
          params.set("tag", activeTag);
        }
        const qs = params.toString();
        const url = qs ? `/api/quotes/resurface?${qs}` : "/api/quotes/resurface";
        response = await fetch(url, {
          headers: { ...profileHeaders },
          signal: controller.signal,
        });
      }
      const payload = (await response.json().catch(() => ({}))) as {
        quote?: BookQuoteSearchResult | null;
        total?: number;
        due_count?: number;
        retired_count?: number;
        mastered_count?: number;
        archived_count?: number;
        is_due?: boolean;
        next_due_at?: string;
        reviewed_quote?: BookQuoteSearchResult | null;
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Could not load a saved quote."),
        );
      }
      if (isStale()) return;
      resurfacedQuote =
        payload.quote && typeof payload.quote === "object" ? payload.quote : null;
      resurfacedQuoteTotal =
        typeof payload.total === "number"
          ? payload.total
          : resurfacedQuote
            ? 1
            : 0;
      resurfacedQuoteDueCount =
        typeof payload.due_count === "number"
          ? payload.due_count
          : resurfacedQuoteTotal;
      resurfacedQuoteMasteredCount =
        typeof payload.mastered_count === "number" ? payload.mastered_count : 0;
      resurfacedQuoteArchivedCount =
        typeof payload.archived_count === "number" ? payload.archived_count : 0;
      resurfacedQuoteRetiredCount =
        typeof payload.retired_count === "number"
          ? payload.retired_count
          : resurfacedQuoteMasteredCount + resurfacedQuoteArchivedCount;
      resurfacedQuoteIsDue =
        typeof payload.is_due === "boolean"
          ? payload.is_due
          : Boolean(resurfacedQuote && resurfacedQuoteDueCount > 0);
      resurfacedQuoteNextDueAt = payload.next_due_at ?? null;
      if (action !== null) {
        previewUpcomingQuote = false;
        announceActionSuccess?.(
          formatQuoteReviewActionAnnouncement(action, payload.reviewed_quote),
        );
        if (quotesSearchOpen) {
          void runQuotesSearch(
            quotesSearchQuery,
            quotesSearchTag,
            quotesSearchReviewState,
          );
        }
      }
      resurfacedQuoteState = "ready";
    } catch (error) {
      if (controller.signal.aborted || isStale()) return;
      resurfacedQuoteError = clientFetchErrorMessage(
        error,
        "Could not load a saved quote.",
      );
      resurfacedQuoteState = "error";
    }
    if (focusedControl) await refocusQuoteControl(...refocusSelectors);
  }

  function selectQuotesThemeTag(tag: string) {
    const normalized = tag.trim().toLowerCase();
    const nextTag = normalized && quotesSearchTag === normalized ? "" : normalized;
    quotesSearchTag = nextTag;
    previewUpcomingQuote = false;
    void runQuotesSearch(quotesSearchQuery, nextTag, quotesSearchReviewState);
    void loadResurfacedQuote({ markSurfaced: false, tag: nextTag });
  }

  function selectQuotesReviewState(
    nextState: Exclude<BookQuoteReviewStateFilter, "all">,
  ) {
    quotesSearchReviewState = nextState;
    void runQuotesSearch(quotesSearchQuery, quotesSearchTag, nextState);
  }

  async function restoreQuoteToActive(match: BookQuoteSearchResult) {
    if (restoringQuoteId !== null) return;
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    restoringQuoteId = match.id;
    try {
      const response = await fetch(
        `/api/reading-history/${match.read_id}/quotes/${match.id}`,
        {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify({ review_state: "active" }),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        quote?: BookQuote;
        quotes?: BookQuote[];
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Quote could not be restored."),
        );
      }
      if (
        generation !== readingHistoryGeneration ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      if (Array.isArray(payload.quotes)) {
        applyBookQuotesUpdate(requestCacheKey, match.read_id, payload.quotes, true);
      }
      announceActionSuccess?.("Quote restored to active review.");
      void runQuotesSearch(
        quotesSearchQuery,
        quotesSearchTag,
        quotesSearchReviewState,
      );
      void loadResurfacedQuote({ markSurfaced: false, tag: quotesSearchTag });
      void refocusQuoteControl(
        `[data-quotes-review-state-chip="${quotesSearchReviewState}"]`,
      );
    } catch (error) {
      if (
        generation !== readingHistoryGeneration ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      announceActionError?.(
        clientFetchErrorMessage(error, "Quote could not be restored."),
      );
    } finally {
      if (restoringQuoteId === match.id) {
        restoringQuoteId = null;
        // After a failure the button is still there and enabled again.
        void refocusQuoteControl(`[data-restore-quote="${match.id}"]`);
      }
    }
  }

  async function toggleQuotesSearchPanel() {
    quotesSearchOpen = !quotesSearchOpen;
    if (quotesSearchOpen) {
      void loadQuoteThemeTags();
      if (quotesSearchState === "idle") {
        void runQuotesSearch(
          quotesSearchQuery,
          quotesSearchTag,
          quotesSearchReviewState,
        );
      }
      if (resurfacedQuoteState === "idle") {
        void loadResurfacedQuote({ markSurfaced: false, tag: quotesSearchTag });
      }
      await tick();
      if (typeof document !== "undefined") {
        document.getElementById("reading-history-quotes-search")?.focus();
      }
    } else {
      quotesSearchAbortController?.abort();
      resurfacedQuoteAbortController?.abort();
      quoteThemeTagsAbortController?.abort();
      await tick();
      if (typeof document !== "undefined") {
        (
          document.querySelector(
            "[data-reading-history-quotes-search-toggle]",
          ) as HTMLElement | null
        )?.focus({ preventScroll: true });
      }
    }
  }

  function clearQuotesSearch() {
    const hadTag = Boolean(quotesSearchTag);
    quotesSearchQuery = "";
    quotesSearchTag = "";
    quotesSearchReviewState = "";
    quotesExportError = "";
    previewUpcomingQuote = false;
    void runQuotesSearch("", "", "");
    if (hadTag) {
      void loadResurfacedQuote({ markSurfaced: false, tag: "" });
    }
    if (typeof document !== "undefined") {
      document.getElementById("reading-history-quotes-search")?.focus();
    }
  }

  async function downloadQuotesExport(options: {
    format: BookQuoteExportFormat;
    q?: string;
    tag?: string;
    reviewState?: Exclude<BookQuoteReviewStateFilter, "all">;
    readId?: number;
    bookTitle?: string;
  }) {
    if (typeof window === "undefined" || quotesExportPending !== null) return;
    const pendingKey =
      options.readId !== undefined
        ? `book:${options.readId}:${options.format}`
        : `search:${options.format}`;
    quotesExportPending = pendingKey;
    if (options.readId !== undefined) {
      const nextErrors = { ...quoteActionErrors };
      delete nextErrors[options.readId];
      quoteActionErrors = nextErrors;
    } else {
      quotesExportError = "";
    }

    const endpoint = buildQuotesExportUrl({
      format: options.format,
      q: options.q,
      readId: options.readId,
      tag: options.tag,
      reviewState: options.reviewState,
    });
    const formatLabel = options.format === "csv" ? "CSV" : "Markdown";
    const fallbackErrorMessage = options.bookTitle
      ? `Could not export quotes for ${options.bookTitle} as ${formatLabel}.`
      : `Could not export quotes as ${formatLabel}.`;

    try {
      const response = await fetch(endpoint, {
        headers: { ...profileHeaders },
      });
      if (!response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          message?: unknown;
          detail?: unknown;
        };
        throw new Error(payloadErrorMessage(payload, fallbackErrorMessage));
      }
      const blob = await response.blob();
      const disposition = response.headers.get("content-disposition") ?? "";
      const filenameMatch = /filename="?([^";]+)"?/i.exec(disposition);
      const fallbackDate = new Date().toISOString().slice(0, 10);
      const fallbackExt = options.format === "csv" ? "csv" : "md";
      const filename =
        filenameMatch?.[1]?.trim() ||
        `bookward-quotes-${fallbackDate}.${fallbackExt}`;

      if (
        typeof URL !== "undefined" &&
        typeof URL.createObjectURL === "function"
      ) {
        const objectUrl = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = objectUrl;
        link.download = filename;
        link.style.display = "none";
        document.body.appendChild(link);
        try {
          link.click();
        } finally {
          link.remove();
          URL.revokeObjectURL(objectUrl);
        }
      }

      const successMessage = options.bookTitle
        ? `Exported quotes for ${options.bookTitle} as ${formatLabel}.`
        : `Exported matching quotes as ${formatLabel}.`;
      announceActionSuccess?.(successMessage);
    } catch (error) {
      const message = clientFetchErrorMessage(error, fallbackErrorMessage);
      if (options.readId !== undefined) {
        quoteActionErrors = { ...quoteActionErrors, [options.readId]: message };
      } else {
        quotesExportError = message;
      }
      announceActionError?.(message);
    } finally {
      if (quotesExportPending === pendingKey) {
        quotesExportPending = null;
      }
    }
  }

  async function openSeriesNoteEditor(series: StartedSeriesSummaryItem) {
    if (seriesNoteSavingKey) return;
    if (editingSeriesNoteKey === series.series_key) {
      await closeSeriesNoteEditor(series.series_key);
      return;
    }
    editingSeriesNoteKey = series.series_key;
    seriesNoteDraft = series.note ?? "";
    seriesNoteError = "";
    await tick();
    if (typeof document !== "undefined") {
      document
        .getElementById(`started-series-note-input-${series.series_key}`)
        ?.focus();
    }
  }

  async function closeSeriesNoteEditor(seriesKey?: string) {
    if (seriesNoteSavingKey) return;
    const targetKey = seriesKey ?? editingSeriesNoteKey;
    editingSeriesNoteKey = null;
    seriesNoteDraft = "";
    seriesNoteError = "";
    if (targetKey) {
      await tick();
      if (typeof document !== "undefined") {
        (
          document.querySelector(
            `[data-started-series-note-toggle="${CSS.escape(targetKey)}"]`,
          ) as HTMLElement | null
        )?.focus({ preventScroll: true });
      }
    }
  }

  async function saveSeriesNote(
    series: StartedSeriesSummaryItem,
    nextRawNote?: string,
  ) {
    if (seriesNoteSavingKey) return;
    const rawValue = nextRawNote !== undefined ? nextRawNote : seriesNoteDraft;
    const parsed = parseEntityNote(rawValue);
    if (!parsed.ok) {
      seriesNoteError = parsed.message;
      await tick();
      document
        .getElementById(`started-series-note-input-${series.series_key}`)
        ?.focus();
      return;
    }

    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    seriesNoteSavingKey = series.series_key;
    seriesNoteError = "";

    try {
      const response = await fetch("/api/entity-notes", {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          entity_type: "series",
          entity_key: series.series_key,
          display_name: series.display_name,
          note: parsed.value,
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        note?: string;
        updated_at?: string | null;
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Series note could not be saved."),
        );
      }
      if (isStale()) return;
      const savedNote =
        typeof payload.note === "string" ? payload.note : parsed.value;
      const savedUpdatedAt =
        typeof payload.updated_at === "string" ? payload.updated_at : null;
      startedSeries = startedSeries.map((entry) =>
        entry.series_key === series.series_key
          ? {
              ...entry,
              note: savedNote,
              note_updated_at: savedUpdatedAt,
            }
          : entry,
      );
      seriesNoteSavingKey = null;
      editingSeriesNoteKey = null;
      seriesNoteDraft = "";
      await tick();
      if (typeof document !== "undefined") {
        (
          document.querySelector(
            `[data-started-series-note-toggle="${CSS.escape(series.series_key)}"]`,
          ) as HTMLElement | null
        )?.focus({ preventScroll: true });
      }
      announceActionSuccess(
        savedNote
          ? `Saved note for ${series.display_name}.`
          : `Cleared note for ${series.display_name}.`,
      );
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Series note could not be saved.",
      );
      if (!isStale()) {
        seriesNoteError = message;
        seriesNoteSavingKey = null;
      }
      announceActionError(message);
    }
  }

  function formatQuoteImportSource(source: QuoteImportSource): string {
    switch (source) {
      case "readwise_csv":
        return "Readwise CSV";
      case "kobo_sqlite":
        return "Kobo SQLite";
      case "kobo_text":
        return "Kobo text export";
      case "kobo_json":
        return "Kobo JSON export";
      case "apple_books_sqlite":
        return "Apple Books SQLite";
      case "koreader_json":
        return "KOReader JSON";
      case "koreader_markdown":
        return "KOReader Markdown";
      case "kindle_clippings":
      default:
        return "Kindle My Clippings.txt";
    }
  }

  function clearQuotesImport() {
    quotesImportAbortController?.abort();
    quotesImportAbortController = null;
    quotesImportRequestSeq += 1;
    quotesImportFiles = [];
    quotesImportFileName = "";
    quotesImportState = "idle";
    quotesImportError = "";
    quotesImportPreview = null;
    quotesImportResult = null;
    if (quotesImportInputEl) {
      quotesImportInputEl.value = "";
    }
  }

  async function toggleQuotesImportPanel() {
    quotesImportOpen = !quotesImportOpen;
    if (quotesImportOpen) {
      await tick();
      quotesImportInputEl?.focus();
    } else {
      quotesImportAbortController?.abort();
      await tick();
      if (typeof document !== "undefined") {
        (
          document.querySelector(
            "[data-reading-history-quotes-import-toggle]",
          ) as HTMLElement | null
        )?.focus({ preventScroll: true });
      }
    }
  }

  async function refreshReadingHistoryAfterQuoteImport() {
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    try {
      const response = await fetch("/api/reading-history", {
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as {
        items?: ReadingHistoryItem[];
      };
      if (
        !response.ok ||
        !Array.isArray(payload.items) ||
        generation !== readingHistoryGeneration ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      const quotesById = new Map(
        payload.items.map((item) => [
          item.id,
          {
            quotes: Array.isArray(item.quotes) ? item.quotes : [],
            quote_count:
              typeof item.quote_count === "number"
                ? item.quote_count
                : Array.isArray(item.quotes)
                  ? item.quotes.length
                  : 0,
          },
        ]),
      );
      readingHistory = readingHistory.map((row) => {
        const updated = quotesById.get(row.id);
        return updated
          ? { ...row, quotes: updated.quotes, quote_count: updated.quote_count }
          : row;
      });
      syncCacheSnapshot();
      notifyCachedReadingHistoryItems(requestCacheKey);
    } catch {
      // Non-fatal: quotes were committed; user can still reload if refresh failed.
    }
  }

  function buildQuotesImportFormData(files: File[]): FormData {
    const body = new FormData();
    if (files.length === 1) {
      body.set("file", files[0], files[0].name);
    } else {
      for (const file of files) {
        body.append("files", file, file.name);
      }
    }
    return body;
  }

  async function previewQuotesImport(files: File[]) {
    const seq = ++quotesImportRequestSeq;
    quotesImportAbortController?.abort();
    const controller = new AbortController();
    quotesImportAbortController = controller;
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      seq !== quotesImportRequestSeq ||
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    quotesImportFiles = files;
    quotesImportFileName = files.map((file) => file.name).join(" + ");
    quotesImportState = "previewing";
    quotesImportError = "";
    quotesImportPreview = null;
    quotesImportResult = null;

    if (files.length === 0 || files.some((file) => file.size === 0)) {
      quotesImportError = "The selected file is empty.";
      quotesImportState = "error";
      return;
    }
    if (files.length > MAX_QUOTE_IMPORT_FILES) {
      quotesImportError =
        "Select at most two files (for example, paired Apple Books AEAnnotation and BKLibrary SQLite files).";
      quotesImportState = "error";
      return;
    }
    const totalBytes = files.reduce((sum, file) => sum + file.size, 0);
    if (totalBytes > MAX_QUOTE_IMPORT_BYTES) {
      quotesImportError = "Highlights file is larger than 10 MB.";
      quotesImportState = "error";
      return;
    }

    const body = buildQuotesImportFormData(files);

    try {
      const response = await fetch("/api/quotes/import/preview", {
        method: "POST",
        headers: { ...profileHeaders },
        body,
        signal: controller.signal,
      });
      const payload = (await response.json().catch(() => ({}))) as
        | QuoteImportPreviewResponse
        | { message?: string; detail?: string };
      if (!response.ok || !("source" in payload)) {
        throw new Error(
          payloadErrorMessage(
            payload as { message?: string; detail?: string },
            "Highlights file could not be previewed.",
          ),
        );
      }
      if (isStale()) return;
      quotesImportPreview = payload;
      quotesImportState = "ready";
    } catch (error) {
      if (controller.signal.aborted || isStale()) return;
      quotesImportError = clientFetchErrorMessage(
        error,
        "Highlights file could not be previewed.",
      );
      quotesImportState = "error";
    }
  }

  function handleQuotesImportFileChange(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const files = Array.from(input.files ?? []);
    if (files.length === 0) {
      clearQuotesImport();
      return;
    }
    void previewQuotesImport(files);
  }

  async function confirmQuotesImport() {
    const files = quotesImportFiles;
    if (files.length === 0 || quotesImportState === "committing") return;
    const seq = ++quotesImportRequestSeq;
    quotesImportAbortController?.abort();
    const controller = new AbortController();
    quotesImportAbortController = controller;
    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      seq !== quotesImportRequestSeq ||
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    quotesImportState = "committing";
    quotesImportError = "";

    const body = buildQuotesImportFormData(files);

    try {
      const response = await fetch("/api/quotes/import", {
        method: "POST",
        headers: { ...profileHeaders },
        body,
        signal: controller.signal,
      });
      const payload = (await response.json().catch(() => ({}))) as
        | QuoteImportCommitResponse
        | { message?: string; detail?: string };
      if (!response.ok || !("imported" in payload)) {
        throw new Error(
          payloadErrorMessage(
            payload as { message?: string; detail?: string },
            "Highlights could not be imported.",
          ),
        );
      }
      if (isStale()) return;
      quotesImportResult = payload;
      quotesImportPreview = null;
      quotesImportState = "done";

      await refreshReadingHistoryAfterQuoteImport();
      void loadQuoteThemeTags();
      if (quotesSearchOpen || quotesSearchState === "ready") {
        void runQuotesSearch(quotesSearchQuery);
      }

      const summaryParts: string[] = [];
      if (payload.imported > 0) {
        summaryParts.push(
          `Imported ${payload.imported} ${payload.imported === 1 ? "quote" : "quotes"}`,
        );
      }
      if (payload.notes_merged > 0) {
        summaryParts.push(
          `merged ${payload.notes_merged} ${payload.notes_merged === 1 ? "note" : "notes"}`,
        );
      }
      announceActionSuccess(
        summaryParts.length > 0
          ? `${summaryParts.join(" and ")}.`
          : "No new quotes needed importing.",
      );
    } catch (error) {
      if (controller.signal.aborted || isStale()) return;
      const message = clientFetchErrorMessage(
        error,
        "Highlights could not be imported.",
      );
      quotesImportError = message;
      quotesImportState = "error";
      announceActionError(message);
    }
  }

  async function jumpToQuoteBook(readId: number) {
    const nextOpen = new Set(openBookQuotesIds);
    nextOpen.add(readId);
    openBookQuotesIds = nextOpen;

    if (!filteredReadingHistory.some((entry) => entry.id === readId)) {
      resetAllReadingHistoryFilters();
      await tick();
    }
    ensureReadHistoryItemVisible(readId);
    await tick();
    await openReadDetails(readId);
    if (typeof document !== "undefined") {
      const target = document.querySelector(
        `[data-book-quotes-toggle="${readId}"]`,
      ) as HTMLElement | null;
      target?.scrollIntoView({ behavior: "smooth", block: "center" });
      target?.focus({ preventScroll: true });
    }
  }

  async function loadReadingAnniversaries(
    windowMode: "day" | "week" = anniversariesWindow,
    options: { fromRetry?: boolean } = {},
  ) {
    const wasError = anniversariesState === "error";
    const focusContext =
      options.fromRetry || wasError ? captureRetryFocusContext() : null;
    const seq = ++anniversariesRequestSeq;
    anniversariesAbortController?.abort();
    const controller = new AbortController();
    anniversariesAbortController = controller;
    const requestCacheKey = activeCacheKey;
    anniversariesWindow = windowMode;
    anniversariesState = "loading";
    anniversariesError = "";

    const params = new URLSearchParams({
      date: formatLocalIsoDate(),
      window: windowMode,
    });

    try {
      const response = await fetch(`/api/reads/anniversaries?${params.toString()}`, {
        headers: { ...profileHeaders },
        signal: controller.signal,
      });
      if (
        controller.signal.aborted ||
        seq !== anniversariesRequestSeq ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      const payload = (await response.json().catch(() => ({}))) as {
        items?: unknown[];
        message?: string;
        detail?: string;
      };
      if (
        controller.signal.aborted ||
        seq !== anniversariesRequestSeq ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Could not load reading anniversaries. Please try again.",
          ),
        );
      }
      const items: ReadingAnniversaryEntry[] = Array.isArray(payload.items)
        ? payload.items
            .filter(
              (entry): entry is Record<string, unknown> =>
                Boolean(entry) && typeof entry === "object",
            )
            .map((entry) => ({
              completion_id: Number(entry.completion_id ?? 0),
              read_id: Number(entry.read_id ?? 0),
              title: String(entry.title ?? ""),
              author: String(entry.author ?? ""),
              read_at: String(entry.read_at ?? ""),
              anniversary_date: String(entry.anniversary_date ?? ""),
              day_offset: Number(entry.day_offset ?? 0),
              years_ago: Number(entry.years_ago ?? 0),
              rating:
                typeof entry.rating === "number" && Number.isFinite(entry.rating)
                  ? entry.rating
                  : null,
              review_excerpt: String(entry.review_excerpt ?? ""),
            }))
        : [];
      anniversariesItems = items;
      anniversariesError = "";
      if (windowMode === "week") {
        anniversariesHasWeekMatches = items.length > 0;
      } else if (items.length > 0) {
        anniversariesHasWeekMatches = true;
      }
      anniversariesState = "ready";
      if (focusContext) {
        await tick();
        if (options.fromRetry || isDocumentFocusLost(focusContext.doc)) {
          reconcileRetryFocusAfterUpdate({
            context: focusContext,
            outcome: "ready",
            retryTargets: "[data-reading-anniversaries-retry]",
            recoveryTargets: ANNIVERSARIES_RECOVERY_TARGETS,
          });
        }
      }
    } catch (error) {
      if (
        controller.signal.aborted ||
        seq !== anniversariesRequestSeq ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      anniversariesItems = [];
      anniversariesError = clientFetchErrorMessage(
        error,
        "Could not load reading anniversaries. Please try again.",
      );
      anniversariesState = "error";
      if (focusContext) {
        await tick();
        if (options.fromRetry || isDocumentFocusLost(focusContext.doc)) {
          reconcileRetryFocusAfterUpdate({
            context: focusContext,
            outcome: "error",
            retryTargets: "[data-reading-anniversaries-retry]",
            recoveryTargets: ANNIVERSARIES_RECOVERY_TARGETS,
          });
        }
      }
    }
  }

  async function jumpToAnniversaryBook(readId: number) {
    if (!filteredReadingHistory.some((entry) => entry.id === readId)) {
      resetAllReadingHistoryFilters();
      await tick();
    }
    ensureReadHistoryItemVisible(readId);
    await tick();
    await openReadDetails(readId);
  }

  function getItemCompletions(item: ReadingHistoryItem): ReadCompletion[] {
    if (Array.isArray(item.completions) && item.completions.length > 0) {
      return item.completions;
    }
    return [
      {
        id: 0,
        read_id: item.id,
        read_at: item.read_at,
        rating: item.rating,
        review: item.review ?? "",
        source: item.source,
        created_at: item.created_at,
      },
    ];
  }

  function toggleReadHistoryPanel(readId: number) {
    const next = new Set(openReadHistoryIds);
    if (next.has(readId)) {
      next.delete(readId);
    } else {
      next.add(readId);
    }
    openReadHistoryIds = next;
  }

  async function openNewReadthroughForm(item: ReadingHistoryItem) {
    const nextOpenHistory = new Set(openReadHistoryIds);
    nextOpenHistory.add(item.id);
    openReadHistoryIds = nextOpenHistory;

    const nextOpenForm = new Set(openNewReadthroughIds);
    nextOpenForm.add(item.id);
    openNewReadthroughIds = nextOpenForm;

    if (!Object.prototype.hasOwnProperty.call(newReadthroughDrafts, item.id)) {
      newReadthroughDrafts = {
        ...newReadthroughDrafts,
        [item.id]: {
          read_at: formatLocalIsoDate(),
          rating: item.rating,
          review: "",
          book_format: "",
          narrator: "",
          audio_minutes_input: "",
          review_dimensions: {},
        },
      };
    }
    clearNewReadthroughError(item.id);
    clearCompletionActionError(item.id);
    await tick();
    if (typeof document !== "undefined") {
      document.getElementById(`new-readthrough-date-${item.id}`)?.focus();
    }
  }

  function closeNewReadthroughForm(readId: number) {
    if (openNewReadthroughIds.has(readId)) {
      const next = new Set(openNewReadthroughIds);
      next.delete(readId);
      openNewReadthroughIds = next;
    }
    if (readId in newReadthroughDrafts) {
      const nextDrafts = { ...newReadthroughDrafts };
      delete nextDrafts[readId];
      newReadthroughDrafts = nextDrafts;
    }
    clearNewReadthroughError(readId);
  }

  function clearNewReadthroughError(readId: number) {
    if (!(readId in newReadthroughErrors)) return;
    const next = { ...newReadthroughErrors };
    delete next[readId];
    newReadthroughErrors = next;
  }

  function clearEditCompletionError(readId: number) {
    if (!(readId in editCompletionErrors)) return;
    const next = { ...editCompletionErrors };
    delete next[readId];
    editCompletionErrors = next;
  }

  function clearCompletionActionError(readId: number) {
    if (!(readId in completionActionErrors)) return;
    const next = { ...completionActionErrors };
    delete next[readId];
    completionActionErrors = next;
  }

  async function openEditCompletionForm(item: ReadingHistoryItem, completion: ReadCompletion) {
    editingCompletionByReadId = {
      ...editingCompletionByReadId,
      [item.id]: {
        id: completion.id,
        read_at: toReadAtInputValue(completion.read_at),
        rating: completion.rating,
        review: completion.review ?? "",
        book_format: normalizeBookFormat(completion.book_format) ?? "",
        narrator: completion.narrator ?? "",
        audio_minutes_input: formatAudioDuration(completion.audio_minutes),
        review_dimensions: normalizeReviewDimensions(completion.review_dimensions),
      },
    };
    clearEditCompletionError(item.id);
    clearCompletionActionError(item.id);
    await tick();
    if (typeof document !== "undefined") {
      document.getElementById(`edit-completion-date-${item.id}-${completion.id}`)?.focus();
    }
  }

  function closeEditCompletionForm(readId: number) {
    if (readId in editingCompletionByReadId) {
      const next = { ...editingCompletionByReadId };
      delete next[readId];
      editingCompletionByReadId = next;
    }
    clearEditCompletionError(readId);
  }

  function deriveLatestCompletionReadAt(
    completions: ReadonlyArray<{ id: number; read_at: string | null }>,
  ): string | null {
    let best: { id: number; read_at: string | null } | null = null;
    for (const entry of completions) {
      if (!entry.read_at?.trim()) continue;
      if (!best || compareRecentReadsOrder(entry, best) < 0) {
        best = entry;
      }
    }
    return best?.read_at ?? null;
  }

  function applyCommittedCompletionItem(
    requestCacheKey: object,
    item: ReadingHistoryItem,
    committedItem: ReadingHistoryItem,
    jobId: string | null | undefined,
    actionKey: string,
    trackedSeq?: number,
    options?: {
      mounted?: boolean;
      ratingEdited?: boolean;
      previousOptimisticReadAt?: string | null;
    },
  ) {
    const mounted = options?.mounted ?? true;
    const ratingEdited = options?.ratingEdited ?? true;
    const shouldPatchRating =
      ratingEdited ||
      (committedItem.rating !== undefined && committedItem.rating !== item.rating);
    const patch: Partial<ReadingHistoryItem> = {
      read_at: committedItem.read_at,
      ...(shouldPatchRating ? { rating: committedItem.rating } : {}),
      ...(committedItem.review !== undefined
        ? { review: committedItem.review ?? "" }
        : {}),
      ...(committedItem.book_format !== undefined
        ? { book_format: normalizeBookFormat(committedItem.book_format) }
        : {}),
      ...(committedItem.narrator !== undefined
        ? { narrator: normalizeContributorCredit(committedItem.narrator) }
        : {}),
      ...(committedItem.audio_minutes !== undefined
        ? { audio_minutes: normalizeAudioMinutes(committedItem.audio_minutes) }
        : {}),
      ...(committedItem.review_dimensions !== undefined
        ? {
            review_dimensions: normalizeReviewDimensions(
              committedItem.review_dimensions,
            ),
          }
        : {}),
      source: committedItem.source || item.source,
      ...(committedItem.completions !== undefined
        ? { completions: committedItem.completions }
        : {}),
    };
    markCachedReadingHistoryItem(requestCacheKey, item.id, patch);
    if (mounted) {
      readingHistory = readingHistory.map((entry) =>
        entry.id === item.id ? { ...entry, ...patch } : entry,
      );
    }
    if (shouldPatchRating && committedItem.rating !== item.rating) {
      onHistoryItemRated?.(item.id, committedItem.rating);
    }
    if (
      committedItem.read_at !== item.read_at ||
      committedItem.source !== item.source ||
      (options?.previousOptimisticReadAt !== undefined &&
        committedItem.read_at !== options.previousOptimisticReadAt)
    ) {
      onHistoryItemDateChanged?.(item.id, {
        read_at: committedItem.read_at,
        ...(committedItem.source ? { source: committedItem.source } : {}),
      });
    }
    const needsScoreRefresh =
      Boolean(jobId) ||
      committedItem.read_at !== item.read_at ||
      (shouldPatchRating && committedItem.rating !== item.rating);
    if (needsScoreRefresh) {
      if (mounted) {
        invalidateReadingHistoryScores();
      } else {
        markCachedReadingHistoryScoreRefreshNeeded(requestCacheKey);
      }
    }
    if (jobId) {
      onScoreJobQueued?.(actionKey, { job_id: jobId }, trackedSeq);
    }
  }

  async function submitNewReadthrough(item: ReadingHistoryItem) {
    if (pendingCompletionReadIds.has(item.id)) return;
    const draft = newReadthroughDrafts[item.id] ?? {
      read_at: "",
      rating: null,
      review: "",
      book_format: "" as const,
      narrator: "",
      audio_minutes_input: "",
      review_dimensions: {},
    };
    onRefreshToday?.();
    const timeZone = resolveBrowserTimeZone() || browserTimeZone;
    const rawDate = draft.read_at.trim();
    const parsedDate =
      rawDate === ""
        ? ({ ok: true, value: null } as const)
        : parseOptionalReadAtInput(rawDate, timeZone);
    const doc = typeof document !== "undefined" ? document : null;
    if (!parsedDate.ok) {
      newReadthroughErrors = {
        ...newReadthroughErrors,
        [item.id]: parsedDate.message,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      const fieldContainer = doc?.querySelector(
        `[data-new-readthrough-form="${item.id}"]`,
      ) as HTMLFormElement | null;
      if (!focusFirstInvalidControl(fieldContainer)) {
        doc
          ?.getElementById(`new-readthrough-date-${item.id}`)
          ?.focus({ preventScroll: true });
      }
      return;
    }
    const normalizedNote = normalizeReadReview(draft.review);
    if (normalizedNote.length > MAX_READ_REVIEW_LENGTH) {
      newReadthroughErrors = {
        ...newReadthroughErrors,
        [item.id]: REVIEW_LENGTH_VALIDATION_MESSAGE,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      doc
        ?.getElementById(`new-readthrough-note-${item.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedAudio = parseAudioDurationInput(draft.audio_minutes_input);
    if (!parsedAudio.ok) {
      newReadthroughErrors = {
        ...newReadthroughErrors,
        [item.id]: parsedAudio.message,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      doc
        ?.getElementById(`new-readthrough-audio-${item.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const normalizedFormat = normalizeBookFormat(draft.book_format);
    const normalizedNarrator = normalizeContributorCredit(draft.narrator);
    const normalizedDimensions = normalizeReviewDimensions(draft.review_dimensions);

    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const actionKey = `reading-history-completion-add-${item.id}`;
    const trackedMutation = beginScoreMutation?.(actionKey);

    clearNewReadthroughError(item.id);
    clearCompletionActionError(item.id);
    const nextPending = new Set(pendingCompletionReadIds);
    nextPending.add(item.id);
    pendingCompletionReadIds = nextPending;

    try {
      const response = await fetch(`/api/reading-history/${item.id}/completions`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          read_at: parsedDate.value ?? null,
          rating: draft.rating,
          review: normalizedNote,
          ...(normalizedFormat !== null ? { book_format: normalizedFormat } : {}),
          ...(normalizedNarrator !== null ? { narrator: normalizedNarrator } : {}),
          ...(parsedAudio.value !== null ? { audio_minutes: parsedAudio.value } : {}),
          ...(hasReviewDimensions(normalizedDimensions)
            ? { review_dimensions: normalizedDimensions }
            : {}),
          ...(timeZone ? { timezone: timeZone } : {}),
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        completion?: ReadCompletion;
        item?: ReadingHistoryItem;
        job_id?: string | null;
        message?: string;
        detail?: string;
      };
      if (!response.ok || !payload.item) {
        throw new Error(
          payloadErrorMessage(payload, "Readthrough could not be saved."),
        );
      }
      const mounted = !isStale();
      applyCommittedCompletionItem(
        requestCacheKey,
        item,
        payload.item,
        payload.job_id,
        actionKey,
        trackedMutation?.seq,
        { mounted, ratingEdited: draft.rating !== null },
      );
      if (mounted) {
        closeNewReadthroughForm(item.id);
      }
      announceActionSuccess(`Added readthrough for ${item.title}.`);
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Readthrough could not be saved.",
      );
      if (!isStale()) {
        newReadthroughErrors = {
          ...newReadthroughErrors,
          [item.id]: message,
        };
      }
      announceActionError(formatDateRollbackError(item.title, error));
    } finally {
      trackedMutation?.finish();
      if (!isStale()) {
        const remaining = new Set(pendingCompletionReadIds);
        remaining.delete(item.id);
        pendingCompletionReadIds = remaining;
      }
    }
  }

  async function submitEditCompletion(item: ReadingHistoryItem) {
    if (pendingCompletionReadIds.has(item.id)) return;
    const draft = editingCompletionByReadId[item.id];
    if (!draft) return;

    onRefreshToday?.();
    const timeZone = resolveBrowserTimeZone() || browserTimeZone;
    const rawDate = draft.read_at.trim();
    const parsedDate =
      rawDate === ""
        ? ({ ok: true, value: null } as const)
        : parseOptionalReadAtInput(rawDate, timeZone);
    const doc = typeof document !== "undefined" ? document : null;
    if (!parsedDate.ok) {
      editCompletionErrors = {
        ...editCompletionErrors,
        [item.id]: parsedDate.message,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      const fieldContainer = doc?.querySelector(
        `[data-edit-completion-form="${item.id}:${draft.id}"]`,
      ) as HTMLFormElement | null;
      if (!focusFirstInvalidControl(fieldContainer)) {
        doc
          ?.getElementById(`edit-completion-date-${item.id}-${draft.id}`)
          ?.focus({ preventScroll: true });
      }
      return;
    }
    const normalizedNote = normalizeReadReview(draft.review);
    if (normalizedNote.length > MAX_READ_REVIEW_LENGTH) {
      editCompletionErrors = {
        ...editCompletionErrors,
        [item.id]: REVIEW_LENGTH_VALIDATION_MESSAGE,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      doc
        ?.getElementById(`edit-completion-note-${item.id}-${draft.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const parsedAudio = parseAudioDurationInput(draft.audio_minutes_input);
    if (!parsedAudio.ok) {
      editCompletionErrors = {
        ...editCompletionErrors,
        [item.id]: parsedAudio.message,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      doc
        ?.getElementById(`edit-completion-audio-${item.id}-${draft.id}`)
        ?.focus({ preventScroll: true });
      return;
    }
    const normalizedFormat = normalizeBookFormat(draft.book_format);
    const normalizedNarrator = normalizeContributorCredit(draft.narrator);
    const normalizedDimensions = normalizeReviewDimensions(draft.review_dimensions);

    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const actionKey = `reading-history-completion-edit-${item.id}-${draft.id}`;
    const trackedMutation = beginScoreMutation?.(actionKey);
    const editFormEl = doc?.querySelector(
      `[data-edit-completion-form="${item.id}:${draft.id}"]`,
    );
    const hadFocusInsideForm = Boolean(
      doc?.activeElement && editFormEl?.contains(doc.activeElement),
    );

    const existingCompletions = getItemCompletions(item);
    const originalCompletion = existingCompletions.find((c) => c.id === draft.id);
    const originalFormat = normalizeBookFormat(originalCompletion?.book_format);
    const originalNarrator = normalizeContributorCredit(
      originalCompletion?.narrator,
    );
    const originalAudioMinutes = normalizeAudioMinutes(
      originalCompletion?.audio_minutes,
    );
    const originalDimensions = normalizeReviewDimensions(
      originalCompletion?.review_dimensions,
    );
    const bookFormatChanged = normalizedFormat !== originalFormat;
    const narratorChanged = normalizedNarrator !== originalNarrator;
    const audioMinutesChanged = parsedAudio.value !== originalAudioMinutes;
    const reviewDimensionsChanged = !areReviewDimensionsEqual(
      normalizedDimensions,
      originalDimensions,
    );
    const ratingEdited =
      draft.rating !== (originalCompletion?.rating ?? item.rating);
    const previousReadAt = item.read_at;
    const previousSource = item.source;
    const nextReadAtValue = parsedDate.value ?? null;
    const optimisticCompletions = existingCompletions.map((c) =>
      c.id === draft.id ? { ...c, read_at: nextReadAtValue } : c,
    );
    const optimisticReadAt = deriveLatestCompletionReadAt(optimisticCompletions);
    const didOptimisticallyChangeDate = optimisticReadAt !== previousReadAt;

    clearEditCompletionError(item.id);
    clearCompletionActionError(item.id);
    const nextPending = new Set(pendingCompletionReadIds);
    nextPending.add(item.id);
    pendingCompletionReadIds = nextPending;

    if (didOptimisticallyChangeDate) {
      markCachedReadingHistoryDate(requestCacheKey, item.id, {
        read_at: optimisticReadAt,
      });
      onHistoryItemDateChanged?.(item.id, { read_at: optimisticReadAt });
    }

    let editSucceeded = false;
    try {
      const response = await fetch(
        `/api/reading-history/${item.id}/completions/${draft.id}`,
        {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify({
            read_at: nextReadAtValue,
            rating: draft.rating,
            review: normalizedNote,
            ...(bookFormatChanged ? { book_format: normalizedFormat } : {}),
            ...(narratorChanged ? { narrator: normalizedNarrator } : {}),
            ...(audioMinutesChanged ? { audio_minutes: parsedAudio.value } : {}),
            ...(reviewDimensionsChanged
              ? {
                  review_dimensions: hasReviewDimensions(normalizedDimensions)
                    ? normalizedDimensions
                    : null,
                }
              : {}),
            ...(timeZone ? { timezone: timeZone } : {}),
          }),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        completion?: ReadCompletion;
        item?: ReadingHistoryItem;
        job_id?: string | null;
        message?: string;
        detail?: string;
      };
      if (!response.ok || !payload.item) {
        throw new Error(
          payloadErrorMessage(payload, "Readthrough could not be updated."),
        );
      }
      editSucceeded = true;
      const mounted = !isStale();
      applyCommittedCompletionItem(
        requestCacheKey,
        item,
        payload.item,
        payload.job_id,
        actionKey,
        trackedMutation?.seq,
        {
          mounted,
          ratingEdited,
          previousOptimisticReadAt: didOptimisticallyChangeDate
            ? optimisticReadAt
            : undefined,
        },
      );
      announceActionSuccess(`Updated readthrough for ${item.title}.`);
      if (mounted) {
        closeEditCompletionForm(item.id);
      }
    } catch (error) {
      if (didOptimisticallyChangeDate) {
        markCachedReadingHistoryDate(requestCacheKey, item.id, {
          read_at: previousReadAt,
          source: previousSource,
        });
        onHistoryItemDateChanged?.(item.id, {
          read_at: previousReadAt,
          source: previousSource,
        });
      }
      const message = clientFetchErrorMessage(
        error,
        "Readthrough could not be updated.",
      );
      if (!isStale()) {
        editCompletionErrors = {
          ...editCompletionErrors,
          [item.id]: message,
        };
      }
      announceActionError(formatDateRollbackError(item.title, error));
    } finally {
      trackedMutation?.finish();
      if (!isStale()) {
        const remaining = new Set(pendingCompletionReadIds);
        remaining.delete(item.id);
        pendingCompletionReadIds = remaining;
        if (editSucceeded && hadFocusInsideForm) {
          ensureReadHistoryItemVisible(item.id);
          await tick();
          if (!isStale()) {
            const editBtn = doc?.querySelector(
              `[data-edit-completion="${draft.id}"]`,
            ) as HTMLElement | null;
            const toggleBtn = doc?.querySelector(
              `[data-read-history-toggle="${item.id}"]`,
            ) as HTMLElement | null;
            (editBtn ?? toggleBtn)?.focus({ preventScroll: true });
          }
        }
      }
    }
  }

  async function deleteReadCompletion(
    item: ReadingHistoryItem,
    completion: ReadCompletion,
  ) {
    if (pendingCompletionReadIds.has(item.id)) return;
    const completions = getItemCompletions(item);
    if (completions.length <= 1 || completion.id <= 0) return;

    const requestCacheKey = activeCacheKey;
    const generation = readingHistoryGeneration;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const actionKey = `reading-history-completion-delete-${item.id}-${completion.id}`;
    const trackedMutation = beginScoreMutation?.(actionKey);

    clearCompletionActionError(item.id);
    const nextPending = new Set(pendingCompletionReadIds);
    nextPending.add(item.id);
    pendingCompletionReadIds = nextPending;

    try {
      const response = await fetch(
        `/api/reading-history/${item.id}/completions/${completion.id}`,
        {
          method: "DELETE",
          headers: profileHeaders,
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        deleted_id?: number;
        item?: ReadingHistoryItem;
        job_id?: string | null;
        message?: string;
        detail?: string;
      };
      if (!response.ok || !payload.item) {
        throw new Error(
          payloadErrorMessage(payload, "Readthrough could not be deleted."),
        );
      }
      if (!isStale()) {
        if (editingCompletionByReadId[item.id]?.id === completion.id) {
          closeEditCompletionForm(item.id);
        }
        applyCommittedCompletionItem(
          requestCacheKey,
          item,
          payload.item,
          payload.job_id,
          actionKey,
          trackedMutation?.seq,
        );
        announceActionSuccess(`Removed readthrough for ${item.title}.`);
      }
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Readthrough could not be deleted.",
      );
      if (!isStale()) {
        completionActionErrors = {
          ...completionActionErrors,
          [item.id]: message,
        };
        announceActionError(message);
      }
    } finally {
      trackedMutation?.finish();
      if (!isStale()) {
        const remaining = new Set(pendingCompletionReadIds);
        remaining.delete(item.id);
        pendingCompletionReadIds = remaining;
      }
    }
  }

  function clearReadDateError(id: number) {
    if (!(id in readDateErrors)) return;
    const nextErrors = { ...readDateErrors };
    delete nextErrors[id];
    readDateErrors = nextErrors;
  }

  function clearReadTagError(id: number) {
    if (!(id in readTagErrors)) return;
    const nextErrors = { ...readTagErrors };
    delete nextErrors[id];
    readTagErrors = nextErrors;
  }

  async function openReadTagsEditor(item: ReadingHistoryItem) {
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const nextOpen = new Set(openReadTagsIds);
    nextOpen.add(item.id);
    openReadTagsIds = nextOpen;
    if (!Object.prototype.hasOwnProperty.call(readTagInputs, item.id)) {
      readTagInputs = { ...readTagInputs, [item.id]: "" };
    }
    clearReadTagError(item.id);
    await tick();
    if (
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey ||
      !openReadTagsIds.has(item.id)
    ) {
      return;
    }
    if (typeof document !== "undefined") {
      document.getElementById(`read-tag-input-${item.id}`)?.focus();
    }
  }

  function isFocusInsideReadTagsForm(id: number): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!(active instanceof Element)) return false;
    return Boolean(active.closest(`[data-read-tags-form="${id}"]`));
  }

  function isFocusOnReadTagRemoveButton(id: number, tag: string): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!(active instanceof Element)) return false;
    return active.getAttribute("data-remove-read-tag") === `${id}:${tag}`;
  }

  async function restoreReadTagsFocus(
    id: number,
    options: {
      preferredRemoveTag?: string | null;
      preferAddButton?: boolean;
      expectedGeneration?: number;
      expectedCacheKey?: object;
    } = {},
  ) {
    if (typeof document === "undefined") return;
    const generation = options.expectedGeneration ?? readingHistoryGeneration;
    const requestCacheKey = options.expectedCacheKey ?? activeCacheKey;
    await tick();
    if (
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey
    ) {
      return;
    }
    if (
      document.activeElement &&
      !isDocumentFocusLost(document, document.activeElement)
    ) {
      return;
    }
    const preferredRemoveTag = options.preferredRemoveTag ?? null;
    const findRemoveButtonByTag = () => {
      if (!preferredRemoveTag) return null;
      const expectedAttr = `${id}:${preferredRemoveTag}`;
      return (
        Array.from(
          document.querySelectorAll<HTMLElement>(
            `[data-read-tags-section="${id}"] button[data-remove-read-tag]`,
          ),
        ).find((el) => el.getAttribute("data-remove-read-tag") === expectedAttr) ??
        null
      );
    };
    const findAnyRemoveButton = () => {
      const buttons = Array.from(
        document.querySelectorAll<HTMLElement>(
          `[data-read-tags-section="${id}"] button[data-remove-read-tag]`,
        ),
      );
      if (buttons.length === 0) return null;
      return options.preferAddButton ? buttons[buttons.length - 1] : buttons;
    };
    const cardFocusableFallback = () => {
      const card = document
        .querySelector<HTMLElement>(`[data-read-tags-section="${id}"]`)
        ?.closest<HTMLElement>("[data-book-details]");
      if (!card) return null;
      return Array.from(
        card.querySelectorAll<HTMLElement>(
          'a[href], area[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), iframe, object, embed, summary, [contenteditable="true"], [tabindex]:not([tabindex="-1"])',
        ),
      );
    };
    const targets: FocusTarget[] = options.preferAddButton
      ? [
          `[data-add-read-tag="${id}"]`,
          findAnyRemoveButton,
          cardFocusableFallback,
          "[data-view-heading]",
        ]
      : [
          findRemoveButtonByTag,
          findAnyRemoveButton,
          `[data-add-read-tag="${id}"]`,
          cardFocusableFallback,
          "[data-view-heading]",
        ];
    resolveFocusTarget(targets)?.focus({ preventScroll: true });
  }

  async function closeReadTagsEditor(
    id: number,
    options: {
      restoreFocus?: boolean;
      expectedGeneration?: number;
      expectedCacheKey?: object;
    } = {},
  ) {
    const generation = options.expectedGeneration ?? readingHistoryGeneration;
    const requestCacheKey = options.expectedCacheKey ?? activeCacheKey;
    const shouldRestoreFocus =
      options.restoreFocus ?? isFocusInsideReadTagsForm(id);
    if (openReadTagsIds.has(id)) {
      const nextOpen = new Set(openReadTagsIds);
      nextOpen.delete(id);
      openReadTagsIds = nextOpen;
    }
    if (id in readTagInputs) {
      const nextInputs = { ...readTagInputs };
      delete nextInputs[id];
      readTagInputs = nextInputs;
    }
    clearReadTagError(id);
    if (!shouldRestoreFocus) return;
    await restoreReadTagsFocus(id, {
      preferAddButton: true,
      expectedGeneration: generation,
      expectedCacheKey: requestCacheKey,
    });
  }

  async function persistReadTags(
    item: ReadingHistoryItem,
    nextTags: string[],
    options: {
      successMessage: string;
      closeOnSuccess?: boolean;
      restoreFocus?: boolean;
      preferredRemoveTag?: string | null;
      fallbackRemoveTagOnError?: string | null;
    },
  ) {
    if (pendingReadTagsIds.has(item.id)) return;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const shouldRestoreFocus =
      options.restoreFocus ?? isFocusInsideReadTagsForm(item.id);
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadTagsIds);
    nextPending.add(item.id);
    pendingReadTagsIds = nextPending;
    clearReadTagError(item.id);
    let postFocusAction: "close-editor" | "remove-tag" | "error-input" | "error-remove" | null =
      null;
    try {
      const response = await fetch(`/api/reading-history/${item.id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ tags: nextTags }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: { tags?: string[]; source?: string };
        message?: string;
        detail?: string;
      };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Personal tags could not be saved."),
        );
      }
      const persisted = Array.isArray(payload.item?.tags)
        ? normalizePersonalTags(payload.item.tags)
        : nextTags;
      markCachedReadingHistoryTags(
        requestCacheKey,
        item.id,
        persisted,
        payload.item?.source,
      );
      announceActionSuccess(options.successMessage);
      if (options.closeOnSuccess) {
        if (openReadTagsIds.has(item.id)) {
          const nextOpen = new Set(openReadTagsIds);
          nextOpen.delete(item.id);
          openReadTagsIds = nextOpen;
        }
        if (item.id in readTagInputs) {
          const nextInputs = { ...readTagInputs };
          delete nextInputs[item.id];
          readTagInputs = nextInputs;
        }
        clearReadTagError(item.id);
        if (shouldRestoreFocus) {
          postFocusAction = "close-editor";
        }
      } else {
        if (item.id in readTagInputs) {
          readTagInputs = { ...readTagInputs, [item.id]: "" };
        }
        if (shouldRestoreFocus) {
          postFocusAction = "remove-tag";
        }
      }
    } catch (error) {
      if (isStale()) return;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Personal tags could not be saved.",
      );
      readTagErrors = { ...readTagErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      if (shouldRestoreFocus) {
        postFocusAction = openReadTagsIds.has(item.id)
          ? "error-input"
          : "error-remove";
      }
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadTagsIds);
        remaining.delete(item.id);
        pendingReadTagsIds = remaining;
      }
    }
    if (isStale() || !postFocusAction || typeof document === "undefined") return;
    if (postFocusAction === "close-editor") {
      await restoreReadTagsFocus(item.id, {
        preferAddButton: true,
        expectedGeneration: generation,
        expectedCacheKey: requestCacheKey,
      });
    } else if (postFocusAction === "remove-tag") {
      await restoreReadTagsFocus(item.id, {
        preferredRemoveTag: options.preferredRemoveTag ?? null,
        expectedGeneration: generation,
        expectedCacheKey: requestCacheKey,
      });
    } else if (postFocusAction === "error-input") {
      await tick();
      if (isStale()) return;
      if (
        isFocusInsideReadTagsForm(item.id) ||
        isDocumentFocusLost(document, document.activeElement)
      ) {
        document.getElementById(`read-tag-input-${item.id}`)?.focus();
      }
    } else if (postFocusAction === "error-remove") {
      await restoreReadTagsFocus(item.id, {
        preferredRemoveTag: options.fallbackRemoveTagOnError ?? null,
        expectedGeneration: generation,
        expectedCacheKey: requestCacheKey,
      });
    }
  }

  async function persistReadOwnedAndFormat(
    item: ReadingHistoryItem,
    patch: {
      owned?: boolean;
      book_format?: BookFormat | null;
      narrator?: string | null;
      translator?: string | null;
      original_language?: string | null;
      country?: string | null;
      publisher?: string | null;
      imprint?: string | null;
      audio_minutes?: number | null;
      recommended_by?: string | null;
      shelf_location?: string | null;
      acquisition_source?: string | null;
      acquired_at?: string | null;
      purchase_price?: string | null;
      copy_condition?: CopyCondition | null;
      inventory_status?: InventoryStatus | null;
      last_verified_at?: string | null;
      moods?: BookMood[];
      pace?: BookPace | null;
      review_dimensions?: ReviewDimensions;
      cover_url?: string | null;
    },
  ): Promise<boolean> {
    if (pendingReadMetadataIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadMetadataIds);
    nextPending.add(item.id);
    pendingReadMetadataIds = nextPending;
    if (item.id in readMetadataErrors) {
      const nextErrors = { ...readMetadataErrors };
      delete nextErrors[item.id];
      readMetadataErrors = nextErrors;
    }
    try {
      const response = await fetch(`/api/reading-history/${item.id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(patch),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: {
          owned?: boolean;
          book_format?: BookFormat | null;
          narrator?: string | null;
          translator?: string | null;
          original_language?: string | null;
          country?: string | null;
          publisher?: string | null;
          imprint?: string | null;
          audio_minutes?: number | null;
          recommended_by?: string | null;
          shelf_location?: string | null;
          acquisition_source?: string | null;
          acquired_at?: string | null;
          purchase_price?: string | null;
          copy_condition?: CopyCondition | null;
          inventory_status?: InventoryStatus | null;
          last_verified_at?: string | null;
          moods?: BookMood[];
          pace?: BookPace | null;
          review_dimensions?: ReviewDimensions;
          completions?: ReadCompletion[];
          copies?: unknown;
          copy_count?: number;
          cover_url?: string | null;
        };
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Book metadata could not be saved.",
          ),
        );
      }
      const persistedOwned =
        payload.item?.owned !== undefined
          ? Boolean(payload.item.owned)
          : patch.owned !== undefined
            ? patch.owned
            : Boolean(item.owned);
      const persistedFormat =
        payload.item && "book_format" in payload.item
          ? normalizeBookFormat(payload.item.book_format)
          : patch.book_format !== undefined
            ? patch.book_format
            : normalizeBookFormat(item.book_format);
      const persistedNarrator =
        payload.item && "narrator" in payload.item
          ? normalizeContributorCredit(payload.item.narrator)
          : patch.narrator !== undefined
            ? normalizeContributorCredit(patch.narrator)
            : normalizeContributorCredit(item.narrator);
      const persistedTranslator =
        payload.item && "translator" in payload.item
          ? normalizeContributorCredit(payload.item.translator)
          : patch.translator !== undefined
            ? normalizeContributorCredit(patch.translator)
            : normalizeContributorCredit(item.translator);
      const persistedOriginalLanguage =
        payload.item && "original_language" in payload.item
          ? normalizeOriginalLanguage(payload.item.original_language)
          : patch.original_language !== undefined
            ? normalizeOriginalLanguage(patch.original_language)
            : normalizeOriginalLanguage(item.original_language);
      const persistedCountry =
        payload.item && "country" in payload.item
          ? normalizeCountry(payload.item.country)
          : patch.country !== undefined
            ? normalizeCountry(patch.country)
            : normalizeCountry(item.country);
      const persistedPublisher =
        payload.item && "publisher" in payload.item
          ? normalizePublisher(payload.item.publisher)
          : patch.publisher !== undefined
            ? normalizePublisher(patch.publisher)
            : normalizePublisher(item.publisher);
      const persistedImprint =
        payload.item && "imprint" in payload.item
          ? normalizeImprint(payload.item.imprint)
          : patch.imprint !== undefined
            ? normalizeImprint(patch.imprint)
            : normalizeImprint(item.imprint);
      const persistedAudioMinutes =
        payload.item && "audio_minutes" in payload.item
          ? normalizeAudioMinutes(payload.item.audio_minutes)
          : patch.audio_minutes !== undefined
            ? normalizeAudioMinutes(patch.audio_minutes)
            : normalizeAudioMinutes(item.audio_minutes);
      const persistedRecommendedBy =
        payload.item && "recommended_by" in payload.item
          ? normalizeRecommendedBy(payload.item.recommended_by)
          : patch.recommended_by !== undefined
            ? normalizeRecommendedBy(patch.recommended_by)
            : normalizeRecommendedBy(item.recommended_by);
      const persistedShelfLocation =
        payload.item && "shelf_location" in payload.item
          ? normalizeShelfLocation(payload.item.shelf_location)
          : patch.shelf_location !== undefined
            ? patch.shelf_location
            : normalizeShelfLocation(item.shelf_location);
      const persistedAcquisitionSource =
        payload.item && "acquisition_source" in payload.item
          ? normalizeAcquisitionSource(payload.item.acquisition_source)
          : patch.acquisition_source !== undefined
            ? patch.acquisition_source
            : normalizeAcquisitionSource(item.acquisition_source);
      const persistedAcquiredAt =
        payload.item && "acquired_at" in payload.item
          ? normalizeAcquiredAt(payload.item.acquired_at)
          : patch.acquired_at !== undefined
            ? patch.acquired_at
            : normalizeAcquiredAt(item.acquired_at);
      const persistedPurchasePrice =
        payload.item && "purchase_price" in payload.item
          ? normalizePurchasePrice(payload.item.purchase_price)
          : patch.purchase_price !== undefined
            ? patch.purchase_price
            : normalizePurchasePrice(item.purchase_price);
      const persistedCopyCondition =
        payload.item && "copy_condition" in payload.item
          ? normalizeCopyCondition(payload.item.copy_condition)
          : patch.copy_condition !== undefined
            ? patch.copy_condition
            : normalizeCopyCondition(item.copy_condition);
      const persistedInventoryStatus =
        payload.item && "inventory_status" in payload.item
          ? normalizeInventoryStatus(payload.item.inventory_status)
          : patch.inventory_status !== undefined
            ? patch.inventory_status
            : normalizeInventoryStatus(item.inventory_status);
      const persistedLastVerifiedAt =
        payload.item && "last_verified_at" in payload.item
          ? normalizeLastVerifiedAt(payload.item.last_verified_at)
          : patch.last_verified_at !== undefined
            ? patch.last_verified_at
            : normalizeLastVerifiedAt(item.last_verified_at);
      const persistedMoods =
        payload.item && "moods" in payload.item
          ? normalizeMoods(payload.item.moods)
          : patch.moods !== undefined
            ? normalizeMoods(patch.moods)
            : normalizeMoods(item.moods);
      const persistedPace =
        payload.item && "pace" in payload.item
          ? normalizePace(payload.item.pace)
          : patch.pace !== undefined
            ? normalizePace(patch.pace)
            : normalizePace(item.pace);
      const persistedReviewDimensions =
        payload.item && "review_dimensions" in payload.item
          ? normalizeReviewDimensions(payload.item.review_dimensions)
          : patch.review_dimensions !== undefined
            ? normalizeReviewDimensions(patch.review_dimensions)
            : normalizeReviewDimensions(item.review_dimensions);
      const persistedCoverUrl =
        payload.item && "cover_url" in payload.item
          ? normalizeCoverUrl(payload.item.cover_url)
          : patch.cover_url !== undefined
            ? normalizeCoverUrl(patch.cover_url)
            : normalizeCoverUrl(item.cover_url);
      const persistedCopies = Array.isArray(payload.item?.copies)
        ? normalizeBookCopies(payload.item.copies)
        : undefined;
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        owned: persistedOwned,
        book_format: persistedFormat,
        narrator: persistedNarrator,
        translator: persistedTranslator,
        original_language: persistedOriginalLanguage,
        country: persistedCountry,
        publisher: persistedPublisher,
        imprint: persistedImprint,
        audio_minutes: persistedAudioMinutes,
        recommended_by: persistedRecommendedBy,
        shelf_location: persistedShelfLocation,
        acquisition_source: persistedAcquisitionSource,
        acquired_at: persistedAcquiredAt,
        purchase_price: persistedPurchasePrice,
        copy_condition: persistedCopyCondition,
        inventory_status: persistedInventoryStatus,
        last_verified_at: persistedLastVerifiedAt,
        moods: persistedMoods,
        pace: persistedPace,
        review_dimensions: persistedReviewDimensions,
        cover_url: persistedCoverUrl,
        ...(persistedCopies !== undefined
          ? {
              copies: persistedCopies,
              copy_count:
                typeof payload.item?.copy_count === "number"
                  ? payload.item.copy_count
                  : persistedCopies.length,
            }
          : {}),
      });
      if (patch.country !== undefined) {
        onHistoryCountriesChanged?.([
          { id: item.id, country: persistedCountry },
        ]);
      }
      if (Array.isArray(payload.item?.completions)) {
        const nextCompletions = payload.item.completions;
        markCachedReadingHistoryItem(requestCacheKey, item.id, {
          completions: nextCompletions,
        });
        readingHistory = readingHistory.map((entry) =>
          entry.id === item.id ? { ...entry, completions: nextCompletions } : entry,
        );
      }
      if (patch.cover_url !== undefined) {
        announceActionSuccess(
          patch.cover_url !== null
            ? `Updated cover for ${item.title}.`
            : `Reset cover for ${item.title} to automatic.`,
        );
      } else if (patch.owned !== undefined) {
        announceActionSuccess(
          persistedOwned
            ? `Marked ${item.title} as owned.`
            : `Marked ${item.title} as not owned.`,
        );
      } else if (patch.book_format !== undefined) {
        announceActionSuccess(
          persistedFormat
            ? `Updated format for ${item.title} to ${persistedFormat}.`
            : `Cleared format for ${item.title}.`,
        );
      } else if (
        patch.inventory_status !== undefined ||
        patch.last_verified_at !== undefined
      ) {
        announceActionSuccess(
          persistedInventoryStatus === "present"
            ? `Verified ${item.title} present on shelf.`
            : persistedInventoryStatus === "missing"
              ? `Marked ${item.title} missing from shelf.`
              : `Cleared shelf verification for ${item.title}.`,
        );
      } else if (
        patch.shelf_location !== undefined ||
        patch.acquisition_source !== undefined ||
        patch.acquired_at !== undefined ||
        patch.purchase_price !== undefined ||
        patch.copy_condition !== undefined
      ) {
        announceActionSuccess(
          persistedShelfLocation ||
            persistedAcquisitionSource ||
            persistedAcquiredAt ||
            persistedPurchasePrice ||
            persistedCopyCondition
            ? `Saved shelf and acquisition details for ${item.title}.`
            : `Cleared shelf and acquisition details for ${item.title}.`,
        );
      } else if (patch.narrator !== undefined) {
        announceActionSuccess(
          persistedNarrator
            ? `Updated narrator for ${item.title}.`
            : `Cleared narrator for ${item.title}.`,
        );
      } else if (patch.translator !== undefined) {
        announceActionSuccess(
          persistedTranslator
            ? `Updated translator for ${item.title}.`
            : `Cleared translator for ${item.title}.`,
        );
      } else if (patch.original_language !== undefined) {
        announceActionSuccess(
          persistedOriginalLanguage
            ? `Updated original language for ${item.title} to ${persistedOriginalLanguage}.`
            : `Cleared original language for ${item.title}.`,
        );
      } else if (patch.country !== undefined) {
        announceActionSuccess(
          persistedCountry
            ? `Updated country for ${item.title} to ${persistedCountry}.`
            : `Cleared country for ${item.title}.`,
        );
      } else if (patch.publisher !== undefined) {
        announceActionSuccess(
          persistedPublisher
            ? `Updated publisher for ${item.title} to ${persistedPublisher}.`
            : `Cleared publisher for ${item.title}.`,
        );
      } else if (patch.imprint !== undefined) {
        announceActionSuccess(
          persistedImprint
            ? `Updated imprint for ${item.title} to ${persistedImprint}.`
            : `Cleared imprint for ${item.title}.`,
        );
      } else if (patch.audio_minutes !== undefined) {
        announceActionSuccess(
          persistedAudioMinutes !== null
            ? `Updated audio duration for ${item.title} to ${formatAudioDuration(persistedAudioMinutes)}.`
            : `Cleared audio duration for ${item.title}.`,
        );
      } else if (patch.recommended_by !== undefined) {
        announceActionSuccess(
          persistedRecommendedBy
            ? `Updated recommender for ${item.title}.`
            : `Cleared recommender for ${item.title}.`,
        );
      } else if (patch.moods !== undefined || patch.pace !== undefined) {
        announceActionSuccess(
          persistedMoods.length > 0 || persistedPace !== null
            ? "Saved mood and pace tags for " + item.title + "."
            : "Cleared mood and pace tags for " + item.title + ".",
        );
      } else if (patch.review_dimensions !== undefined) {
        announceActionSuccess(
          hasReviewDimensions(persistedReviewDimensions)
            ? `Saved review breakdown for ${item.title}.`
            : `Cleared review breakdown for ${item.title}.`,
        );
      }
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Book metadata could not be saved.",
      );
      readMetadataErrors = { ...readMetadataErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadMetadataIds);
        remaining.delete(item.id);
        pendingReadMetadataIds = remaining;
      }
    }
  }

  async function persistReadLoan(
    item: ReadingHistoryItem,
    input: BookLoanInput,
  ): Promise<boolean> {
    if (pendingReadLoanIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadLoanIds);
    nextPending.add(item.id);
    pendingReadLoanIds = nextPending;
    if (item.id in readLoanErrors) {
      const nextErrors = { ...readLoanErrors };
      delete nextErrors[item.id];
      readLoanErrors = nextErrors;
    }
    try {
      const response = await fetch(`/api/reading-history/${item.id}/loan`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(input),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        active_loan?: BookLoan | null;
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Book loan could not be saved."),
        );
      }
      const previousLoan = item.active_loan ?? null;
      const persistedLoan = normalizeBookLoan(payload.active_loan);
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        active_loan: persistedLoan,
      });
      onHistoryItemLoanChanged?.(item.id, persistedLoan, previousLoan);
      announceActionSuccess(
        input.direction === "hold"
          ? `Recorded library hold for ${item.title} at ${input.counterparty}.`
          : input.direction === "borrowed"
            ? `Recorded borrowed copy of ${item.title} from ${input.counterparty}.`
            : `Recorded ${item.title} as lent to ${input.counterparty}.`,
      );
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Book loan could not be saved.",
      );
      readLoanErrors = { ...readLoanErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadLoanIds);
        remaining.delete(item.id);
        pendingReadLoanIds = remaining;
      }
    }
  }

  async function returnReadLoan(item: ReadingHistoryItem): Promise<boolean> {
    if (pendingReadLoanIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadLoanIds);
    nextPending.add(item.id);
    pendingReadLoanIds = nextPending;
    if (item.id in readLoanErrors) {
      const nextErrors = { ...readLoanErrors };
      delete nextErrors[item.id];
      readLoanErrors = nextErrors;
    }
    try {
      const response = await fetch(
        `/api/reading-history/${item.id}/loan/return`,
        {
          method: "POST",
          headers: {
            ...profileHeaders,
          },
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Book loan could not be marked returned.",
          ),
        );
      }
      const previousLoan = item.active_loan ?? null;
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        active_loan: null,
      });
      onHistoryItemLoanChanged?.(item.id, null, previousLoan);
      announceActionSuccess(
        isLibraryHold(item.active_loan)
          ? `Canceled library hold for ${item.title}.`
          : `Marked ${item.title} as returned.`,
      );
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Book loan could not be marked returned.",
      );
      readLoanErrors = { ...readLoanErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadLoanIds);
        remaining.delete(item.id);
        pendingReadLoanIds = remaining;
      }
    }
  }

  async function checkoutReadHold(
    item: ReadingHistoryItem,
    input?: BookHoldCheckoutInput,
  ): Promise<boolean> {
    if (pendingReadLoanIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadLoanIds);
    nextPending.add(item.id);
    pendingReadLoanIds = nextPending;
    if (item.id in readLoanErrors) {
      const nextErrors = { ...readLoanErrors };
      delete nextErrors[item.id];
      readLoanErrors = nextErrors;
    }
    try {
      const hasInput = Boolean(input && Object.keys(input).length > 0);
      const response = await fetch(
        `/api/reading-history/${item.id}/loan/checkout`,
        {
          method: "POST",
          headers: {
            ...(hasInput ? { "content-type": "application/json" } : {}),
            ...profileHeaders,
          },
          ...(hasInput ? { body: JSON.stringify(input) } : {}),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        active_loan?: BookLoan | null;
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Library hold could not be checked out.",
          ),
        );
      }
      const previousLoan = item.active_loan ?? null;
      const persistedLoan = normalizeBookLoan(payload.active_loan);
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        active_loan: persistedLoan,
      });
      onHistoryItemLoanChanged?.(item.id, persistedLoan, previousLoan);
      announceActionSuccess(
        `Checked out library hold for ${item.title} as a borrowed loan.`,
      );
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Library hold could not be checked out.",
      );
      readLoanErrors = { ...readLoanErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadLoanIds);
        remaining.delete(item.id);
        pendingReadLoanIds = remaining;
      }
    }
  }

  async function createReadAward(
    item: ReadingHistoryItem,
    input: BookAwardInput,
  ): Promise<boolean> {
    if (pendingReadAwardIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadAwardIds);
    nextPending.add(item.id);
    pendingReadAwardIds = nextPending;
    if (item.id in readAwardErrors) {
      const nextErrors = { ...readAwardErrors };
      delete nextErrors[item.id];
      readAwardErrors = nextErrors;
    }
    try {
      const response = await fetch(`/api/reading-history/${item.id}/awards`, {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(input),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        award?: BookAward | null;
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Book award could not be saved."),
        );
      }
      const created = normalizeBookAward(payload.award);
      if (created) {
        const currentAwards = normalizeBookAwards(item.awards);
        const nextAwards = [
          created,
          ...currentAwards.filter((entry) => entry.id !== created.id),
        ];
        markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
          awards: nextAwards,
        });
      }
      announceActionSuccess(`Added ${input.award_name} award to ${item.title}.`);
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Book award could not be saved.",
      );
      readAwardErrors = { ...readAwardErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadAwardIds);
        remaining.delete(item.id);
        pendingReadAwardIds = remaining;
      }
    }
  }

  async function updateReadAward(
    item: ReadingHistoryItem,
    awardId: number,
    input: BookAwardInput,
  ): Promise<boolean> {
    if (pendingReadAwardIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadAwardIds);
    nextPending.add(item.id);
    pendingReadAwardIds = nextPending;
    if (item.id in readAwardErrors) {
      const nextErrors = { ...readAwardErrors };
      delete nextErrors[item.id];
      readAwardErrors = nextErrors;
    }
    try {
      const response = await fetch(
        `/api/reading-history/${item.id}/awards/${awardId}`,
        {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify(input),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        award?: BookAward | null;
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Book award could not be updated."),
        );
      }
      const updated = normalizeBookAward(payload.award);
      if (updated) {
        const currentAwards = normalizeBookAwards(item.awards);
        const nextAwards = currentAwards.map((entry) =>
          entry.id === updated.id ? updated : entry,
        );
        markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
          awards: nextAwards,
        });
      }
      announceActionSuccess(`Updated ${input.award_name} award for ${item.title}.`);
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Book award could not be updated.",
      );
      readAwardErrors = { ...readAwardErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadAwardIds);
        remaining.delete(item.id);
        pendingReadAwardIds = remaining;
      }
    }
  }

  async function deleteReadAward(
    item: ReadingHistoryItem,
    awardId: number,
  ): Promise<boolean> {
    if (pendingReadAwardIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadAwardIds);
    nextPending.add(item.id);
    pendingReadAwardIds = nextPending;
    if (item.id in readAwardErrors) {
      const nextErrors = { ...readAwardErrors };
      delete nextErrors[item.id];
      readAwardErrors = nextErrors;
    }
    try {
      const response = await fetch(
        `/api/reading-history/${item.id}/awards/${awardId}`,
        {
          method: "DELETE",
          headers: {
            ...profileHeaders,
          },
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Book award could not be removed."),
        );
      }
      const nextAwards = normalizeBookAwards(item.awards).filter(
        (entry) => entry.id !== awardId,
      );
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        awards: nextAwards,
      });
      announceActionSuccess(`Removed award from ${item.title}.`);
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Book award could not be removed.",
      );
      readAwardErrors = { ...readAwardErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadAwardIds);
        remaining.delete(item.id);
        pendingReadAwardIds = remaining;
      }
    }
  }

  async function mutateReadComponents(
    item: ReadingHistoryItem,
    url: string,
    method: "POST" | "PUT" | "DELETE",
    successMessage: string,
    fallbackError: string,
    body?: BookComponentInput | { ordered_ids: number[] },
  ): Promise<boolean> {
    if (pendingReadComponentIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadComponentIds);
    nextPending.add(item.id);
    pendingReadComponentIds = nextPending;
    if (item.id in readComponentErrors) {
      const nextErrors = { ...readComponentErrors };
      delete nextErrors[item.id];
      readComponentErrors = nextErrors;
    }
    try {
      const response = await fetch(url, {
        method,
        headers: {
          ...(body !== undefined ? { "content-type": "application/json" } : {}),
          ...profileHeaders,
        },
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        components?: BookComponent[];
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(payloadErrorMessage(payload, fallbackError));
      }
      const nextComponents = normalizeBookComponents(payload.components);
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        components: nextComponents,
      });
      announceActionSuccess(successMessage);
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(error, fallbackError);
      readComponentErrors = { ...readComponentErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadComponentIds);
        remaining.delete(item.id);
        pendingReadComponentIds = remaining;
      }
    }
  }

  function createReadComponent(
    item: ReadingHistoryItem,
    input: BookComponentInput,
  ): Promise<boolean> {
    return mutateReadComponents(
      item,
      `/api/reading-history/${item.id}/components`,
      "POST",
      `Added "${input.title}" to ${item.title}.`,
      "Book component could not be saved.",
      input,
    );
  }

  function updateReadComponent(
    item: ReadingHistoryItem,
    componentId: number,
    input: BookComponentInput,
  ): Promise<boolean> {
    return mutateReadComponents(
      item,
      `/api/reading-history/${item.id}/components/${componentId}`,
      "PUT",
      `Updated "${input.title}" in ${item.title}.`,
      "Book component could not be updated.",
      input,
    );
  }

  function reorderReadComponents(
    item: ReadingHistoryItem,
    orderedIds: number[],
  ): Promise<boolean> {
    return mutateReadComponents(
      item,
      `/api/reading-history/${item.id}/components/reorder`,
      "PUT",
      `Reordered contents for ${item.title}.`,
      "Book contents could not be reordered.",
      { ordered_ids: orderedIds },
    );
  }

  function deleteReadComponent(
    item: ReadingHistoryItem,
    componentId: number,
  ): Promise<boolean> {
    return mutateReadComponents(
      item,
      `/api/reading-history/${item.id}/components/${componentId}`,
      "DELETE",
      `Removed piece from ${item.title}.`,
      "Book component could not be deleted.",
    );
  }

  async function mutateReadCopy(
    item: ReadingHistoryItem,
    url: string,
    method: "POST" | "PUT" | "DELETE",
    successMessage: string,
    fallbackError: string,
    body?: BookCopyInput,
  ): Promise<boolean> {
    if (pendingReadCopyIds.has(item.id)) return false;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadCopyIds);
    nextPending.add(item.id);
    pendingReadCopyIds = nextPending;
    if (item.id in readCopyErrors) {
      const nextErrors = { ...readCopyErrors };
      delete nextErrors[item.id];
      readCopyErrors = nextErrors;
    }
    try {
      const response = await fetch(url, {
        method,
        headers: {
          ...(body !== undefined ? { "content-type": "application/json" } : {}),
          ...profileHeaders,
        },
        ...(body !== undefined ? { body: JSON.stringify(body) } : {}),
      });
      const payload = (await response.json().catch(() => ({}))) as BookCopySyncSummary & {
        copies?: unknown;
        copy_count?: number;
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(payloadErrorMessage(payload, fallbackError));
      }
      const nextCopies = Array.isArray(payload.copies)
        ? normalizeBookCopies(payload.copies)
        : normalizeBookCopies(item.copies);
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        copies: nextCopies,
        copy_count:
          typeof payload.copy_count === "number"
            ? payload.copy_count
            : nextCopies.length,
        ...(typeof payload.owned === "boolean" ? { owned: payload.owned } : {}),
        ...("book_format" in payload
          ? { book_format: normalizeBookFormat(payload.book_format) }
          : {}),
        ...("isbn" in payload ? { isbn: payload.isbn ?? null } : {}),
        ...("shelf_location" in payload
          ? { shelf_location: payload.shelf_location ?? null }
          : {}),
        ...("work_ddc" in payload ? { work_ddc: payload.work_ddc ?? null } : {}),
        ...("work_lcc" in payload ? { work_lcc: payload.work_lcc ?? null } : {}),
        ...("ddc" in payload ? { ddc: payload.ddc ?? null } : {}),
        ...("lcc" in payload ? { lcc: payload.lcc ?? null } : {}),
        ...("call_number" in payload
          ? { call_number: payload.call_number ?? null }
          : {}),
        ...("acquisition_source" in payload
          ? { acquisition_source: payload.acquisition_source ?? null }
          : {}),
        ...("acquired_at" in payload
          ? { acquired_at: payload.acquired_at ?? null }
          : {}),
        ...("purchase_price" in payload
          ? { purchase_price: payload.purchase_price ?? null }
          : {}),
        ...("replacement_value" in payload
          ? { replacement_value: payload.replacement_value ?? null }
          : {}),
        ...("copy_condition" in payload
          ? { copy_condition: payload.copy_condition ?? null }
          : {}),
        ...("inventory_status" in payload
          ? { inventory_status: payload.inventory_status ?? null }
          : {}),
        ...("last_verified_at" in payload
          ? { last_verified_at: payload.last_verified_at ?? null }
          : {}),
        ...("disposition_status" in payload
          ? { disposition_status: payload.disposition_status ?? null }
          : {}),
        ...("deaccessioned_at" in payload
          ? { deaccessioned_at: payload.deaccessioned_at ?? null }
          : {}),
        ...("disposal_proceeds" in payload
          ? { disposal_proceeds: payload.disposal_proceeds ?? null }
          : {}),
      });
      announceActionSuccess(successMessage);
      return true;
    } catch (error) {
      if (isStale()) return false;
      const errorMessage = clientFetchErrorMessage(error, fallbackError);
      readCopyErrors = { ...readCopyErrors, [item.id]: errorMessage };
      announceActionError(errorMessage);
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingReadCopyIds);
        remaining.delete(item.id);
        pendingReadCopyIds = remaining;
      }
    }
  }

  function createReadCopy(
    item: ReadingHistoryItem,
    input: BookCopyInput,
  ): Promise<boolean> {
    return mutateReadCopy(
      item,
      `/api/reading-history/${item.id}/copies`,
      "POST",
      `Added copy to ${item.title}.`,
      "Book copy could not be saved.",
      input,
    );
  }

  function updateReadCopy(
    item: ReadingHistoryItem,
    copyId: number,
    input: BookCopyInput,
  ): Promise<boolean> {
    return mutateReadCopy(
      item,
      `/api/reading-history/${item.id}/copies/${copyId}`,
      "PUT",
      `Updated copy for ${item.title}.`,
      "Book copy could not be updated.",
      input,
    );
  }

  function promoteReadCopy(
    item: ReadingHistoryItem,
    copyId: number,
  ): Promise<boolean> {
    return mutateReadCopy(
      item,
      `/api/reading-history/${item.id}/copies/${copyId}/promote`,
      "POST",
      `Promoted primary copy for ${item.title}.`,
      "Primary copy could not be updated.",
    );
  }

  function deleteReadCopy(
    item: ReadingHistoryItem,
    copyId: number,
  ): Promise<boolean> {
    return mutateReadCopy(
      item,
      `/api/reading-history/${item.id}/copies/${copyId}`,
      "DELETE",
      `Removed copy from ${item.title}.`,
      "Book copy could not be removed.",
    );
  }

  async function submitReadTagAdd(item: ReadingHistoryItem) {
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const shouldRestoreFocus = isFocusInsideReadTagsForm(item.id);
    const raw = readTagInputs[item.id] ?? "";
    const result = addPersonalTag(item.tags ?? [], raw);
    if (!result.ok) {
      readTagErrors = { ...readTagErrors, [item.id]: result.message };
      announceActionError(result.message);
      if (shouldRestoreFocus && typeof document !== "undefined") {
        await tick();
        if (
          generation !== readingHistoryGeneration ||
          requestCacheKey !== activeCacheKey
        ) {
          return;
        }
        document.getElementById(`read-tag-input-${item.id}`)?.focus();
      }
      return;
    }
    await persistReadTags(item, result.tags, {
      successMessage: `Added tag "${result.added}" to ${item.title}.`,
      closeOnSuccess: true,
      restoreFocus: shouldRestoreFocus,
    });
  }

  async function handleRemoveReadTag(
    item: ReadingHistoryItem,
    tagToRemove: string,
  ) {
    const currentTags = item.tags ?? [];
    const removedIndex = currentTags.findIndex(
      (tag) => tag.toLowerCase() === tagToRemove.toLowerCase(),
    );
    const nextTags = removePersonalTag(currentTags, tagToRemove);
    const preferredNextTag =
      removedIndex >= 0
        ? (nextTags[removedIndex] ?? nextTags[removedIndex - 1] ?? null)
        : (nextTags[0] ?? null);
    const shouldRestoreFocus = isFocusOnReadTagRemoveButton(item.id, tagToRemove);
    await persistReadTags(item, nextTags, {
      successMessage: `Removed tag "${tagToRemove}" from ${item.title}.`,
      closeOnSuccess: false,
      restoreFocus: shouldRestoreFocus,
      preferredRemoveTag: preferredNextTag,
      fallbackRemoveTagOnError: tagToRemove,
    });
  }

  const ratingSession = untrack(() => getSharedRatingSession(sessionKey));
  let historyRatingOverrides = $state<Record<number, number | null>>(
    ratingSession.getOverrides(),
  );
  let pendingRatingIds = $state(ratingSession.getPendingIds());

  const dateSession = untrack(() => getSharedDateSession(sessionKey));
  let historyDateOverrides = $state<Record<number, DateOverridePatch>>(
    dateSession.getOverrides(),
  );
  let pendingReadDateIds = $state(dateSession.getPendingIds());

  const reviewSession = untrack(() => getSharedReviewSession(sessionKey));
  const initialReviewState = reviewSession.getState(activeCacheKey);
  let readReviewDrafts = $state<Record<number, string>>(
    initialReviewState.drafts,
  );
  let readReviewErrors = $state<Record<number, string>>(
    initialReviewState.errors,
  );
  let pendingReadReviewIds = $state<ReadonlySet<number>>(
    initialReviewState.pendingIds,
  );
  const exclusionSession = untrack(() => getSharedExclusionSession(sessionKey));
  const initialExclusionState = exclusionSession.getState(activeCacheKey);
  let readExclusionErrors = $state<Record<number, string>>(
    initialExclusionState.errors,
  );
  let pendingExclusionIds = $state<ReadonlySet<number>>(
    initialExclusionState.pendingIds,
  );
  const pendingRemovedCacheIds = new Set<number>();

  function handleCachedItemsUpdate(items: ReadingHistoryItem[]) {
    if (items === readingHistory) return;
    if (items.length < readingHistory.length) {
      const nextIds = new Set(items.map((item) => item.id));
      for (const prevItem of readingHistory) {
        if (!nextIds.has(prevItem.id)) {
          pendingRemovedCacheIds.add(prevItem.id);
        }
      }
    }
    readingHistory = items;
  }

  function handleReviewStateUpdate({
    drafts,
    errors,
    pendingIds,
  }: ReviewSessionState) {
    readReviewDrafts = drafts;
    readReviewErrors = errors;
    pendingReadReviewIds = pendingIds;
  }

  function handleExclusionStateUpdate({
    errors,
    pendingIds,
  }: ExclusionSessionState) {
    readExclusionErrors = errors;
    pendingExclusionIds = pendingIds;
  }

  function applyCommittedHistoryPatch(
    id: number,
    patch: CommittedReadingHistoryPatch,
    origin: "rating" | "date" | "review",
  ) {
    const effectivePatch: CommittedReadingHistoryPatch = { ...patch };
    if (origin !== "rating" && ratingSession.getPendingIds().has(id)) {
      delete effectivePatch.rating;
    }
    if (
      origin !== "date" &&
      (dateSession.getPendingIds().has(id) || pendingCompletionReadIds.has(id))
    ) {
      delete effectivePatch.read_at;
    }
    if (origin !== "review" && pendingReadReviewIds.has(id)) {
      delete effectivePatch.review;
    }

    let previousEntry: ReadingHistoryItem | undefined;
    let changed = false;
    const next = readingHistory.map((entry) => {
      if (entry.id !== id) return entry;
      previousEntry = entry;
      const sameRating =
        !("rating" in effectivePatch) || entry.rating === effectivePatch.rating;
      const sameReadAt =
        !("read_at" in effectivePatch) ||
        entry.read_at === effectivePatch.read_at;
      const sameReview =
        !("review" in effectivePatch) ||
        (entry.review ?? "") === effectivePatch.review;
      const sameSource =
        !("source" in effectivePatch) || entry.source === effectivePatch.source;
      const sameCompletions =
        !("completions" in effectivePatch) ||
        entry.completions === effectivePatch.completions;
      if (
        sameRating &&
        sameReadAt &&
        sameReview &&
        sameSource &&
        sameCompletions
      ) {
        return entry;
      }
      changed = true;
      return { ...entry, ...effectivePatch };
    });
    if (changed) {
      readingHistory = next;
    }
    if (origin !== "rating" && "rating" in effectivePatch) {
      const nextRating = effectivePatch.rating ?? null;
      if (
        Object.prototype.hasOwnProperty.call(historyRatingOverrides, id) &&
        historyRatingOverrides[id] !== nextRating
      ) {
        ratingSession.controller.clearSettledOverride(id);
      }
      if (previousEntry && previousEntry.rating !== nextRating) {
        onHistoryItemRated?.(id, nextRating);
      }
    }
    if (origin !== "date" && "read_at" in effectivePatch) {
      const nextReadAt = effectivePatch.read_at ?? null;
      if (
        Object.prototype.hasOwnProperty.call(historyDateOverrides, id) &&
        historyDateOverrides[id].read_at !== nextReadAt
      ) {
        dateSession.controller.clearSettledOverride(id);
      }
      if (previousEntry && previousEntry.read_at !== nextReadAt) {
        onHistoryItemDateChanged?.(id, {
          read_at: nextReadAt,
          ...(effectivePatch.source ? { source: effectivePatch.source } : {}),
        });
      }
    }
  }

  let unsubscribeCachedItems = subscribeCachedReadingHistoryItems(
    activeCacheKey,
    handleCachedItemsUpdate,
  );
  let unsubscribeReviewState = reviewSession.subscribeState(
    activeCacheKey,
    handleReviewStateUpdate,
  );
  let unsubscribeReviewCommitted = reviewSession.subscribeItemCommitted(
    activeCacheKey,
    (id, patch) => {
      applyCommittedHistoryPatch(id, patch, "review");
    },
  );
  let unsubscribeExclusionState = exclusionSession.subscribeState(
    activeCacheKey,
    handleExclusionStateUpdate,
  );
  const unsubscribeExclusionScoreRefresh =
    exclusionSession.subscribeScoreRefresh(() => {
      invalidateReadingHistoryScores();
    });

  function syncCacheSnapshot() {
    const entry = getOrCreateReadingHistoryCacheEntry(activeCacheKey);
    entry.items = readingHistory;
    entry.state = readingHistoryState === "loading" ? "idle" : readingHistoryState;
    entry.error = readingHistoryError;
    notifyCachedReadingHistoryItems(activeCacheKey);
  }

  $effect(() => {
    ratingSession.setHandlers({
      getProfileHeaders: () => profileHeaders,
      getCacheKey: () => activeCacheKey,
      announceSuccess: announceActionSuccess,
      announceError: announceActionError,
      onItemRated: onHistoryItemRated,
      beginScoreMutation,
      onScoreJobQueued,
    });
  });

  $effect(() => {
    dateSession.setHandlers({
      getProfileHeaders: () => profileHeaders,
      getCacheKey: () => activeCacheKey,
      getBrowserTimeZone: () => browserTimeZone || resolveBrowserTimeZone(),
      refreshLocalToday: () => onRefreshToday?.() ?? formatLocalIsoDate(),
      announceSuccess: announceActionSuccess,
      announceError: announceActionError,
      onItemDateChanged: onHistoryItemDateChanged,
      beginScoreMutation,
      onScoreJobQueued,
    });
  });

  $effect(() => {
    reviewSession.setHandlers({
      getProfileHeaders: () => profileHeaders,
      getCacheKey: () => activeCacheKey,
      announceSuccess: announceActionSuccess,
      announceError: announceActionError,
    });
  });

  $effect(() => {
    exclusionSession.setHandlers({
      getProfileHeaders: () => profileHeaders,
      getCacheKey: () => activeCacheKey,
      announceSuccess: announceActionSuccess,
      announceError: announceActionError,
      beginScoreMutation,
      onScoreJobQueued,
    });
  });

  $effect(() => {
    ratingSession.reconcileHistoryIfChanged(serverHistory);
    dateSession.reconcileHistoryIfChanged(serverHistory);
  });

  const unsubscribeState = ratingSession.subscribeState(
    ({ overrides, pendingIds }) => {
      historyRatingOverrides = overrides;
      pendingRatingIds = pendingIds;
    },
  );
  const unsubscribeItem = ratingSession.subscribeItemRating((id, rating) => {
    readingHistory = readingHistory.map((entry) =>
      entry.id === id ? { ...entry, rating } : entry,
    );
  });
  const unsubscribeSource = ratingSession.subscribeItemSource((id, source) => {
    readingHistory = readingHistory.map((entry) =>
      entry.id === id ? { ...entry, source } : entry,
    );
  });
  const unsubscribeRatingCommitted = ratingSession.subscribeItemCommitted(
    (id, patch) => {
      applyCommittedHistoryPatch(id, patch, "rating");
    },
  );
  const unsubscribeRemoved = ratingSession.subscribeItemRemoved((deletedId) => {
    const removedViaCache = pendingRemovedCacheIds.delete(deletedId);
    const beforeLen = readingHistory.length;
    readingHistory = readingHistory.filter((entry) => entry.id !== deletedId);
    if (deletedId in readDateDrafts) {
      const nextDrafts = { ...readDateDrafts };
      delete nextDrafts[deletedId];
      readDateDrafts = nextDrafts;
    }
    clearReadDateError(deletedId);
    exclusionSession.evictItem(activeCacheKey, deletedId);
    reviewSession.evictItem(activeCacheKey, deletedId);
    if (removedViaCache || readingHistory.length !== beforeLen) {
      immediate = true;
      syncCacheSnapshot();
      invalidateReadingHistoryScores();
      if (readingHistory.some((entry) => Boolean(entry.series_key))) {
        void loadStartedSeries();
      } else {
        startedSeriesGeneration += 1;
        startedSeries = [];
        startedSeriesState = "idle";
        startedSeriesError = "";
        readingHistorySeriesFilter = null;
      }
    }
  });
  const unsubscribeScoreRefresh = ratingSession.subscribeScoreRefresh(() => {
    invalidateReadingHistoryScores();
  });

  const unsubscribeDateState = dateSession.subscribeState(
    ({ overrides, pendingIds }) => {
      historyDateOverrides = overrides;
      pendingReadDateIds = pendingIds;
    },
  );
  const unsubscribeDateItem = dateSession.subscribeItemDate((id, patch) => {
    readingHistory = applyReadingHistoryDatePatch(readingHistory, id, patch);
    clearReadDateError(id);
  });
  const unsubscribeDateItemCommitted = dateSession.subscribeItemCommitted(
    (id, patch) => {
      applyCommittedHistoryPatch(id, patch, "date");
    },
  );
  const unsubscribeDateCommitted = dateSession.subscribeCommitted(
    ({ id, read_at: committedReadAt }) => {
      const nextDrafts = { ...readDateDrafts };
      delete nextDrafts[id];
      readDateDrafts = nextDrafts;
      clearReadDateError(id);
      if (committedReadAt === null && typeof document !== "undefined") {
        const inputEl = document.getElementById(
          `read-date-${id}`,
        ) as HTMLInputElement | null;
        if (inputEl && inputEl.value !== "") {
          inputEl.value = "";
        }
      }
    },
  );
  const unsubscribeDateScoreRefresh = dateSession.subscribeScoreRefresh(() => {
    invalidateReadingHistoryScores();
  });

  function readingSourceLabel(source: string) {
    return formatReadingSourceLabel(source);
  }

  const synchronizedReadingHistory = $derived(
    applyDateOverrides(
      applyRatingOverrides(readingHistory, historyRatingOverrides),
      historyDateOverrides,
    ),
  );

  const readingHistorySources = $derived(
    [
      ...new Set(
        synchronizedReadingHistory.map((item) => item.source).filter(Boolean),
      ),
    ].sort((left, right) =>
      readingSourceLabel(left).localeCompare(readingSourceLabel(right)),
    ),
  );

  const activeReadingHistorySourceFilter = $derived(
    readingHistoryState !== "ready" ||
      readingHistorySourceFilter === "all" ||
      readingHistorySources.includes(readingHistorySourceFilter)
      ? readingHistorySourceFilter
      : "all",
  );

  const readingHistoryTags = $derived(
    collectUniqueTags(synchronizedReadingHistory),
  );

  const readingHistoryTagKeys = $derived(
    new Set(readingHistoryTags.map((tag) => tag.toLowerCase())),
  );

  const activeReadingHistoryIncludedTags = $derived(
    readingHistoryState !== "ready"
      ? readingHistoryIncludedTags
      : readingHistoryIncludedTags.filter((tag) =>
          readingHistoryTagKeys.has(tag.toLowerCase()),
        ),
  );

  const activeReadingHistoryExcludedTags = $derived(
    readingHistoryState !== "ready"
      ? readingHistoryExcludedTags
      : readingHistoryExcludedTags.filter((tag) =>
          readingHistoryTagKeys.has(tag.toLowerCase()),
        ),
  );

  const availableReadingHistoryIncludeTags = $derived(
    readingHistoryTags.filter(
      (tag) =>
        !activeReadingHistoryIncludedTags.some(
          (selected) => selected.toLowerCase() === tag.toLowerCase(),
        ),
    ),
  );

  const availableReadingHistoryExcludeTags = $derived(
    readingHistoryTags.filter(
      (tag) =>
        !activeReadingHistoryExcludedTags.some(
          (selected) => selected.toLowerCase() === tag.toLowerCase(),
        ),
    ),
  );

  function readingHistoryIncludeTagSelectValue(): string {
    // Track reactive selections so Svelte resets the select back to its placeholder after each pick.
    void readingHistoryIncludedTags.length;
    return "";
  }

  function readingHistoryExcludeTagSelectValue(): string {
    void readingHistoryExcludedTags.length;
    return "";
  }

  function addReadingHistoryIncludedTag(value: string) {
    if (!value) return;
    const next = addIncludedTagFilter(
      readingHistoryIncludedTags,
      readingHistoryExcludedTags,
      value,
    );
    readingHistoryIncludedTags = next.tags;
    readingHistoryExcludedTags = next.excludeTags;
    immediate = false;
  }

  function addReadingHistoryExcludedTag(value: string) {
    if (!value) return;
    const next = addExcludedTagFilter(
      readingHistoryIncludedTags,
      readingHistoryExcludedTags,
      value,
    );
    readingHistoryIncludedTags = next.tags;
    readingHistoryExcludedTags = next.excludeTags;
    immediate = false;
  }

  function removeReadingHistoryIncludedTag(targetTag: string) {
    readingHistoryIncludedTags = removePersonalTag(
      readingHistoryIncludedTags,
      targetTag,
    );
    immediate = false;
  }

  function removeReadingHistoryExcludedTag(targetTag: string) {
    readingHistoryExcludedTags = removePersonalTag(
      readingHistoryExcludedTags,
      targetTag,
    );
    immediate = false;
  }

  function clearReadingHistoryTagFilters() {
    readingHistoryIncludedTags = [];
    readingHistoryExcludedTags = [];
    immediate = false;
  }

  $effect(() => {
    if (readingHistoryState !== "ready") return;
    if (
      activeReadingHistoryIncludedTags.length !==
      readingHistoryIncludedTags.length
    ) {
      readingHistoryIncludedTags = [...activeReadingHistoryIncludedTags];
    }
    if (
      activeReadingHistoryExcludedTags.length !==
      readingHistoryExcludedTags.length
    ) {
      readingHistoryExcludedTags = [...activeReadingHistoryExcludedTags];
    }
  });

  const allTimeTasteSummary = $derived(
    computeReadingHistoryTasteSummary(synchronizedReadingHistory),
  );

  const yearScopedReadingHistory = $derived(
    readingHistoryYearFilter === "all"
      ? synchronizedReadingHistory
      : synchronizedReadingHistory.filter((item) =>
          matchesYearFilter(item, readingHistoryYearFilter),
        ),
  );

  const tasteSummary = $derived(
    computeReadingHistoryTasteSummary(yearScopedReadingHistory),
  );

  const tasteScopeLabel = $derived(
    readingHistoryYearFilter === "all"
      ? "All time"
      : readingHistoryYearFilter === "undated"
        ? "Undated"
        : readingHistoryYearFilter,
  );

  const normalizedReadingGoals = $derived(normalizeReadingGoals(readingGoals));
  const currentCalendarYear = $derived.by(() => {
    const today = todayIsoDate || formatLocalIsoDate();
    const candidate = today.slice(0, 4);
    return isValidReadingGoalYear(candidate)
      ? candidate
      : String(new Date().getFullYear());
  });
  $effect(() => {
    if (!isOpen) return;
    untrack(() => {
      onRefreshToday?.();
    });
    if (typeof window === "undefined") return;
    const handleWindowFocus = () => {
      onRefreshToday?.();
    };
    window.addEventListener("focus", handleWindowFocus);
    return () => {
      window.removeEventListener("focus", handleWindowFocus);
    };
  });
  const activeGoalYear = $derived(
    isValidReadingGoalYear(readingHistoryYearFilter)
      ? readingHistoryYearFilter
      : currentCalendarYear,
  );
  const activeYearGoal = $derived(
    normalizedReadingGoals[activeGoalYear] ?? null,
  );
  const goalProgress = $derived(
    computeYearlyReadingGoalProgress(
      synchronizedReadingHistory,
      activeGoalYear,
      activeYearGoal,
    ),
  );
  const goalMetadataGaps = $derived(
    computeYearlyReadingGoalMetadataGaps(
      synchronizedReadingHistory,
      activeGoalYear,
    ),
  );
  const worldCoverageMissingCountryCount = $derived(
    Math.max(
      0,
      tasteSummary.worldCoverage.totalBooks -
        tasteSummary.worldCoverage.countryTaggedCount,
    ),
  );
  const worldCoverageMissingLanguageCount = $derived(
    Math.max(
      0,
      tasteSummary.worldCoverage.totalBooks -
        tasteSummary.worldCoverage.languageTaggedCount,
    ),
  );

  async function jumpToMissingMetadataFilter(
    field: MissingMetadataField,
    options: { year?: string; clearFormat?: boolean } = {},
  ) {
    if (options.year) {
      readingHistoryYearFilter = options.year;
    }
    if (options.clearFormat) {
      readingHistoryFormatFilter = "";
    }
    readingHistoryMissingFilter = field;
    historyTab = "books";
    toolsOpen = true;
    metadataAuditOpen = true;
    immediate = false;
    await tick();
    if (typeof document !== "undefined") {
      const targetEl = document.querySelector<HTMLElement>(
        `[data-reading-history-missing-pill="${field}"]`,
      );
      targetEl?.scrollIntoView({ block: "nearest" });
      targetEl?.focus({ preventScroll: true });
    }
  }
  const goalPending = $derived(isPending?.("reading-goal-save") ?? false);

  let goalFormOpen = $state(false);
  let goalBooksDraft = $state("");
  let goalPagesDraft = $state("");
  let goalHoursDraft = $state("");
  let goalFormError = $state("");
  let goalToggleButtonEl = $state<HTMLButtonElement | null>(null);
  let goalBooksInputEl = $state<HTMLInputElement | null>(null);
  let lastGoalDraftYear = $state("");

  function syncGoalDraftsFromActive() {
    goalBooksDraft =
      activeYearGoal?.books_target != null
        ? String(activeYearGoal.books_target)
        : "";
    goalPagesDraft =
      activeYearGoal?.pages_target != null
        ? String(activeYearGoal.pages_target)
        : "";
    goalHoursDraft =
      activeYearGoal?.hours_target != null
        ? String(activeYearGoal.hours_target)
        : "";
    goalFormError = "";
  }

  $effect(() => {
    const year = activeGoalYear;
    if (lastGoalDraftYear !== year) {
      lastGoalDraftYear = year;
      syncGoalDraftsFromActive();
    }
  });

  async function toggleGoalForm() {
    if (goalFormOpen) {
      goalFormOpen = false;
      goalFormError = "";
      return;
    }
    onRefreshToday?.();
    syncGoalDraftsFromActive();
    goalFormOpen = true;
    await tick();
    goalBooksInputEl?.focus();
  }

  function closeGoalFormAndRestoreFocus() {
    goalFormOpen = false;
    goalFormError = "";
    void tick().then(() => goalToggleButtonEl?.focus());
  }

  function handleGoalFormKeydown(event: KeyboardEvent) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeGoalFormAndRestoreFocus();
    }
  }

  const handleSaveGoalEnhance: SubmitFunction = (input) => {
    goalFormError = "";
    const submitter = input.submitter;
    const isClear =
      input.formData.get("clear") === "1" ||
      (submitter instanceof HTMLButtonElement && submitter.name === "clear");
    const check = validateReadingGoalInput({
      year: activeGoalYear,
      booksTarget: goalBooksDraft,
      pagesTarget: goalPagesDraft,
      hoursTarget: goalHoursDraft,
      clear: isClear,
    });
    if (!check.ok) {
      input.cancel();
      goalFormError = check.error;
      void tick().then(() => goalBooksInputEl?.focus());
      return;
    }
    const inner = setPending
      ? setPending("reading-goal-save")(input)
      : noopSubmit(input);
    return async (result) => {
      if (typeof inner === "function") {
        await inner(result);
      }
      if (result.result.type === "success") {
        goalFormError = "";
        goalFormOpen = false;
        if (isClear) {
          goalBooksDraft = "";
          goalPagesDraft = "";
          goalHoursDraft = "";
        }
        void tick().then(() => goalToggleButtonEl?.focus());
      } else if (result.result.type === "failure") {
        const data = result.result.data as
          | { readingGoalFormError?: string; message?: string }
          | undefined;
        goalFormError =
          data?.readingGoalFormError ??
          data?.message ??
          "Could not save reading goal.";
        void tick().then(() => goalBooksInputEl?.focus());
      }
    };
  };

  const tasteSummaryStatsText = $derived.by(() => {
    const parts: string[] = [
      `${tasteSummary.totalBooks} ${tasteSummary.totalBooks === 1 ? "book" : "books"} read`,
    ];
    if (tasteSummary.booksWithPageCount > 0) {
      const coverage =
        tasteSummary.booksWithPageCount < tasteSummary.totalBooks
          ? ` (${tasteSummary.booksWithPageCount} of ${tasteSummary.totalBooks})`
          : "";
      parts.push(
        `${tasteSummary.totalPages.toLocaleString("en-US")} pages${coverage}`,
      );
      if (tasteSummary.averagePages !== null) {
        parts.push(
          `${Math.round(tasteSummary.averagePages).toLocaleString("en-US")} avg pages`,
        );
      }
    }
    parts.push(`${tasteSummary.ratedCount} rated`);
    if (tasteSummary.meanRating !== null) {
      parts.push(`${tasteSummary.meanRating.toFixed(1)} avg`);
    }
    if (tasteSummary.positiveShare !== null) {
      parts.push(`${Math.round(tasteSummary.positiveShare * 100)}% positive`);
    }
    return parts.join(" · ");
  });

  const hasActiveTasteFilters = $derived(
    readingHistoryRatingFilter !== "all" ||
      readingHistoryLengthFilter !== "all" ||
      readingHistoryGenreFilter !== null ||
      readingHistoryAuthorFilter !== null ||
      readingHistoryYearFilter !== "all" ||
      readingHistoryMoodFilters.length > 0 ||
      Boolean(readingHistoryPaceFilter),
  );

  const hasActiveReadingHistoryFilter = $derived(
    Boolean(
      decisionsSearch.trim() ||
        hasActiveTasteFilters ||
        readingHistorySeriesFilter !== null ||
        readingHistoryMissingFilter !== "" ||
        readingHistorySettingPlaceFilter.trim() ||
        readingHistorySettingPeriodFilter.trim() ||
        activeReadingHistorySourceFilter !== "all" ||
        readingHistoryExclusionFilter !== "all" ||
        activeReadingHistoryIncludedTags.length > 0 ||
        activeReadingHistoryExcludedTags.length > 0 ||
        readingHistoryOwnedOnly ||
        readingHistoryFavoritesOnly ||
        readingHistoryOnLoanOnly ||
        readingHistoryOnHoldOnly ||
        readingHistoryFormatFilter ||
        readingHistoryShelfFilter.trim() ||
        readingHistoryInventoryFilter !== "all" ||
        readingHistoryConditionFilter ||
        readingHistoryAcquisitionSourceFilter.trim() ||
        readingHistoryRecommendedByFilter.trim() ||
        readingHistoryPublisherFilter.trim() ||
        readingHistoryImprintFilter.trim() ||
        hasActiveReadingHistoryCustomFieldFilter,
    ),
  );

  // Filters that sit behind "More filters", so its button can say how many are on.
  const moreFiltersCount = $derived(
    [
      activeReadingHistorySourceFilter !== "all",
      activeReadingHistoryIncludedTags.length > 0,
      activeReadingHistoryExcludedTags.length > 0,
      readingHistoryExclusionFilter !== "all",
      readingHistoryOwnedOnly,
      readingHistoryOnLoanOnly,
      readingHistoryOnHoldOnly,
      Boolean(readingHistoryShelfFilter.trim()),
      readingHistoryInventoryFilter !== "all",
      Boolean(readingHistoryConditionFilter),
      Boolean(readingHistoryAcquisitionSourceFilter.trim()),
      Boolean(readingHistoryRecommendedByFilter.trim()),
      Boolean(readingHistoryPaceFilter),
      readingHistoryMoodFilters.length > 0,
      Boolean(readingHistorySettingPlaceFilter),
      Boolean(readingHistorySettingPeriodFilter),
      hasActiveReadingHistoryCustomFieldFilter,
    ].filter(Boolean).length,
  );
  // Filters picked on the Stats tab that have no control on the Books tab.
  const statsOnlyFilterActive = $derived(
    readingHistoryLengthFilter !== "all" ||
      readingHistoryGenreFilter !== null ||
      readingHistoryAuthorFilter !== null ||
      readingHistoryYearFilter !== "all",
  );

  async function showFilteredBooks() {
    historyTab = "books";
    await tick();
    document.getElementById("reading-history-tab-books")?.focus();
  }

  function toggleStarBandFilter(band: ReadingHistoryStarBandKey) {
    readingHistoryRatingFilter =
      readingHistoryRatingFilter === band ? "all" : band;
    immediate = false;
  }

  function toggleLengthFilter(bucket: ReadingHistoryLengthBucketKey) {
    readingHistoryLengthFilter =
      readingHistoryLengthFilter === bucket ? "all" : bucket;
    immediate = false;
  }

  function toggleGenreFilter(genreKey: string) {
    readingHistoryGenreFilter =
      readingHistoryGenreFilter === genreKey ? null : genreKey;
    immediate = false;
  }

  function toggleMoodFilter(mood: BookMood) {
    const active = readingHistoryMoodFilters.includes(mood);
    readingHistoryMoodFilters = active
      ? readingHistoryMoodFilters.filter((entry) => entry !== mood)
      : normalizeMoods([...readingHistoryMoodFilters, mood]);
    immediate = false;
  }

  function togglePaceFilter(pace: BookPace) {
    readingHistoryPaceFilter = readingHistoryPaceFilter === pace ? "" : pace;
    immediate = false;
  }

  function toggleAuthorFilter(authorKey: string) {
    readingHistoryAuthorFilter =
      readingHistoryAuthorFilter === authorKey ? null : authorKey;
    immediate = false;
  }

  function toggleYearFilter(yearKey: ReadingHistoryYearFilter) {
    readingHistoryYearFilter =
      readingHistoryYearFilter === yearKey ? "all" : yearKey;
    immediate = false;
  }

  function clearTasteFilters() {
    readingHistoryRatingFilter = "all";
    readingHistoryLengthFilter = "all";
    readingHistoryGenreFilter = null;
    readingHistoryAuthorFilter = null;
    readingHistoryYearFilter = "all";
    readingHistoryMoodFilters = [];
    readingHistoryPaceFilter = "";
    immediate = false;
  }

  // Leaves rating, mood and pace alone: those also have controls on the Books tab.
  function clearStatsOnlyFilters() {
    readingHistoryLengthFilter = "all";
    readingHistoryGenreFilter = null;
    readingHistoryAuthorFilter = null;
    readingHistoryYearFilter = "all";
    immediate = false;
  }

  function toggleSeriesFilter(seriesKey: string) {
    readingHistorySeriesFilter =
      readingHistorySeriesFilter === seriesKey ? null : seriesKey;
    immediate = false;
  }

  function clearSeriesFilter() {
    readingHistorySeriesFilter = null;
    immediate = false;
  }

  const activeStartedSeriesEntry = $derived(
    readingHistorySeriesFilter === null
      ? null
      : (startedSeries.find(
          (entry) => entry.series_key === readingHistorySeriesFilter,
        ) ?? null),
  );

  const readingHistoryShelfLocations = $derived(
    collectDistinctMetadataValues(
      synchronizedReadingHistory.map((item) => item.shelf_location),
    ),
  );
  const readingHistoryAllShelfValues = $derived(
    synchronizedReadingHistory.map((item) => item.shelf_location),
  );
  const readingHistoryShelfBranchCount = $derived.by(() => {
    const trimmed = readingHistoryShelfFilter.trim();
    if (!trimmed) return synchronizedReadingHistory.length;
    return synchronizedReadingHistory.filter((item) =>
      matchesShelfLocationFilter(
        item.shelf_location,
        trimmed,
        readingHistoryShelfFilterMode,
      ),
    ).length;
  });
  const historyBulkShelfQuickChips = $derived.by(() => {
    const parsed = parseShelfLocationPath(historyBulkShelfLocation);
    if (parsed.length > 0) return parsed;
    return readingHistoryShelfLocations.slice(0, 3);
  });
  const readingHistoryAcquisitionSources = $derived(
    collectDistinctMetadataValues(
      synchronizedReadingHistory.map((item) => item.acquisition_source),
    ),
  );
  const readingHistoryRecommenders = $derived(
    collectDistinctMetadataValues(
      synchronizedReadingHistory.map((item) => item.recommended_by),
    ),
  );
  const readingHistoryPublishers = $derived(
    collectDistinctMetadataValues(
      synchronizedReadingHistory.map((item) => item.publisher),
    ),
  );
  const readingHistoryImprints = $derived(
    collectDistinctMetadataValues(
      synchronizedReadingHistory.map((item) => item.imprint),
    ),
  );
  const readingHistorySettingPlaceOptions = $derived(
    collectSettingFacetOptions(
      synchronizedReadingHistory.map((item) => item.setting_places),
      { limit: 12 },
    ),
  );
  const readingHistorySettingPeriodOptions = $derived(
    collectSettingFacetOptions(
      synchronizedReadingHistory.map((item) => item.setting_periods),
      { limit: 12 },
    ),
  );

  function toggleSettingPlaceFilter(place: string) {
    readingHistorySettingPlaceFilter =
      readingHistorySettingPlaceFilter.toLowerCase() === place.toLowerCase()
        ? ""
        : place;
    immediate = false;
  }

  function toggleSettingPeriodFilter(period: string) {
    readingHistorySettingPeriodFilter =
      readingHistorySettingPeriodFilter.toLowerCase() === period.toLowerCase()
        ? ""
        : period;
    immediate = false;
  }

  const favoriteReadCount = $derived(
    synchronizedReadingHistory.filter((item) => Boolean(item.is_favorite)).length,
  );

  const matchingReadingHistoryBase = $derived.by(() => {
    return synchronizedReadingHistory.filter((item) => {
      const excluded = Boolean(item.exclude_from_recommendations);
      const matchesExclusion =
        readingHistoryExclusionFilter === "all" ||
        (readingHistoryExclusionFilter === "excluded" ? excluded : !excluded);
      return (
        matchesReadingHistorySearch(item, decisionsSearch) &&
        matchesRatingFilter(item, readingHistoryRatingFilter) &&
        (!readingHistoryFavoritesOnly || Boolean(item.is_favorite)) &&
        matchesLengthFilter(item, readingHistoryLengthFilter) &&
        matchesGenreFilter(item, readingHistoryGenreFilter) &&
        matchesAuthorFilter(item, readingHistoryAuthorFilter) &&
        matchesYearFilter(item, readingHistoryYearFilter) &&
        (readingHistorySeriesFilter === null ||
          item.series_key === readingHistorySeriesFilter) &&
        matchesExclusion &&
        (!readingHistoryOwnedOnly || Boolean(item.owned)) &&
        (!readingHistoryFormatFilter ||
          normalizeBookFormat(item.book_format) === readingHistoryFormatFilter) &&
        matchesShelfLocationFilter(
          item.shelf_location,
          readingHistoryShelfFilter,
          readingHistoryShelfFilterMode,
        ) &&
        matchesCopyConditionFilter(
          item.copy_condition,
          readingHistoryConditionFilter,
        ) &&
        matchesMetadataFilter(
          item.acquisition_source,
          readingHistoryAcquisitionSourceFilter,
        ) &&
        matchesMetadataFilter(
          item.recommended_by,
          readingHistoryRecommendedByFilter,
        ) &&
        matchesMetadataFilter(
          item.publisher,
          readingHistoryPublisherFilter,
        ) &&
        matchesMetadataFilter(
          item.imprint,
          readingHistoryImprintFilter,
        ) &&
        ((!readingHistoryOnLoanOnly && !readingHistoryOnHoldOnly) ||
          (readingHistoryOnLoanOnly &&
            readingHistoryOnHoldOnly &&
            Boolean(item.active_loan)) ||
          (readingHistoryOnHoldOnly &&
            !readingHistoryOnLoanOnly &&
            isLibraryHold(item.active_loan)) ||
          (readingHistoryOnLoanOnly &&
            !readingHistoryOnHoldOnly &&
            isBorrowedOrLentLoan(item.active_loan))) &&
        matchesMoodsAndPaceFilter(
          item,
          readingHistoryMoodFilters,
          readingHistoryPaceFilter,
        ) &&
        matchesSettingPlaceFilter(
          item.setting_places,
          readingHistorySettingPlaceFilter,
        ) &&
        matchesSettingPeriodFilter(
          item.setting_periods,
          readingHistorySettingPeriodFilter,
        ) &&
        matchesCustomFieldFilter(
          customFieldReadValues[String(item.id)],
          activeReadingHistoryCustomFieldDef,
          readingHistoryCustomFieldValue,
          readingHistoryCustomFieldOperator,
        ) &&
        (activeReadingHistorySourceFilter === "all" ||
          item.source === activeReadingHistorySourceFilter) &&
        matchesPersonalTagFilters(item.tags, {
          tags: activeReadingHistoryIncludedTags,
          excludeTags: activeReadingHistoryExcludedTags,
        })
      );
    });
  });

  const readingHistoryCompletenessSummary = $derived(
    computeMetadataCompletenessSummary(matchingReadingHistoryBase),
  );

  const matchingReadingHistoryBeforeInventory = $derived.by(() => {
    if (!readingHistoryMissingFilter) {
      return matchingReadingHistoryBase;
    }
    return matchingReadingHistoryBase.filter((item) =>
      matchesMissingMetadataFilter(item, readingHistoryMissingFilter),
    );
  });

  const readingHistoryShelfAuditSummary = $derived(
    readingHistoryShelfFilter.trim()
      ? computeShelfAuditSummary(matchingReadingHistoryBeforeInventory)
      : null,
  );

  const matchingReadingHistory = $derived.by(() => {
    if (readingHistoryInventoryFilter === "all") {
      return matchingReadingHistoryBeforeInventory;
    }
    return matchingReadingHistoryBeforeInventory.filter((item) =>
      matchesInventoryStatusFilter(
        item.inventory_status,
        readingHistoryInventoryFilter,
      ),
    );
  });

  const readingHistoryScoresPending = $derived.by(() => {
    if (!isScoreReadingHistorySort(readingHistorySort)) return false;
    if (
      readingHistoryScoreState === "loading" ||
      bufferedReadingHistoryScoreCount > 0
    ) {
      return true;
    }
    return matchingReadingHistory.some(
      (item) =>
        item.algorithm_score === null &&
        !attemptedReadingHistoryScoreIds.has(item.id),
    );
  });

  const currentHistoryPresetFilters = $derived<SavedFilterPresetFilters>(
    normalizeFilterPresetFilters("history", {
      q: decisionsSearch,
      genre: readingHistoryGenreFilter ?? "",
      length:
        readingHistoryLengthFilter === "all" ? "" : readingHistoryLengthFilter,
      tag: activeReadingHistoryIncludedTags[0] ?? "",
      tags: activeReadingHistoryIncludedTags,
      exclude_tags: activeReadingHistoryExcludedTags,
      owned_only: readingHistoryOwnedOnly,
      book_format: readingHistoryFormatFilter,
      sort: readingHistorySort,
      rating: readingHistoryRatingFilter,
      year: readingHistoryYearFilter,
      author: readingHistoryAuthorFilter ?? "",
      series_key: readingHistorySeriesFilter ?? "",
      source: activeReadingHistorySourceFilter,
      exclusion: readingHistoryExclusionFilter,
      shelf_location: readingHistoryShelfFilter,
      inventory_status: readingHistoryInventoryFilter,
      copy_condition: readingHistoryConditionFilter,
      acquisition_source: readingHistoryAcquisitionSourceFilter,
      recommended_by: readingHistoryRecommendedByFilter,
      on_loan_only: readingHistoryOnLoanOnly,
      on_hold_only: readingHistoryOnHoldOnly,
      pace: readingHistoryPaceFilter,
      moods: readingHistoryMoodFilters,
      missing_metadata: readingHistoryMissingFilter,
      setting_place: readingHistorySettingPlaceFilter,
      setting_period: readingHistorySettingPeriodFilter,
      ...(hasActiveReadingHistoryCustomFieldFilter
        ? {
            custom_field: {
              field: readingHistoryCustomFieldSlug.trim(),
              operator: readingHistoryCustomFieldOperator,
              value: readingHistoryCustomFieldValue.trim(),
            },
          }
        : {}),
    }),
  );

  function matchesHistoryPresetItem(
    item: ReadingHistoryItem,
    rawFilters: SavedFilterPresetFilters,
  ): boolean {
    const f = normalizeFilterPresetFilters("history", rawFilters);
    const exclusion = f.exclusion ?? "all";
    const excluded = Boolean(item.exclude_from_recommendations);
    const matchesExclusion =
      exclusion === "all" ||
      (exclusion === "excluded" ? excluded : !excluded);
    const lengthFilter: ReadingHistoryLengthFilter =
      f.length === "" ? "all" : f.length;
    const genreFilter = f.genre ? f.genre : null;
    const authorFilter = f.author ? f.author : null;
    const seriesFilter = f.series_key ? f.series_key : null;
    const sourceFilter = f.source && f.source !== "all" ? f.source : "all";
    const onLoanOnly = Boolean(f.on_loan_only);
    const onHoldOnly = Boolean(f.on_hold_only);
    const missingFilter = f.missing_metadata ?? "";
    const inventoryFilter = f.inventory_status ?? "all";
    const presetCustomFieldDef = f.custom_field
      ? customFieldDefinitions.find(
          (def) => def.slug === f.custom_field?.field,
        )
      : undefined;
    const matchesPresetCustomField = f.custom_field
      ? matchesCustomFieldFilter(
          customFieldReadValues[String(item.id)],
          presetCustomFieldDef,
          f.custom_field.value,
          f.custom_field.operator,
        )
      : true;

    return (
      matchesReadingHistorySearch(item, f.q) &&
      matchesRatingFilter(item, f.rating ?? "all") &&
      matchesLengthFilter(item, lengthFilter) &&
      matchesGenreFilter(item, genreFilter) &&
      matchesAuthorFilter(item, authorFilter) &&
      matchesYearFilter(item, f.year ?? "all") &&
      (seriesFilter === null || item.series_key === seriesFilter) &&
      matchesExclusion &&
      (!f.owned_only || Boolean(item.owned)) &&
      (!f.book_format ||
        normalizeBookFormat(item.book_format) === f.book_format) &&
      matchesMetadataFilter(item.shelf_location, f.shelf_location ?? "") &&
      matchesCopyConditionFilter(item.copy_condition, f.copy_condition ?? "") &&
      matchesMetadataFilter(
        item.acquisition_source,
        f.acquisition_source ?? "",
      ) &&
      matchesMetadataFilter(item.recommended_by, f.recommended_by ?? "") &&
      ((!onLoanOnly && !onHoldOnly) ||
        (onLoanOnly && onHoldOnly && Boolean(item.active_loan)) ||
        (onHoldOnly && !onLoanOnly && isLibraryHold(item.active_loan)) ||
        (onLoanOnly &&
          !onHoldOnly &&
          isBorrowedOrLentLoan(item.active_loan))) &&
      matchesMoodsAndPaceFilter(item, f.moods ?? [], f.pace ?? "") &&
      matchesSettingPlaceFilter(item.setting_places, f.setting_place ?? "") &&
      matchesSettingPeriodFilter(
        item.setting_periods,
        f.setting_period ?? "",
      ) &&
      matchesPresetCustomField &&
      (sourceFilter === "all" || item.source === sourceFilter) &&
      matchesPersonalTagFilters(item.tags, { tags: f.tags, excludeTags: f.exclude_tags }) &&
      (!missingFilter || matchesMissingMetadataFilter(item, missingFilter)) &&
      (inventoryFilter === "all" ||
        matchesInventoryStatusFilter(item.inventory_status, inventoryFilter))
    );
  }

  const historyPresetCounts = $derived.by(() => {
    const counts = new Map<string, number>();
    if (
      readingHistoryState !== "ready" &&
      synchronizedReadingHistory.length === 0
    ) {
      return counts;
    }
    for (const preset of savedFilterPresets) {
      if (preset.view !== "history") continue;
      let matched = 0;
      for (const item of synchronizedReadingHistory) {
        if (matchesHistoryPresetItem(item, preset.filters)) {
          matched += 1;
        }
      }
      counts.set(preset.id, matched);
    }
    return counts;
  });

  function applyHistoryFilterPreset(preset: SavedFilterPreset) {
    if (preset.view !== "history") return;
    const f = normalizeFilterPresetFilters("history", preset.filters);
    onSetSearch?.(f.q);
    readingHistoryRatingFilter = f.rating ?? "all";
    readingHistoryLengthFilter = f.length === "" ? "all" : f.length;
    readingHistoryGenreFilter = f.genre ? f.genre : null;
    readingHistoryAuthorFilter = f.author ? f.author : null;
    readingHistoryYearFilter = f.year ?? "all";
    readingHistorySeriesFilter = f.series_key ? f.series_key : null;
    readingHistorySourceFilter =
      f.source && f.source !== "all" ? f.source : "all";
    readingHistoryExclusionFilter = f.exclusion ?? "all";
    readingHistoryIncludedTags = f.tags ?? [];
    readingHistoryExcludedTags = f.exclude_tags ?? [];
    readingHistoryOwnedOnly = Boolean(f.owned_only);
    readingHistoryFormatFilter = f.book_format;
    readingHistoryShelfFilter = f.shelf_location ?? "";
    readingHistoryInventoryFilter = f.inventory_status ?? "all";
    readingHistoryConditionFilter = f.copy_condition ?? "";
    readingHistoryAcquisitionSourceFilter = f.acquisition_source ?? "";
    readingHistoryRecommendedByFilter = f.recommended_by ?? "";
    readingHistoryOnLoanOnly = Boolean(f.on_loan_only);
    readingHistoryOnHoldOnly = Boolean(f.on_hold_only);
    readingHistoryPaceFilter = f.pace ?? "";
    readingHistoryMoodFilters = [...(f.moods ?? [])];
    readingHistoryMissingFilter = f.missing_metadata ?? "";
    readingHistorySettingPlaceFilter = f.setting_place ?? "";
    readingHistorySettingPeriodFilter = f.setting_period ?? "";
    if (f.custom_field) {
      readingHistoryCustomFieldSlug = f.custom_field.field;
      readingHistoryCustomFieldOperator = f.custom_field.operator;
      readingHistoryCustomFieldValue = f.custom_field.value;
    } else {
      readingHistoryCustomFieldSlug = "";
      readingHistoryCustomFieldOperator = "eq";
      readingHistoryCustomFieldValue = "";
    }
    readingHistorySort = normalizeReadingHistorySort(f.sort);
    immediate = false;
    announceActionSuccess(`Applied "${preset.name}" view.`);
  }

  const filteredReadingHistory = $derived(
    sortReadingHistory(
      matchingReadingHistory,
      readingHistorySort,
      readingHistoryScoresPending,
    ),
  );

  $effect(() => {
    if (readingHistoryState !== "ready") return;
    if (
      readingHistorySourceFilter !== "all" &&
      !readingHistorySources.includes(readingHistorySourceFilter)
    ) {
      readingHistorySourceFilter = "all";
    }
  });

  let detailsReadId = $state<number | null>(null);
  let detailsReadIndex = 0;
  let detailsReadOpener = $state.raw<Element | null>(null);
  let BookDetailsModalComponent = $state.raw<
    typeof import("./BookDetailsModal.svelte").default | null
  >(null);

  // An edit can stop a book matching the filters. Keep it in place until its
  // details close, so the dialog does not vanish mid-edit.
  const visibleReadingHistory = $derived.by(() => {
    const visible = filteredReadingHistory.slice(0, visibleCount);
    if (detailsReadId === null || visible.some((item) => item.id === detailsReadId)) {
      return visible;
    }
    const open = synchronizedReadingHistory.find((item) => item.id === detailsReadId);
    return open ? visible.toSpliced(detailsReadIndex, 0, open) : visible;
  });

  async function loadBookDetailsModal() {
    BookDetailsModalComponent ??= (await import("./BookDetailsModal.svelte")).default;
  }

  // Fetch the dialog early so the first Details click opens at once.
  $effect(() => {
    if (isOpen && visibleReadingHistory.length > 0) {
      void loadBookDetailsModal().catch(() => {});
    }
  });

  async function openReadDetails(id: number) {
    if (historyTab !== "books") {
      historyTab = "books";
      await tick();
    }
    const card = document.querySelector(`[data-read-card="${id}"]`);
    if (card?.contains(document.activeElement)) {
      detailsReadOpener = document.activeElement;
    } else {
      // Followed from elsewhere on the page: closing lands on the book's card.
      card?.scrollIntoView({ block: "center" });
      detailsReadOpener = card?.querySelector('[data-card-action="details"]') ?? null;
    }
    detailsReadIndex = Math.max(0, visibleReadingHistory.findIndex((item) => item.id === id));
    detailsReadId = id;
    try {
      await loadBookDetailsModal();
      await tick();
    } catch {
      detailsReadId = null;
      announceActionError("Book details could not be loaded. Try again.");
    }
  }

  function closeReadDetails() {
    if (detailsReadId === null) return;
    // Leaving a field commits its edit, including when Escape closes the dialog.
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    const closedId = detailsReadId;
    flushSync(() => (detailsReadId = null));
    if (visibleReadingHistory.some((item) => item.id === closedId)) return;
    // The book no longer matches the filters, so move on to its neighbour.
    void tick().then(() => {
      if (!isDocumentFocusLost(document, document.activeElement)) return;
      const buttons = document.querySelectorAll<HTMLElement>(
        '[data-read-card] [data-card-action="details"]',
      );
      (
        buttons[Math.min(detailsReadIndex, buttons.length - 1)] ??
        document.querySelector<HTMLElement>("[data-view-heading]")
      )?.focus();
    });
  }

  function leaveReadDetails(next: () => void) {
    closeReadDetails();
    next();
  }

  $effect(() => {
    if (!isOpen) detailsReadId = null;
  });

  const selectedHistoryCount = $derived(selectedHistoryIds.size);
  const selectedHistoryTags = $derived.by(() => {
    if (!selectedHistoryIds.size) return [] as string[];
    const selectedItems = visibleReadingHistory.filter((item) =>
      selectedHistoryIds.has(item.id),
    );
    return collectUniqueTags(selectedItems);
  });

  function focusHistoryBulkToolbarFallback() {
    const selectAllFocusable =
      visibleReadingHistory.length > 0 &&
      historyBulkSelectAllButtonEl !== null &&
      !historyBulkSelectAllButtonEl.disabled
        ? historyBulkSelectAllButtonEl
        : null;
    (
      selectAllFocusable ??
      historyBulkDoneButtonEl ??
      historySelectToggleButtonEl
    )?.focus({ preventScroll: true });
  }

  function reconcileHistorySelection(): Set<number> {
    const pruned = pruneBulkSelectionToVisible(
      selectedHistoryIds,
      visibleReadingHistory,
    );
    if (pruned === null) return selectedHistoryIds;
    const shouldRestoreFocus =
      pruned.size === 0 &&
      typeof document !== "undefined" &&
      historyBulkClearButtonEl !== null &&
      document.activeElement === historyBulkClearButtonEl;
    selectedHistoryIds = pruned;
    if (shouldRestoreFocus) {
      focusHistoryBulkToolbarFallback();
    }
    return pruned;
  }

  $effect(() => {
    if (
      !historySelectMode ||
      readingHistoryState !== "ready" ||
      selectedHistoryIds.size === 0
    ) {
      return;
    }
    reconcileHistorySelection();
  });

  $effect(() => {
    if (
      historyBulkRemoveTag &&
      !selectedHistoryTags.some(
        (tag) => tag.toLowerCase() === historyBulkRemoveTag.toLowerCase(),
      )
    ) {
      historyBulkRemoveTag = "";
    }
  });

  $effect(() => {
    if (!isOpen && (historySelectMode || selectedHistoryIds.size > 0 || historyBulkUndoBanner)) {
      historySelectMode = false;
      selectedHistoryIds = new Set();
      historyBulkTagInput = "";
      historyBulkRemoveTag = "";
      historyBulkOriginalLanguage = "";
      historyBulkCountry = "";
      historyBulkError = "";
      historyBulkUndoBanner = null;
    }
  });

  function toggleHistorySelectMode() {
    if (historySelectMode) {
      exitHistorySelectMode({ restoreFocus: false });
      return;
    }
    historySelectMode = true;
    selectedHistoryIds = new Set();
    historyBulkTagInput = "";
    historyBulkRemoveTag = "";
    historyBulkOriginalLanguage = "";
    historyBulkCountry = "";
    historyBulkError = "";
  }

  function exitHistorySelectMode(
    options: { restoreFocus?: boolean } = { restoreFocus: true },
  ) {
    const hadFocusInside =
      options.restoreFocus !== false &&
      typeof document !== "undefined" &&
      document.activeElement instanceof Node &&
      ((historyBulkBarEl !== null &&
        historyBulkBarEl.contains(document.activeElement)) ||
        (document.activeElement instanceof HTMLElement &&
          document.activeElement.hasAttribute("data-history-select-checkbox")));
    historySelectMode = false;
    selectedHistoryIds = new Set();
    historyBulkTagInput = "";
    historyBulkRemoveTag = "";
    historyBulkOriginalLanguage = "";
    historyBulkCountry = "";
    historyBulkError = "";
    if (hadFocusInside) {
      void tick().then(() => {
        historySelectToggleButtonEl?.focus({ preventScroll: true });
      });
    }
  }

  function toggleHistoryBook(id: number) {
    historyBulkError = "";
    const next = new Set(selectedHistoryIds);
    if (next.has(id)) {
      next.delete(id);
    } else {
      if (next.size >= MAX_BULK_CURATION_IDS) {
        historyBulkError = `You can select up to ${MAX_BULK_CURATION_IDS} books at a time.`;
        return;
      }
      next.add(id);
    }
    selectedHistoryIds = next;
  }

  function selectVisibleHistoryBooks(items: readonly ReadingHistoryItem[]) {
    const limited = items.slice(0, MAX_BULK_CURATION_IDS).map((item) => item.id);
    selectedHistoryIds = new Set(limited);
    historyBulkError =
      items.length > MAX_BULK_CURATION_IDS
        ? `Selected the first ${MAX_BULK_CURATION_IDS} visible books (maximum per batch).`
        : "";
  }

  function clearHistorySelection(
    options: { restoreFocus?: boolean } = { restoreFocus: true },
  ) {
    const shouldRestoreFocus =
      options.restoreFocus !== false &&
      typeof document !== "undefined" &&
      historyBulkClearButtonEl !== null &&
      document.activeElement === historyBulkClearButtonEl;
    selectedHistoryIds = new Set();
    historyBulkRemoveTag = "";
    historyBulkError = "";
    if (shouldRestoreFocus) {
      focusHistoryBulkToolbarFallback();
    }
  }

  async function applyHistoryBulkEdit(action: {
    addTags?: string[];
    removeTags?: string[];
    excludeFromRecommendations?: boolean;
    isFavorite?: boolean;
    originalLanguage?: string | null;
    country?: string | null;
    shelfLocation?: string | null;
  }) {
    if (historyBulkPending) return;
    const ids = [...reconcileHistorySelection()];
    if (!ids.length) {
      historyBulkError = "Select at least one read first.";
      return;
    }
    const addTags = action.addTags ?? [];
    const removeTags = action.removeTags ?? [];
    const hasExclude = action.excludeFromRecommendations !== undefined;
    const hasFavorite = action.isFavorite !== undefined;
    const hasOriginalLanguage = Object.prototype.hasOwnProperty.call(
      action,
      "originalLanguage",
    );
    const hasCountry = Object.prototype.hasOwnProperty.call(action, "country");
    const hasShelfLocation = Object.prototype.hasOwnProperty.call(
      action,
      "shelfLocation",
    );
    if (
      !addTags.length &&
      !removeTags.length &&
      !hasExclude &&
      !hasFavorite &&
      !hasOriginalLanguage &&
      !hasCountry &&
      !hasShelfLocation
    ) {
      return;
    }

    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    historyBulkPending = true;
    historyBulkError = "";
    const actionKey = "reading-history-bulk-edit";
    const trackedMutation = hasExclude
      ? beginScoreMutation?.(actionKey)
      : undefined;
    try {
      const response = await fetch("/api/reading-history/bulk-edit", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          ids,
          add_tags: addTags,
          remove_tags: removeTags,
          ...(hasExclude
            ? { exclude_from_recommendations: action.excludeFromRecommendations }
            : {}),
          ...(hasFavorite ? { is_favorite: action.isFavorite } : {}),
          ...(hasOriginalLanguage
            ? { original_language: action.originalLanguage ?? null }
            : {}),
          ...(hasCountry ? { country: action.country ?? null } : {}),
          ...(hasShelfLocation
            ? { shelf_location: action.shelfLocation ?? null }
            : {}),
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<
        BulkReadingHistoryEditResponse
      > & { message?: string; detail?: string };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Bulk reading history edit could not be saved."),
        );
      }

      const items = Array.isArray(payload.items) ? payload.items : [];
      const changedItems = items.filter((item) => item.changed);
      const cappedCount = Number(payload.capped_count ?? 0);
      const updatedCount = Number(payload.updated ?? 0);

      if (changedItems.length > 0) {
        patchCachedReadingHistoryBulk(
          requestCacheKey,
          changedItems.map((item) => ({
            id: item.id,
            tags: normalizePersonalTags(item.tags),
            exclude_from_recommendations: Boolean(item.exclude_from_recommendations),
            ...(item.is_favorite !== undefined
              ? { is_favorite: Boolean(item.is_favorite) }
              : {}),
            ...(item.original_language !== undefined
              ? { original_language: normalizeOriginalLanguage(item.original_language) }
              : {}),
            ...(item.country !== undefined
              ? { country: normalizeCountry(item.country) }
              : {}),
            ...(item.shelf_location !== undefined
              ? { shelf_location: normalizeShelfLocation(item.shelf_location) }
              : {}),
            source: item.source,
          })),
        );
        if (hasCountry) {
          onHistoryCountriesChanged?.(
            changedItems.map((item) => ({
              id: item.id,
              country: normalizeCountry(item.country),
            })),
          );
        }
        if (hasFavorite) {
          const nextFavCount = getOrCreateReadingHistoryCacheEntry(
            requestCacheKey,
          ).items.filter((entry) => Boolean(entry.is_favorite)).length;
          onFavoritesChanged?.(nextFavCount);
        }
      }

      if (payload.job_id) {
        onScoreJobQueued?.(actionKey, payload, trackedMutation?.seq);
        invalidateReadingHistoryScores();
      }

      if (addTags.length > 0) {
        historyBulkTagInput = "";
      }
      if (removeTags.length > 0) {
        historyBulkRemoveTag = "";
      }
      if (hasOriginalLanguage) {
        historyBulkOriginalLanguage = "";
      }
      if (hasCountry) {
        historyBulkCountry = "";
      }
      if (hasShelfLocation) {
        historyBulkShelfLocation = "";
      }

      const capSuffix =
        cappedCount > 0
          ? ` ${cappedCount} ${cappedCount === 1 ? "book" : "books"} reached the ${MAX_PERSONAL_TAGS}-tag limit.`
          : "";

      let summaryMessage = "";
      if (
        hasFavorite &&
        addTags.length === 0 &&
        removeTags.length === 0 &&
        !hasExclude &&
        !hasOriginalLanguage &&
        !hasCountry &&
        !hasShelfLocation
      ) {
        summaryMessage = action.isFavorite
          ? updatedCount > 0
            ? `Marked ${updatedCount} ${updatedCount === 1 ? "book" : "books"} as ${updatedCount === 1 ? "a favorite" : "favorites"}.`
            : "All selected books were already marked as favorites."
          : updatedCount > 0
            ? `Removed ${updatedCount} ${updatedCount === 1 ? "book" : "books"} from favorites.`
            : "None of the selected books were marked as favorites.";
      } else if (
        hasExclude &&
        addTags.length === 0 &&
        removeTags.length === 0 &&
        !hasOriginalLanguage &&
        !hasCountry
      ) {
        const label = action.excludeFromRecommendations
          ? "Excluded"
          : "Included";
        const prep = action.excludeFromRecommendations ? "from" : "in";
        summaryMessage =
          updatedCount > 0
            ? `${label} ${updatedCount} ${updatedCount === 1 ? "book" : "books"} ${prep} recommendations.`
            : `All selected books were already ${label.toLowerCase()} ${prep} recommendations.`;
      } else if (
        hasOriginalLanguage &&
        addTags.length === 0 &&
        removeTags.length === 0 &&
        !hasExclude &&
        !hasCountry
      ) {
        const langLabel = action.originalLanguage ?? "empty";
        summaryMessage =
          updatedCount > 0
            ? `Set original language to “${langLabel}” on ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`
            : `All selected books already had original language “${langLabel}”.`;
      } else if (
        hasCountry &&
        addTags.length === 0 &&
        removeTags.length === 0 &&
        !hasExclude &&
        !hasOriginalLanguage &&
        !hasShelfLocation
      ) {
        const countryLabel = action.country ?? "empty";
        summaryMessage =
          updatedCount > 0
            ? `Set country to “${countryLabel}” on ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`
            : `All selected books already had country “${countryLabel}”.`;
      } else if (
        hasShelfLocation &&
        addTags.length === 0 &&
        removeTags.length === 0 &&
        !hasExclude &&
        !hasOriginalLanguage &&
        !hasCountry
      ) {
        const shelfLabel = action.shelfLocation;
        summaryMessage = shelfLabel
          ? updatedCount > 0
            ? `Moved ${updatedCount} ${updatedCount === 1 ? "book" : "books"} to “${shelfLabel}”.`
            : `All selected books were already on “${shelfLabel}”.`
          : updatedCount > 0
            ? `Cleared shelf location on ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`
            : "Selected books already had no shelf location.";
      } else if (
        addTags.length > 0 &&
        removeTags.length === 0 &&
        !hasExclude &&
        !hasOriginalLanguage &&
        !hasCountry
      ) {
        summaryMessage =
          updatedCount > 0
            ? `Added ${addTags.length === 1 ? `“${addTags[0]}”` : `${addTags.length} tags`} to ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.${capSuffix}`
            : `All selected books already had ${addTags.length === 1 ? `“${addTags[0]}”` : "those tags"}.${capSuffix}`;
      } else if (
        removeTags.length > 0 &&
        addTags.length === 0 &&
        !hasExclude &&
        !hasOriginalLanguage &&
        !hasCountry
      ) {
        summaryMessage =
          updatedCount > 0
            ? `Removed ${removeTags.length === 1 ? `“${removeTags[0]}”` : `${removeTags.length} tags`} from ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`
            : `None of the selected books had ${removeTags.length === 1 ? `“${removeTags[0]}”` : "those tags"}.`;
      } else {
        summaryMessage = `Updated ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.${capSuffix}`;
      }

      if (changedItems.length > 0) {
        historyBulkUndoBanner = {
          message: summaryMessage,
          restoreItems: changedItems.map((item) => ({
            id: item.id,
            tags: normalizePersonalTags(item.previous_tags),
            exclude_from_recommendations: Boolean(item.previous_excluded),
            ...(hasFavorite
              ? { is_favorite: Boolean(item.previous_favorite) }
              : {}),
            ...(hasOriginalLanguage
              ? {
                  original_language: normalizeOriginalLanguage(
                    item.previous_original_language,
                  ),
                }
              : {}),
            ...(hasCountry
              ? { country: normalizeCountry(item.previous_country) }
              : {}),
            ...(hasShelfLocation
              ? {
                  shelf_location: normalizeShelfLocation(
                    item.previous_shelf_location,
                  ),
                }
              : {}),
          })),
        };
      } else {
        historyBulkUndoBanner = null;
      }
      announceActionSuccess(summaryMessage);
    } catch (error) {
      if (isStale()) return;
      historyBulkError =
        error instanceof Error
          ? error.message
          : "Bulk reading history edit could not be saved.";
    } finally {
      trackedMutation?.finish();
      if (!isStale()) {
        historyBulkPending = false;
      }
    }
  }

  function submitHistoryBulkAddTags() {
    const parsed = parseBulkTagInput(historyBulkTagInput);
    if (!parsed.ok) {
      historyBulkError = parsed.message;
      return;
    }
    void applyHistoryBulkEdit({ addTags: parsed.tags });
  }

  function submitHistoryBulkRemoveTag() {
    if (!historyBulkRemoveTag.trim()) {
      historyBulkError = "Choose a tag to remove.";
      return;
    }
    void applyHistoryBulkEdit({ removeTags: [historyBulkRemoveTag] });
  }

  function submitHistoryBulkOriginalLanguage() {
    const parsed = parseOriginalLanguagePayload(historyBulkOriginalLanguage);
    if (!parsed.ok) {
      historyBulkError = parsed.message;
      return;
    }
    if (!parsed.value) {
      historyBulkError = "Enter an original language to set.";
      return;
    }
    void applyHistoryBulkEdit({ originalLanguage: parsed.value });
  }

  function submitHistoryBulkCountry() {
    const parsed = parseCountryPayload(historyBulkCountry);
    if (!parsed.ok) {
      historyBulkError = parsed.message;
      return;
    }
    if (!parsed.value) {
      historyBulkError = "Enter a country to set.";
      return;
    }
    void applyHistoryBulkEdit({ country: parsed.value });
  }

  function submitHistoryBulkShelfLocation() {
    const parsed = parseShelfLocationPayload(historyBulkShelfLocation);
    if (!parsed.ok) {
      historyBulkError = parsed.message;
      return;
    }
    if (!parsed.value) {
      historyBulkError = "Enter a shelf path to move selected books.";
      return;
    }
    void applyHistoryBulkEdit({ shelfLocation: parsed.value });
  }

  function submitHistoryBulkClearShelfLocation() {
    void applyHistoryBulkEdit({ shelfLocation: null });
  }

  function handleHistoryShelfSelect(
    nextPath: string,
    mode: "branch" | "substring",
  ) {
    readingHistoryShelfFilter = nextPath;
    readingHistoryShelfFilterMode = mode;
    immediate = false;
  }

  function handleHistoryShelfRenamed(result: ShelfRenameResult) {
    renameCachedReadingHistoryShelfLocation(activeCacheKey, (current) => {
      const rewritten = rewriteShelfLocationPrefix(
        current,
        result.from_path,
        result.to_path,
        result.include_descendants,
      );
      return rewritten.ok && rewritten.matched ? rewritten.value : current;
    });
    if (
      readingHistoryShelfFilter.trim() &&
      readingHistoryShelfFilter !== SHELF_FILTER_UNASSIGNED
    ) {
      const rewrittenFilter = rewriteShelfLocationPrefix(
        readingHistoryShelfFilter,
        result.from_path,
        result.to_path,
        result.include_descendants,
      );
      if (rewrittenFilter.ok && rewrittenFilter.matched && rewrittenFilter.value) {
        readingHistoryShelfFilter = rewrittenFilter.value;
      }
    }
    onShelfRenamed?.(result);
    announceActionSuccess(
      `Renamed “${result.from_path}” to “${result.to_path}” across ${result.total_updated} ${result.total_updated === 1 ? "record" : "records"}.`,
    );
  }

  async function undoHistoryBulkEdit() {
    const banner = historyBulkUndoBanner;
    if (!banner || historyBulkUndoPending) return;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    historyBulkUndoPending = true;
    historyBulkError = "";
    const actionKey = "reading-history-bulk-undo";
    const trackedMutation = beginScoreMutation?.(actionKey);
    try {
      const response = await fetch("/api/reading-history/bulk-edit", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          restore_items: banner.restoreItems,
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<
        BulkReadingHistoryEditResponse
      > & { message?: string; detail?: string };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Bulk reading history edit could not be undone."),
        );
      }
      const items = Array.isArray(payload.items) ? payload.items : [];
      if (items.length > 0) {
        patchCachedReadingHistoryBulk(
          requestCacheKey,
          items.map((item) => ({
            id: item.id,
            tags: normalizePersonalTags(item.tags),
            exclude_from_recommendations: Boolean(item.exclude_from_recommendations),
            ...(item.is_favorite !== undefined
              ? { is_favorite: Boolean(item.is_favorite) }
              : {}),
            ...(item.original_language !== undefined
              ? { original_language: normalizeOriginalLanguage(item.original_language) }
              : {}),
            ...(item.country !== undefined
              ? { country: normalizeCountry(item.country) }
              : {}),
            ...(item.shelf_location !== undefined
              ? { shelf_location: normalizeShelfLocation(item.shelf_location) }
              : {}),
            source: item.source,
          })),
        );
        if (
          banner.restoreItems.some((item) =>
            Object.prototype.hasOwnProperty.call(item, "country"),
          )
        ) {
          onHistoryCountriesChanged?.(
            items.map((item) => ({
              id: item.id,
              country: normalizeCountry(item.country),
            })),
          );
        }
        if (
          banner.restoreItems.some((item) =>
            Object.prototype.hasOwnProperty.call(item, "is_favorite"),
          )
        ) {
          const nextFavCount = getOrCreateReadingHistoryCacheEntry(
            requestCacheKey,
          ).items.filter((entry) => Boolean(entry.is_favorite)).length;
          onFavoritesChanged?.(nextFavCount);
        }
      }
      if (payload.job_id) {
        onScoreJobQueued?.(actionKey, payload, trackedMutation?.seq);
        invalidateReadingHistoryScores();
      }
      historyBulkUndoBanner = null;
      announceActionSuccess("Restored previous reading history values.");
    } catch (error) {
      if (isStale()) return;
      announceActionError(
        error instanceof Error
          ? error.message
          : "Bulk reading history edit could not be undone.",
      );
    } finally {
      trackedMutation?.finish();
      if (!isStale()) {
        historyBulkUndoPending = false;
      }
    }
  }

  function dismissHistoryBulkUndoBanner() {
    historyBulkUndoBanner = null;
  }

  function isReadingHistoryItemScorePending(item: ReadingHistoryItem) {
    if (item.algorithm_score !== null) return false;
    if (readingHistoryScoreState === "loading") return true;
    if (readingHistoryScoreState === "error") return false;
    return !attemptedReadingHistoryScoreIds.has(item.id);
  }

  const mountedScoreHost: MountedScoreHost = {
    getItems: () => readingHistory,
    setItems: (next) => {
      readingHistory = next;
    },
    getContext: () => ({
      isOpen,
      ready: readingHistoryState === "ready",
      sort: readingHistorySort,
      visibleItems: visibleReadingHistory,
      matchingItems: matchingReadingHistory,
    }),
    getProfileHeaders: () => profileHeaders,
    onStateChange: (snapshot) => {
      readingHistoryScoreState = snapshot.state;
      readingHistoryScoreError = snapshot.error;
      scoredReadingHistoryCount = snapshot.scoredCount;
      bufferedReadingHistoryScoreCount = snapshot.bufferedCount;
      attemptedReadingHistoryScoreIds = snapshot.attemptedIds;
    },
  };

  let detachScoreHost = untrack(() =>
    activeScoreBundle.attach(mountedScoreHost),
  );

  onDestroy(() => {
    readingHistoryGeneration += 1;
    startedSeriesGeneration += 1;
    anniversariesAbortController?.abort();
    anniversariesAbortController = null;
    syncCacheSnapshot();
    detachScoreHost();
    unsubscribeCachedItems();
    unsubscribeReviewState();
    unsubscribeReviewCommitted();
    unsubscribeExclusionState();
    unsubscribeExclusionScoreRefresh();
    unsubscribeState();
    unsubscribeItem();
    unsubscribeSource();
    unsubscribeRatingCommitted();
    unsubscribeRemoved();
    unsubscribeScoreRefresh();
    unsubscribeDateState();
    unsubscribeDateItem();
    unsubscribeDateItemCommitted();
    unsubscribeDateCommitted();
    unsubscribeDateScoreRefresh();
  });

  const computedStatusMessage = $derived(
    formatReadingHistoryStatus({
      state: readingHistoryState,
      visibleCount: visibleReadingHistory.length,
      matchedCount: filteredReadingHistory.length,
      hasActiveFilter: hasActiveReadingHistoryFilter,
    }),
  );

  $effect(() => {
    statusMessage = computedStatusMessage;
  });

  const READING_HISTORY_RECOVERY_TARGETS = [
    'section[aria-label="Read books"] article [role="radio"][tabindex="0"]',
    'section[aria-label="Read books"] article button:not(:disabled)',
    "#reading-history-rating-filter",
  ] as const;

  const ANNIVERSARIES_RECOVERY_TARGETS = [
    "[data-reading-anniversary-open]",
    '[data-anniversaries-window][aria-pressed="true"]',
    "[data-reading-anniversaries-toggle]",
    ...READING_HISTORY_RECOVERY_TARGETS,
  ] as const;

  async function loadStartedSeries() {
    const generation = ++startedSeriesGeneration;
    const requestCacheKey = activeCacheKey;
    startedSeriesState = "loading";
    startedSeriesError = "";
    try {
      const response = await fetch("/api/reading-history/started-series", {
        headers: profileHeaders,
      });
      const payload = (await response.json().catch(() => ({}))) as {
        items?: StartedSeriesSummaryItem[];
        message?: string;
        detail?: string;
      };
      if (
        generation !== startedSeriesGeneration ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      if (!response.ok || !Array.isArray(payload.items)) {
        throw new Error(
          payloadErrorMessage(payload, "Started series could not be loaded."),
        );
      }
      startedSeries = payload.items;
      startedSeriesState = "ready";
      startedSeriesError = "";
      if (
        readingHistorySeriesFilter !== null &&
        !startedSeries.some(
          (entry) => entry.series_key === readingHistorySeriesFilter,
        )
      ) {
        readingHistorySeriesFilter = null;
      }
    } catch (error) {
      if (
        generation !== startedSeriesGeneration ||
        requestCacheKey !== activeCacheKey
      ) {
        return;
      }
      startedSeries = [];
      startedSeriesState = "error";
      startedSeriesError = clientFetchErrorMessage(
        error,
        "Started series could not be loaded.",
      );
    }
  }

  async function loadReadingHistory(options: { fromRetry?: boolean } = {}) {
    if (readingHistoryState === "loading" || readingHistoryState === "ready")
      return;
    const focusContext = options.fromRetry ? captureRetryFocusContext() : null;
    const generation = ++readingHistoryGeneration;
    const controller = activeScoreBundle.controller;
    const scoreGeneration = controller.nextGeneration();
    readingHistoryState = "loading";
    immediate = true;
    readingHistoryError = "";
    try {
      const response = await fetch("/api/reading-history", {
        headers: profileHeaders,
      });
      const payload = (await response.json().catch(() => ({}))) as {
        items?: ReadingHistoryItem[];
        message?: string;
        detail?: string;
      };
      if (generation !== readingHistoryGeneration) return;
      if (!response.ok || !Array.isArray(payload.items)) {
        throw new Error(
          payloadErrorMessage(payload, "Reading history could not be loaded."),
        );
      }
      const syncedItems = applyDateOverrides(
        applyRatingOverrides(
          payload.items,
          untrack(() => historyRatingOverrides),
        ),
        untrack(() => historyDateOverrides),
      );
      readingHistory = syncedItems;
      immediate = true;
      readingHistoryState = "ready";
      syncCacheSnapshot();
      if (syncedItems.some((item) => Boolean(item.series_key))) {
        void loadStartedSeries();
      } else {
        startedSeriesGeneration += 1;
        startedSeries = [];
        startedSeriesState = "idle";
        startedSeriesError = "";
        readingHistorySeriesFilter = null;
      }
      getOrCreateReadingHistoryCacheEntry(
        activeCacheKey,
      ).appliedScoreRefreshVersion = untrack(() => scoreRefreshVersion);
      if (scoreGeneration === controller.getGeneration()) {
        void controller.onHistoryLoaded(syncedItems, scoreGeneration);
      } else {
        void controller.onHistoryLoaded(
          syncedItems,
          controller.getGeneration(),
        );
      }
      if (focusContext) {
        await tick();
        reconcileRetryFocusAfterUpdate({
          context: focusContext,
          outcome: "ready",
          retryTargets: "[data-reading-history-retry]",
          recoveryTargets: READING_HISTORY_RECOVERY_TARGETS,
        });
      }
    } catch (error) {
      if (generation !== readingHistoryGeneration) return;
      readingHistoryError = clientFetchErrorMessage(
        error,
        "Reading history could not be loaded.",
      );
      readingHistoryState = "error";
      syncCacheSnapshot();
      if (focusContext) {
        await tick();
        reconcileRetryFocusAfterUpdate({
          context: focusContext,
          outcome: "error",
          retryTargets: "[data-reading-history-retry]",
          recoveryTargets: READING_HISTORY_RECOVERY_TARGETS,
        });
      }
    }
  }

  async function retryReadingHistoryScoring() {
    const focusContext = captureRetryFocusContext();
    await activeScoreBundle.controller.retry();
    await tick();
    reconcileRetryFocusAfterUpdate({
      context: focusContext,
      outcome: readingHistoryScoreState === "error" ? "error" : "ready",
      retryTargets: "[data-reading-history-score-retry]",
      recoveryTargets: READING_HISTORY_RECOVERY_TARGETS,
    });
  }

  function invalidateReadingHistoryScores() {
    const entry = getOrCreateReadingHistoryCacheEntry(activeCacheKey);
    entry.needsScoreRefresh = false;
    entry.appliedScoreRefreshVersion = untrack(() => scoreRefreshVersion);
    void activeScoreBundle.controller.invalidate();
  }

  function ensureReadHistoryItemVisible(itemId: number) {
    const sortedIndex = filteredReadingHistory.findIndex((entry) => entry.id === itemId);
    if (sortedIndex >= visibleCount) visibleCount = sortedIndex + 1;
  }

  async function saveReadHistoryDate(
    item: ReadingHistoryItem,
    explicitReadAt?: string | null,
    triggerElement: unknown = null,
  ) {
    if (pendingReadDateIds.has(item.id)) return;
    const savedInput = toReadAtInputValue(item.read_at);
    const hasDraft = Object.prototype.hasOwnProperty.call(
      readDateDrafts,
      item.id,
    );
    const rawDraft =
      explicitReadAt !== undefined
        ? explicitReadAt
        : (hasDraft ? readDateDrafts[item.id] : savedInput).trim();
    if (
      explicitReadAt === undefined &&
      rawDraft === savedInput &&
      !readDateErrors[item.id]
    ) {
      clearReadDateError(item.id);
      return;
    }
    onRefreshToday?.();
    const timeZone = resolveBrowserTimeZone() || browserTimeZone;
    const parsedReadAt =
      rawDraft === null || rawDraft === ""
        ? ({ ok: true, value: undefined } as const)
        : parseOptionalReadAtInput(rawDraft, timeZone);
    const doc = typeof document !== "undefined" ? document : null;
    if (!parsedReadAt.ok) {
      readDateErrors = {
        ...readDateErrors,
        [item.id]: parsedReadAt.message,
      };
      ensureReadHistoryItemVisible(item.id);
      await tick();
      const fieldContainer = doc?.querySelector(
        `[data-read-date-field="${item.id}"]`,
      ) as HTMLFormElement | null;
      if (!focusFirstInvalidControl(fieldContainer)) {
        doc?.getElementById(`read-date-${item.id}`)?.focus({ preventScroll: true });
      }
      return;
    }
    clearReadDateError(item.id);
    if (explicitReadAt !== undefined && item.id in readDateDrafts) {
      const nextDrafts = { ...readDateDrafts };
      delete nextDrafts[item.id];
      readDateDrafts = nextDrafts;
    }
    const nextReadAt = parsedReadAt.value ?? null;
    const focusTargetKind = captureReadHistoryDateFocus(doc, item.id);
    const listIds = visibleReadingHistory.map((entry) => entry.id);
    const idx = listIds.indexOf(item.id);
    const nextFocusId =
      idx >= 0
        ? (listIds[idx + 1] ?? listIds[idx - 1] ?? null)
        : (listIds.find((id) => id !== item.id) ?? null);
    const focusFallbacks = buildReadHistoryDateFocusFallbacks({
      itemId: item.id,
      nextFocusId,
    });
    const updatePromise = dateSession.controller.update(
      item,
      nextReadAt,
      triggerElement,
      explicitReadAt === null,
    );
    if (focusTargetKind) {
      ensureReadHistoryItemVisible(item.id);
      void tick().then(() => {
        reconcileReadHistoryDateFocus({
          doc,
          itemId: item.id,
          targetKind: focusTargetKind,
          fallback: focusFallbacks,
        });
      });
    }
    try {
      await updatePromise;
    } finally {
      if (focusTargetKind) {
        ensureReadHistoryItemVisible(item.id);
        await tick();
        reconcileReadHistoryDateFocus({
          doc,
          itemId: item.id,
          targetKind: focusTargetKind,
          fallback: focusFallbacks,
        });
      }
    }
  }

  let readContentWarningsDrafts = $state<Record<number, string>>({});
  let readContentWarningsErrors = $state<Record<number, string>>({});
  let pendingReadContentWarningsIds = $state<Set<number>>(new Set());

  async function saveReadHistoryContentWarnings(
    item: ReadingHistoryItem,
    explicitValue?: string,
  ) {
    if (pendingReadContentWarningsIds.has(item.id)) return;
    const savedValue = normalizeContentWarningsNote(item.content_warnings);
    const rawValue =
      explicitValue !== undefined
        ? explicitValue
        : Object.prototype.hasOwnProperty.call(readContentWarningsDrafts, item.id)
          ? readContentWarningsDrafts[item.id]
          : (savedValue ?? "");
    const trimmed = rawValue.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (trimmed.length > MAX_CONTENT_WARNINGS_NOTE_LENGTH) {
      readContentWarningsErrors = {
        ...readContentWarningsErrors,
        [item.id]: CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE,
      };
      return;
    }
    const normalized = trimmed || null;
    if (normalized === savedValue) {
      const nextDrafts = { ...readContentWarningsDrafts };
      delete nextDrafts[item.id];
      readContentWarningsDrafts = nextDrafts;
      return;
    }
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const nextPending = new Set(pendingReadContentWarningsIds);
    nextPending.add(item.id);
    pendingReadContentWarningsIds = nextPending;
    if (Object.prototype.hasOwnProperty.call(readContentWarningsErrors, item.id)) {
      const nextErrors = { ...readContentWarningsErrors };
      delete nextErrors[item.id];
      readContentWarningsErrors = nextErrors;
    }
    try {
      const response = await fetch(`/api/reading-history/${item.id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ content_warnings: normalized }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: { content_warnings?: string | null };
        message?: string;
        detail?: string;
      };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Content warning note could not be saved.",
          ),
        );
      }
      const persisted = normalizeContentWarningsNote(
        payload.item && payload.item.content_warnings !== undefined
          ? payload.item.content_warnings
          : normalized,
      );
      markCachedReadingHistoryMetadata(requestCacheKey, item.id, {
        content_warnings: persisted,
      });
      const nextDrafts = { ...readContentWarningsDrafts };
      delete nextDrafts[item.id];
      readContentWarningsDrafts = nextDrafts;
      announceActionSuccess(
        persisted
          ? `Saved content warning note for ${item.title}.`
          : `Cleared content warning note for ${item.title}.`,
      );
    } catch (error) {
      if (isStale()) return;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Content warning note could not be saved.",
      );
      readContentWarningsErrors = {
        ...readContentWarningsErrors,
        [item.id]: errorMessage,
      };
      announceActionError(errorMessage);
    } finally {
      if (!isStale()) {
        const finished = new Set(pendingReadContentWarningsIds);
        finished.delete(item.id);
        pendingReadContentWarningsIds = finished;
      }
    }
  }

  async function saveReadHistoryReview(
    item: ReadingHistoryItem,
    explicitReview?: string,
  ) {
    if (pendingReadReviewIds.has(item.id)) return;
    const savedReview = item.review ?? "";
    const hasDraft = Object.prototype.hasOwnProperty.call(
      readReviewDrafts,
      item.id,
    );
    const rawValue =
      explicitReview !== undefined
        ? explicitReview
        : hasDraft
          ? readReviewDrafts[item.id]
          : savedReview;
    const normalized = normalizeReadReview(rawValue);
    const doc = typeof document !== "undefined" ? document : null;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const focusTargetKind = captureReadHistoryReviewFocus(doc, item.id);
    const listIds = visibleReadingHistory.map((entry) => entry.id);
    const idx = listIds.indexOf(item.id);
    const nextFocusId =
      idx >= 0
        ? (listIds[idx + 1] ?? listIds[idx - 1] ?? null)
        : (listIds.find((id) => id !== item.id) ?? null);
    const focusFallbacks = buildReadHistoryReviewFocusFallbacks({
      itemId: item.id,
      nextFocusId,
    });
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;

    if (normalized.length > MAX_READ_REVIEW_LENGTH) {
      reviewSession.setError(
        requestCacheKey,
        item.id,
        REVIEW_LENGTH_VALIDATION_MESSAGE,
      );
      ensureReadHistoryItemVisible(item.id);
      await tick();
      if (isStale()) return;
      const fieldContainer = doc?.querySelector(
        `[data-read-review-field="${item.id}"]`,
      ) as HTMLFormElement | null;
      if (!focusFirstInvalidControl(fieldContainer)) {
        doc?.getElementById(`read-review-${item.id}`)?.focus({ preventScroll: true });
      }
      return;
    }
    if (explicitReview !== undefined && normalized === "" && savedReview === "") {
      reviewSession.clearDraft(requestCacheKey, item.id);
      reviewSession.clearError(requestCacheKey, item.id);
      if (focusTargetKind) {
        ensureReadHistoryItemVisible(item.id);
        await tick();
        if (isStale()) return;
        reconcileReadHistoryReviewFocus({
          doc,
          itemId: item.id,
          targetKind: focusTargetKind,
          fallback: focusFallbacks,
        });
      }
      return;
    }
    if (
      explicitReview === undefined &&
      normalized === savedReview &&
      !readReviewErrors[item.id]
    ) {
      reviewSession.clearDraft(requestCacheKey, item.id);
      reviewSession.clearError(requestCacheKey, item.id);
      if (focusTargetKind) {
        ensureReadHistoryItemVisible(item.id);
        await tick();
        if (isStale()) return;
        reconcileReadHistoryReviewFocus({
          doc,
          itemId: item.id,
          targetKind: focusTargetKind,
          fallback: focusFallbacks,
        });
      }
      return;
    }
    try {
      await reviewSession.saveReview({
        cacheKey: requestCacheKey,
        id: item.id,
        title: item.title,
        review: normalized,
        ...(explicitReview !== undefined ? { draft: explicitReview } : {}),
        profileHeaders,
      });
    } finally {
      if (!isStale() && focusTargetKind) {
        ensureReadHistoryItemVisible(item.id);
        await tick();
        if (!isStale()) {
          reconcileReadHistoryReviewFocus({
            doc,
            itemId: item.id,
            targetKind: focusTargetKind,
            fallback: focusFallbacks,
          });
        }
      }
    }
  }

  async function toggleReadExclusion(item: ReadingHistoryItem) {
    if (pendingExclusionIds.has(item.id)) return;
    await exclusionSession.toggleExclusion({
      cacheKey: activeCacheKey,
      id: item.id,
      title: item.title,
      previousExcluded: Boolean(item.exclude_from_recommendations),
      profileHeaders,
    });
  }

  async function toggleReadFavorite(item: ReadingHistoryItem) {
    if (pendingFavoriteIds.has(item.id)) return;
    const generation = readingHistoryGeneration;
    const requestCacheKey = activeCacheKey;
    const isStale = () =>
      generation !== readingHistoryGeneration ||
      requestCacheKey !== activeCacheKey;
    const previousFavorite = Boolean(item.is_favorite);
    const nextFavorite = !previousFavorite;
    const nextPending = new Set(pendingFavoriteIds);
    nextPending.add(item.id);
    pendingFavoriteIds = nextPending;

    markCachedReadingHistoryFavorite(requestCacheKey, item.id, {
      is_favorite: nextFavorite,
    });
    const optimisticCount = getOrCreateReadingHistoryCacheEntry(
      requestCacheKey,
    ).items.filter((entry) => Boolean(entry.is_favorite)).length;
    onFavoritesChanged?.(optimisticCount);

    try {
      const response = await fetch(`/api/reading-history/${item.id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ is_favorite: nextFavorite }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: Partial<ReadingHistoryItem>;
        message?: string;
        detail?: string;
      };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            nextFavorite
              ? "Favorite could not be saved."
              : "Favorite could not be removed.",
          ),
        );
      }
      const committedFavorite =
        payload.item && typeof payload.item.is_favorite === "boolean"
          ? payload.item.is_favorite
          : nextFavorite;
      markCachedReadingHistoryFavorite(requestCacheKey, item.id, {
        is_favorite: committedFavorite,
        ...(typeof payload.item?.source === "string" && payload.item.source
          ? { source: payload.item.source }
          : {}),
      });
      const committedCount = getOrCreateReadingHistoryCacheEntry(
        requestCacheKey,
      ).items.filter((entry) => Boolean(entry.is_favorite)).length;
      onFavoritesChanged?.(committedCount);
      announceActionSuccess(
        committedFavorite
          ? `Marked “${item.title}” as a favorite.`
          : `Removed “${item.title}” from favorites.`,
      );
    } catch (error) {
      if (isStale()) return;
      markCachedReadingHistoryFavorite(requestCacheKey, item.id, {
        is_favorite: previousFavorite,
      });
      const rollbackCount = getOrCreateReadingHistoryCacheEntry(
        requestCacheKey,
      ).items.filter((entry) => Boolean(entry.is_favorite)).length;
      onFavoritesChanged?.(rollbackCount);
      announceActionError(
        error instanceof Error
          ? error.message
          : "Favorite status could not be updated.",
      );
    } finally {
      if (!isStale()) {
        const cleaned = new Set(pendingFavoriteIds);
        cleaned.delete(item.id);
        pendingFavoriteIds = cleaned;
      }
    }
  }

  $effect(() => {
    const nextCacheKey = cacheKey;
    const currentRefreshVersion = scoreRefreshVersion;
    if (nextCacheKey !== activeCacheKey) {
      detachScoreHost();
      unsubscribeCachedItems();
      unsubscribeReviewState();
      unsubscribeReviewCommitted();
      unsubscribeExclusionState();
      pendingRemovedCacheIds.clear();
      activeScoreBundle.controller.reset();
      activeCacheKey = nextCacheKey;
      readingHistoryGeneration += 1;
      startedSeriesGeneration += 1;
      startedSeries = [];
      startedSeriesSortByKey = {};
      startedSeriesState = "idle";
      startedSeriesError = "";
      const entry = getOrCreateReadingHistoryCacheEntry(nextCacheKey);
      activeScoreBundle = getOrCreateScoreBundle(entry);
      readingHistory = entry.items;
      readDateDrafts = {};
      readDateErrors = {};
      openReadTagsIds = new Set();
      readTagInputs = {};
      readTagErrors = {};
      pendingReadTagsIds = new Set();
      historySelectMode = false;
      selectedHistoryIds = new Set();
      historyBulkTagInput = "";
      historyBulkRemoveTag = "";
      historyBulkPending = false;
      historyBulkError = "";
      historyBulkOriginalLanguage = "";
      historyBulkCountry = "";
      historyBulkUndoPending = false;
      historyBulkUndoBanner = null;
      readingHistoryState = entry.state === "loading" ? "idle" : entry.state;
      readingHistoryError = entry.error;
      readingHistoryRatingFilter = "all";
      readingHistoryLengthFilter = "all";
      readingHistoryGenreFilter = null;
      readingHistoryAuthorFilter = null;
      readingHistoryYearFilter = "all";
      readingHistorySeriesFilter = null;
      readingHistorySourceFilter = "all";
      readingHistoryExclusionFilter = "all";
      readingHistoryIncludedTags = [];
      readingHistoryExcludedTags = [];
      readingHistoryOwnedOnly = false;
      readingHistoryFavoritesOnly = false;
      pendingFavoriteIds = new Set();
      readingHistoryFormatFilter = "";
      readingHistoryShelfFilter = "";
      readingHistoryInventoryFilter = "all";
      readingHistoryConditionFilter = "";
      readingHistoryAcquisitionSourceFilter = "";
      readingHistoryRecommendedByFilter = "";
      readingHistoryOnLoanOnly = false;
      readingHistoryOnHoldOnly = false;
      readingHistoryPaceFilter = "";
      readingHistoryMoodFilters = [];
      readingHistoryMissingFilter = "";
      metadataAuditOpen = false;
      pendingReadMetadataIds = new Set();
      readMetadataErrors = {};
      openBookQuotesIds = new Set();
      openNewQuoteIds = new Set();
      newQuoteDrafts = {};
      newQuoteErrors = {};
      editingQuoteByReadId = {};
      editQuoteErrors = {};
      quoteActionErrors = {};
      pendingQuoteReadIds = new Set();
      quotesSearchAbortController?.abort();
      quotesSearchAbortController = null;
      quotesSearchOpen = false;
      quotesSearchQuery = "";
      quotesSearchReviewState = "";
      quotesSearchState = "idle";
      quotesSearchResults = [];
      quotesSearchTotal = 0;
      quotesSearchError = "";
      quotesExportPending = null;
      quotesExportError = "";
      restoringQuoteId = null;
      quotesImportAbortController?.abort();
      quotesImportAbortController = null;
      quotesImportOpen = false;
      quotesImportFiles = [];
      quotesImportFileName = "";
      quotesImportState = "idle";
      quotesImportError = "";
      quotesImportPreview = null;
      quotesImportResult = null;

      resurfacedQuoteAbortController?.abort();
      resurfacedQuoteAbortController = null;
      anniversariesAbortController?.abort();
      anniversariesAbortController = null;
      anniversariesRequestSeq += 1;
      anniversariesWindow = "week";
      anniversariesExpanded = true;
      anniversariesItems = [];
      anniversariesHasWeekMatches = false;
      anniversariesState = "idle";
      anniversariesError = "";
      resurfacedQuote = null;
      resurfacedQuoteTotal = 0;
      resurfacedQuoteDueCount = 0;
      resurfacedQuoteRetiredCount = 0;
      resurfacedQuoteMasteredCount = 0;
      resurfacedQuoteArchivedCount = 0;
      resurfacedQuoteIsDue = true;
      resurfacedQuoteNextDueAt = null;
      previewUpcomingQuote = false;
      resurfacedQuoteState = "idle";
      resurfacedQuoteError = "";
      pendingReadLoanIds = new Set();
      readLoanErrors = {};
      pendingReadAwardIds = new Set();
      readAwardErrors = {};
      pendingReadComponentIds = new Set();
      readComponentErrors = {};
      pendingReadCopyIds = new Set();
      readCopyErrors = {};
      detailsReadId = null;
      unsubscribeCachedItems = subscribeCachedReadingHistoryItems(
        nextCacheKey,
        handleCachedItemsUpdate,
      );
      unsubscribeReviewState = reviewSession.subscribeState(
        nextCacheKey,
        handleReviewStateUpdate,
      );
      unsubscribeReviewCommitted = reviewSession.subscribeItemCommitted(
        nextCacheKey,
        (id, patch) => {
          applyCommittedHistoryPatch(id, patch, "review");
        },
      );
      unsubscribeExclusionState = exclusionSession.subscribeState(
        nextCacheKey,
        handleExclusionStateUpdate,
      );
      detachScoreHost = activeScoreBundle.attach(mountedScoreHost);
    }

    if (readingHistoryState === "idle") {
      void loadReadingHistory();
      return;
    }

    if (readingHistoryState === "ready") {
      if (
        readingHistory.some((item) => Boolean(item.series_key)) &&
        untrack(() => startedSeriesState) === "idle"
      ) {
        void loadStartedSeries();
      }
      const currentAnniversariesState = untrack(() => anniversariesState);
      if (
        isOpen &&
        readingHistory.length > 0 &&
        (currentAnniversariesState === "idle" ||
          currentAnniversariesState === "error")
      ) {
        void loadReadingAnniversaries(untrack(() => anniversariesWindow));
      }
      const entry = getOrCreateReadingHistoryCacheEntry(activeCacheKey);
      if (
        entry.needsScoreRefresh ||
        entry.appliedScoreRefreshVersion !== currentRefreshVersion
      ) {
        entry.needsScoreRefresh = false;
        entry.appliedScoreRefreshVersion = currentRefreshVersion;
        void activeScoreBundle.controller.invalidate();
      }
    }
  });

  $effect(() => {
    const open = isOpen;
    const ready = readingHistoryState === "ready";
    const sort = readingHistorySort;
    const visible = visibleReadingHistory;
    const matching = matchingReadingHistory;
    void sort;
    void visible;
    void matching;
    if (!ready) return;
    untrack(() => {
      if (open || bufferedReadingHistoryScoreCount > 0) {
        void activeScoreBundle.controller.sync();
      }
    });
  });
</script>

<section
  aria-label="Read books"
  aria-busy={readingHistoryState === "idle" || readingHistoryState === "loading"}
  class="min-w-0"
>
  {#if readingHistoryState === "ready" && synchronizedReadingHistory.length > 0}
    <SegmentedTabs
      tabs={[
        { value: "books", label: "Books", panelId: "reading-history-panel-books" },
        { value: "stats", label: "Stats", panelId: "reading-history-panel-stats" },
      ]}
      bind:value={historyTab}
      variant="underline"
      activeClass="text-surface-950-50"
      inactiveClass="text-surface-800-200 hover:text-surface-950-50"
      ariaLabel="Reading history sections"
      idPrefix="reading-history-tab"
      class="mb-5 flex min-w-0 flex-wrap items-center gap-2"
    />
    <div
      id="reading-history-panel-stats"
      role="tabpanel"
      aria-labelledby="reading-history-tab-stats"
      hidden={historyTab !== "stats"}
      data-history-stats
    >
      <section
        aria-labelledby="reading-history-taste-heading"
        class="card mb-5 min-w-0 bg-surface-50-950/60 p-4 sm:p-5"
        data-taste-summary
      >
        <div class="flex flex-wrap items-center justify-between gap-3">
          <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
            <p
              id="reading-history-taste-heading"
              class="text-base font-semibold text-surface-950-50"
            >
              Your reading taste
            </p>
            <span
              data-taste-scope
              class={`badge rounded-full px-2.5 py-0.5 text-xs font-medium tabular-nums ${readingHistoryYearFilter !== "all" ? "preset-tonal-primary" : "preset-tonal-surface border border-surface-300-700/60"}`}
            >
              {tasteScopeLabel}
            </span>
            <p
              class="text-reflow text-xs text-surface-700-300 tabular-nums"
              data-taste-summary-stats
            >
              {tasteSummaryStatsText}
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            {#if hasActiveTasteFilters}
              <button
                type="button"
                data-clear-taste-filters
                class="btn btn-xs btn-reflow min-h-10 text-primary-700-300 underline-offset-2 hover:underline"
                onclick={clearTasteFilters}
              >
                Clear taste filters
              </button>
            {/if}
            <button
              bind:this={goalToggleButtonEl}
              type="button"
              id="reading-history-goal-toggle"
              data-reading-goal-toggle
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface border-surface-300-700/60"
              aria-expanded={goalFormOpen}
              aria-controls="reading-history-goal-form"
              aria-label={activeYearGoal
                ? `Edit ${activeGoalYear} reading goal`
                : `Set ${activeGoalYear} reading goal`}
              onclick={toggleGoalForm}
            >
              {activeYearGoal ? "Edit goal" : `Set ${activeGoalYear} goal`}
            </button>
            {#if hasActiveTasteFilters || readingHistorySeriesFilter !== null}
              <button
                type="button"
                data-show-filtered-books
                class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-filled-primary-500"
                onclick={() => void showFilteredBooks()}
              >
                Show {filteredReadingHistory.length} {filteredReadingHistory.length === 1 ? "book" : "books"}
              </button>
            {/if}
          </div>
        </div>
        {#if goalProgress.hasGoal || goalFormOpen}
          <div
            data-reading-goal-strip
            data-reading-goal-year={activeGoalYear}
            class="mt-4 border-t border-surface-300-700/40 pt-4"
          >
            <div class="flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
              {#if goalProgress.hasGoal}
                {const activeGoalCount =
                  $derived((goalProgress.booksTarget !== null ? 1 : 0) +
                  (goalProgress.pagesTarget !== null ? 1 : 0) +
                  (goalProgress.hoursTarget !== null ? 1 : 0))}
                <div
                  class={`grid min-w-0 flex-1 grid-cols-1 gap-4 ${activeGoalCount >= 3 ? "md:grid-cols-3" : activeGoalCount === 2 ? "md:grid-cols-2" : ""}`}
                >
                  {#if goalProgress.booksTarget !== null && goalProgress.booksPercent !== null}
                    <div class="min-w-0 space-y-1.5" data-reading-goal-books>
                      <div class="flex flex-wrap items-baseline justify-between gap-2">
                        <span class="text-xs font-medium text-surface-950-50">
                          {readingHistoryYearFilter === activeGoalYear
                            ? "Books"
                            : `${activeGoalYear} books`}
                        </span>
                        <span
                          class="text-reflow text-xs text-surface-700-300 tabular-nums"
                          data-reading-goal-books-label
                        >
                          {goalProgress.booksRead.toLocaleString("en-US")} / {goalProgress.booksTarget.toLocaleString("en-US")} books
                        </span>
                      </div>
                      <div
                        role="progressbar"
                        aria-label={`${activeGoalYear} books reading goal`}
                        aria-valuenow={goalProgress.booksRead}
                        aria-valuemin={0}
                        aria-valuemax={goalProgress.booksTarget}
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      >
                        <div
                          class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                          style={`width: ${goalProgress.booksPercent.toFixed(1)}%`}
                        ></div>
                      </div>
                    </div>
                  {/if}
                  {#if goalProgress.pagesTarget !== null && goalProgress.pagesPercent !== null}
                    <div class="min-w-0 space-y-1.5" data-reading-goal-pages>
                      <div class="flex flex-wrap items-baseline justify-between gap-2">
                        <span class="text-xs font-medium text-surface-950-50">
                          {readingHistoryYearFilter === activeGoalYear
                            ? "Pages"
                            : `${activeGoalYear} pages`}
                        </span>
                        <span
                          class="text-reflow text-xs text-surface-700-300 tabular-nums"
                          data-reading-goal-pages-label
                        >
                          {goalProgress.pagesRead.toLocaleString("en-US")} / {goalProgress.pagesTarget.toLocaleString("en-US")} pages{#if goalProgress.booksRead > 0 && goalProgress.booksWithPageCount < goalProgress.booksRead}{" "}({goalProgress.booksWithPageCount} of {goalProgress.booksRead} {goalProgress.booksRead === 1 ? "book" : "books"} with page count){/if}
                        </span>
                      </div>
                      <div
                        role="progressbar"
                        aria-label={`${activeGoalYear} pages reading goal`}
                        aria-valuenow={goalProgress.pagesRead}
                        aria-valuemin={0}
                        aria-valuemax={goalProgress.pagesTarget}
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      >
                        <div
                          class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                          style={`width: ${goalProgress.pagesPercent.toFixed(1)}%`}
                        ></div>
                      </div>
                      {#if goalMetadataGaps.missingPageCount > 0}
                        <button
                          type="button"
                          data-reading-goal-missing-pages-btn
                          class="focus-ring inline-flex min-h-8 items-center rounded-md text-xs font-medium text-primary-700-300 underline-offset-2 hover:underline"
                          onclick={() =>
                            void jumpToMissingMetadataFilter("page_count", {
                              year: activeGoalYear,
                            })}
                        >
                          {goalMetadataGaps.missingPageCount} {goalMetadataGaps.missingPageCount === 1 ? "read" : "reads"} missing page count — filter to fix
                        </button>
                      {/if}
                    </div>
                  {/if}
                  {#if goalProgress.hoursTarget !== null && goalProgress.hoursPercent !== null}
                    <div class="min-w-0 space-y-1.5" data-reading-goal-hours>
                      <div class="flex flex-wrap items-baseline justify-between gap-2">
                        <span class="text-xs font-medium text-surface-950-50">
                          {readingHistoryYearFilter === activeGoalYear
                            ? "Listening hours"
                            : `${activeGoalYear} listening hours`}
                        </span>
                        <span
                          class="text-reflow text-xs text-surface-700-300 tabular-nums"
                          data-reading-goal-hours-label
                        >
                          {formatListeningHours(goalProgress.listeningMinutes)} / {goalProgress.hoursTarget.toLocaleString("en-US")} hrs{#if goalProgress.booksWithAudioMinutes > 0}{" "}({goalProgress.booksWithAudioMinutes} {goalProgress.booksWithAudioMinutes === 1 ? "audiobook" : "audiobooks"}){/if}
                        </span>
                      </div>
                      <div
                        role="progressbar"
                        aria-label={`${activeGoalYear} listening hours reading goal`}
                        aria-valuenow={Math.round(goalProgress.listeningHours * 10) / 10}
                        aria-valuemin={0}
                        aria-valuemax={goalProgress.hoursTarget}
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      >
                        <div
                          class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                          style={`width: ${goalProgress.hoursPercent.toFixed(1)}%`}
                        ></div>
                      </div>
                      {#if goalMetadataGaps.missingAudioMinutes > 0}
                        <button
                          type="button"
                          data-reading-goal-missing-audio-btn
                          class="focus-ring inline-flex min-h-8 items-center rounded-md text-xs font-medium text-primary-700-300 underline-offset-2 hover:underline"
                          onclick={() =>
                            void jumpToMissingMetadataFilter("audio_minutes", {
                              year: activeGoalYear,
                              clearFormat: true,
                            })}
                        >
                          {goalMetadataGaps.missingAudioMinutes} {goalMetadataGaps.missingAudioMinutes === 1 ? "audiobook" : "audiobooks"} missing duration — filter to fix
                        </button>
                      {/if}
                    </div>
                  {/if}
                </div>
              {/if}
              {#if goalFormOpen}
                <form
                  id="reading-history-goal-form"
                  method="POST"
                  action="?/saveReadingGoal"
                  novalidate
                  {@attach enhance(handleSaveGoalEnhance)}
                  data-reading-goal-form
                  class={`flex min-w-0 flex-col gap-2 ${goalProgress.hasGoal ? "xl:border-l xl:border-surface-300-700/40 xl:pl-5" : "w-full"}`}
                >
                  <ProfileField {profileId} view={activeView} />
                  <input type="hidden" name="year" value={activeGoalYear} />
                  <div class="flex flex-wrap items-end gap-2.5">
                    <div class="flex flex-col gap-1">
                      <label
                        for="reading-goal-books-input"
                        class="text-xs font-medium text-surface-700-300"
                      >
                        Books target
                      </label>
                      <input
                        bind:this={goalBooksInputEl}
                        id="reading-goal-books-input"
                        name="books_target"
                        type="number"
                        inputmode="numeric"
                        min={READING_GOAL_MIN_BOOKS}
                        max={READING_GOAL_MAX_BOOKS}
                        step={1}
                        placeholder="e.g. 24"
                        aria-invalid={goalFormError ? "true" : undefined}
                        data-reading-goal-books-input
                        bind:value={goalBooksDraft}
                        onfocus={() => onRefreshToday?.()}
                        onkeydown={handleGoalFormKeydown}
                        oninput={() => {
                          if (goalFormError) goalFormError = "";
                        }}
                        class="input focus-ring min-h-10 w-24 bg-surface-50-950 px-2.5 text-sm tabular-nums"
                      />
                    </div>
                    <div class="flex flex-col gap-1">
                      <label
                        for="reading-goal-pages-input"
                        class="text-xs font-medium text-surface-700-300"
                      >
                        Pages target
                      </label>
                      <input
                        id="reading-goal-pages-input"
                        name="pages_target"
                        type="number"
                        inputmode="numeric"
                        min={READING_GOAL_MIN_PAGES}
                        max={READING_GOAL_MAX_PAGES}
                        step={1}
                        placeholder="e.g. 8000"
                        aria-invalid={goalFormError ? "true" : undefined}
                        data-reading-goal-pages-input
                        bind:value={goalPagesDraft}
                        onfocus={() => onRefreshToday?.()}
                        onkeydown={handleGoalFormKeydown}
                        oninput={() => {
                          if (goalFormError) goalFormError = "";
                        }}
                        class="input focus-ring min-h-10 w-28 bg-surface-50-950 px-2.5 text-sm tabular-nums"
                      />
                    </div>
                    <div class="flex flex-col gap-1">
                      <label
                        for="reading-goal-hours-input"
                        class="text-xs font-medium text-surface-700-300"
                      >
                        Listening hours
                      </label>
                      <input
                        id="reading-goal-hours-input"
                        name="hours_target"
                        type="number"
                        inputmode="numeric"
                        min={READING_GOAL_MIN_HOURS}
                        max={READING_GOAL_MAX_HOURS}
                        step={1}
                        placeholder="e.g. 100"
                        aria-invalid={goalFormError ? "true" : undefined}
                        data-reading-goal-hours-input
                        bind:value={goalHoursDraft}
                        onfocus={() => onRefreshToday?.()}
                        onkeydown={handleGoalFormKeydown}
                        oninput={() => {
                          if (goalFormError) goalFormError = "";
                        }}
                        class="input focus-ring min-h-10 w-24 bg-surface-50-950 px-2.5 text-sm tabular-nums"
                      />
                    </div>
                    <button
                      type="submit"
                      data-reading-goal-save
                      aria-disabled={goalPending || undefined}
                      aria-busy={goalPending}
                      class="btn btn-sm btn-reflow focus-ring min-h-10 shrink-0 preset-filled-primary-500"
                    >
                      Save goal
                    </button>
                    {#if activeYearGoal}
                      <button
                        type="submit"
                        name="clear"
                        value="1"
                        formnovalidate
                        data-reading-goal-clear
                        aria-disabled={goalPending || undefined}
                        aria-busy={goalPending}
                        class="btn btn-sm btn-reflow focus-ring min-h-10 shrink-0 preset-tonal-surface border-surface-300-700/60"
                      >
                        Clear goal
                      </button>
                    {/if}
                  </div>
                  {#if goalFormError}
                    <InlineAlert message={goalFormError} />
                  {/if}
                </form>
              {/if}
            </div>
          </div>
        {/if}
        <ReadingChallengesSection
          challenges={readingChallenges}
          shortlistBooks={challengeShortlistBooks}
          readBooks={readingHistory}
          defaultYear={activeGoalYear}
          {profileId}
          {activeView}
          onChallengesUpdated={onReadingChallengesUpdated}
          onSearchPrompt={onSearchChallengePrompt}
          onSuccess={announceActionSuccess}
          onError={announceActionError}
        />
        <ReadingWrapUpSection
          items={synchronizedReadingHistory}
          readingGoals={normalizedReadingGoals}
          defaultYear={activeGoalYear}
          {dnfDecisions}
          {decisionsHasMore}
          {shortlistBooks}
          {shortlistCount}
          {shortlistLoaded}
          customLists={effectiveCustomLists}
          onSuccess={announceActionSuccess}
        />
        <BookSpendingSection
          readItems={synchronizedReadingHistory}
          {shortlistBooks}
          {shortlistCount}
          {shortlistLoaded}
          {todayIsoDate}
          profileId={profileId ?? undefined}
        />
          <div
            id="reading-history-taste-summary-body"
            class="mt-4 grid grid-cols-1 gap-5 border-t border-surface-300-700/40 pt-4 md:grid-cols-2 xl:grid-cols-3"
          >
            <div class="min-w-0" role="group" aria-labelledby="taste-rating-distribution-label">
              <p id="taste-rating-distribution-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Rating distribution
              </p>
              <div class="space-y-1">
                {#each tasteSummary.ratingBands as band (band.key)}
                  {const active = $derived(readingHistoryRatingFilter === band.key)}
                  <button
                    type="button"
                    aria-pressed={active}
                    data-taste-rating-band={band.key}
                    class={`flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                    onclick={() => toggleStarBandFilter(band.key)}
                  >
                    <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                      <span class="min-w-0 truncate">{band.label}</span>
                      <span class="shrink-0">{band.count}</span>
                    </span>
                    <span
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <span
                        class={`block h-full rounded-full transition-[width] ${active ? "bg-primary-500" : band.key === "unrated" ? "bg-surface-500/70" : "bg-primary-500/75"}`}
                        style={`width: ${band.percentage.toFixed(1)}%`}
                      ></span>
                    </span>
                  </button>
                {/each}
              </div>
            </div>
            <div class="min-w-0" role="group" aria-labelledby="taste-book-length-label">
              <p id="taste-book-length-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Book length
              </p>
              <div class="space-y-1">
                {#each tasteSummary.lengthBuckets as bucket (bucket.key)}
                  {const active = $derived(readingHistoryLengthFilter === bucket.key)}
                  <button
                    type="button"
                    aria-pressed={active}
                    data-taste-length={bucket.key}
                    class={`flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                    onclick={() => toggleLengthFilter(bucket.key)}
                  >
                    <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                      <span class="min-w-0 truncate">{bucket.label}</span>
                      <span class="shrink-0">{bucket.count}</span>
                    </span>
                    <span
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <span
                        class={`block h-full rounded-full transition-[width] ${active ? "bg-primary-500" : bucket.key === "unknown" ? "bg-surface-500/70" : "bg-primary-500/75"}`}
                        style={`width: ${bucket.percentage.toFixed(1)}%`}
                      ></span>
                    </span>
                  </button>
                {/each}
              </div>
            </div>
            <div class="min-w-0" role="group" aria-labelledby="taste-top-genres-label">
              <p id="taste-top-genres-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Top genres
              </p>
              {#if tasteSummary.topGenres.length > 0}
                <div class="space-y-1">
                  {#each tasteSummary.topGenres as genre (genre.key)}
                    {const active = $derived(readingHistoryGenreFilter === genre.key)}
                    <button
                      type="button"
                      aria-pressed={active}
                      data-taste-genre={genre.key}
                      class={`flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                      onclick={() => toggleGenreFilter(genre.key)}
                    >
                      <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                        <span class="min-w-0 truncate">{genre.name}</span>
                        <span class="shrink-0 text-surface-700-300">
                          {genre.meanRating !== null
                            ? `${genre.count} · ${genre.meanRating.toFixed(1)}★`
                            : `${genre.count} · Unrated`}
                        </span>
                      </span>
                      <span
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        aria-hidden="true"
                      >
                        <span
                          class={`block h-full rounded-full transition-[width] ${active ? "bg-primary-500" : "bg-primary-500/75"}`}
                          style={`width: ${genre.percentage.toFixed(1)}%`}
                        ></span>
                      </span>
                    </button>
                  {/each}
                </div>
              {:else}
                <p class="text-xs text-surface-700-300">No verified genre data yet.</p>
              {/if}
            </div>
            <div class="min-w-0" role="group" aria-labelledby="taste-moods-label" data-taste-moods>
              <p id="taste-moods-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Moods
              </p>
              {#if tasteSummary.moods.length > 0}
                <div class="space-y-1">
                  {#each tasteSummary.moods as mood (mood.key)}
                    {const active = $derived(readingHistoryMoodFilters.includes(mood.key))}
                    <button
                      type="button"
                      aria-pressed={active}
                      data-taste-mood={mood.key}
                      class={`focus-ring flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors motion-reduce:transition-none ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                      onclick={() => toggleMoodFilter(mood.key)}
                    >
                      <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                        <span class="min-w-0 truncate">{mood.label}</span>
                        <span class="shrink-0 text-surface-700-300">
                          {mood.meanRating !== null
                            ? `${mood.count} · ${mood.meanRating.toFixed(1)}★`
                            : `${mood.count} · Unrated`}
                        </span>
                      </span>
                      <span
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        aria-hidden="true"
                      >
                        <span
                          class={`block h-full rounded-full transition-[width] motion-reduce:transition-none ${active ? "bg-primary-500" : "bg-primary-500/75"}`}
                          style={`width: ${mood.percentage.toFixed(1)}%`}
                        ></span>
                      </span>
                    </button>
                  {/each}
                </div>
              {:else}
                <p data-taste-moods-empty class="text-xs text-surface-700-300">
                  No mood tags recorded yet.
                </p>
              {/if}
            </div>
            <div class="min-w-0" role="group" aria-labelledby="taste-pace-label" data-taste-pace>
              <p id="taste-pace-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Pace
              </p>
              {#if tasteSummary.paces.some((bucket) => bucket.count > 0)}
                <div class="space-y-1">
                  {#each tasteSummary.paces as bucket (bucket.key)}
                    {const active = $derived(readingHistoryPaceFilter === bucket.key)}
                    <button
                      type="button"
                      aria-pressed={active}
                      data-taste-pace-bucket={bucket.key}
                      class={`focus-ring flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors motion-reduce:transition-none ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                      onclick={() => togglePaceFilter(bucket.key)}
                    >
                      <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                        <span class="min-w-0 truncate">{bucket.label}</span>
                        <span class="shrink-0 text-surface-700-300">
                          {bucket.count === 0
                            ? "0"
                            : bucket.meanRating !== null
                              ? `${bucket.count} · ${bucket.meanRating.toFixed(1)}★`
                              : `${bucket.count} · Unrated`}
                        </span>
                      </span>
                      <span
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        aria-hidden="true"
                      >
                        <span
                          class={`block h-full rounded-full transition-[width] motion-reduce:transition-none ${active ? "bg-primary-500" : bucket.count === 0 ? "bg-surface-500/70" : "bg-primary-500/75"}`}
                          style={`width: ${bucket.percentage.toFixed(1)}%`}
                        ></span>
                      </span>
                    </button>
                  {/each}
                </div>
              {:else}
                <p data-taste-pace-empty class="text-xs text-surface-700-300">
                  No pace tags recorded yet.
                </p>
              {/if}
            </div>
            <div class="min-w-0" role="group" aria-labelledby="taste-top-authors-label">
              <p id="taste-top-authors-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Top authors
              </p>
              {#if tasteSummary.topAuthors.length > 0}
                <div class="space-y-1">
                  {#each tasteSummary.topAuthors as author (author.key)}
                    {const active = $derived(readingHistoryAuthorFilter === author.key)}
                    {const followed = $derived(isAuthorFollowed(author.name, followedAuthorKeySet))}
                    {const matchedFollowed = $derived(followedAuthors.find((entry) => entry.key === author.key) ?? followedAuthors.find((entry) => isAuthorFollowed(author.name, new Set([entry.key]))))}
                    {const followPendingKey = $derived(`${followed ? "unfollow" : "follow"}-history-author-${author.key}`)}
                    {const followPending = $derived(isPending?.(followPendingKey) ?? false)}
                    <div class="flex items-center gap-1.5">
                      <button
                        type="button"
                        aria-pressed={active}
                        data-taste-author={author.key}
                        class={`flex min-h-10 min-w-0 flex-1 flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                        onclick={() => toggleAuthorFilter(author.key)}
                      >
                        <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                          <span class="min-w-0 truncate">{author.name}</span>
                          <span class="shrink-0 text-surface-700-300">
                            {author.meanRating !== null ? `${author.bookCount} · ${author.meanRating.toFixed(1)}★` : `${author.bookCount} · Unrated`}
                          </span>
                        </span>
                        <span
                          class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                          aria-hidden="true"
                        >
                          <span
                            class={`block h-full rounded-full transition-[width] ${active ? "bg-primary-500" : "bg-primary-500/75"}`}
                            style={`width: ${author.percentage.toFixed(1)}%`}
                          ></span>
                        </span>
                      </button>
                      <form
                        method="POST"
                        action={followed ? "?/unfollowAuthor" : "?/followAuthor"}
                        class="shrink-0"
                        {@attach enhance(setPending
                          ? setPending(
                              followPendingKey,
                              followed
                                ? optimisticUnfollowAuthor?.(matchedFollowed?.key ?? author.key)
                                : optimisticFollowAuthor?.(author.name),
                            )
                          : noopSubmit)}
                      >
                        <ProfileField {profileId} view={activeView} />
                        {#if followed}
                          <input type="hidden" name="key" value={matchedFollowed?.key ?? author.key} />
                          <input type="hidden" name="name" value={matchedFollowed?.name ?? author.name} />
                        {:else}
                          <input type="hidden" name="author" value={author.name} />
                        {/if}
                        <button
                          type="submit"
                          data-taste-follow-author={author.key}
                          aria-pressed={followed}
                          aria-label={followed ? `Unfollow ${author.name}` : `Follow ${author.name}`}
                          aria-disabled={followPending || undefined}
                          aria-busy={followPending}
                          class={`btn btn-sm focus-ring min-h-10 px-2.5 text-xs ${followed ? "preset-tonal-primary" : "preset-tonal-surface"}`}
                        >
                          {#if followPending}
                            <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                          {:else if followed}
                            <UserCheck size={13} aria-hidden="true" />
                          {:else}
                            <UserPlus size={13} aria-hidden="true" />
                          {/if}
                          <span>{followed ? "Following" : "Follow"}</span>
                        </button>
                      </form>
                      {#if onOpenAuthorModal}
                        <button
                          type="button"
                          data-taste-author-hub={author.key}
                          aria-label={`View backlist for ${author.name}`}
                          title={`View all books by ${author.name}`}
                          class="btn btn-sm focus-ring min-h-10 shrink-0 px-2.5 text-xs preset-tonal-surface"
                          onclick={(event) =>
                            onOpenAuthorModal?.(
                              author.name,
                              event.currentTarget,
                              author.key,
                            )}
                        >
                          <BookOpen size={13} aria-hidden="true" />
                          <span>Backlist</span>
                        </button>
                      {/if}
                    </div>
                  {/each}
                </div>
              {:else}
                <p class="text-xs text-surface-700-300">No author data yet.</p>
              {/if}
            </div>
            <div class="min-w-0" role="group" aria-labelledby="taste-top-recommenders-label" data-taste-top-recommenders>
              <p id="taste-top-recommenders-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Top recommenders
              </p>
              {#if tasteSummary.topRecommenders.length > 0}
                <div class="space-y-1">
                  {#each tasteSummary.topRecommenders as recommender (recommender.key)}
                    {const active =
                      $derived(readingHistoryRecommendedByFilter.trim().toLowerCase() ===
                      recommender.key)}
                    <button
                      type="button"
                      aria-pressed={active}
                      data-taste-recommender={recommender.key}
                      class={`flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                      onclick={() => {
                        readingHistoryRecommendedByFilter = active
                          ? ""
                          : recommender.name;
                        immediate = false;
                      }}
                    >
                      <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                        <span class="min-w-0 truncate">{recommender.name}</span>
                        <span class="shrink-0 text-surface-700-300">
                          {recommender.meanRating !== null && recommender.hitRate !== null
                            ? `${recommender.bookCount} · ${recommender.meanRating.toFixed(1)}★ · ${Math.round(recommender.hitRate * 100)}% hits`
                            : `${recommender.bookCount} · Unrated`}
                        </span>
                      </span>
                      <span
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        aria-hidden="true"
                      >
                        <span
                          class={`block h-full rounded-full transition-[width] ${active ? "bg-primary-500" : "bg-primary-500/75"}`}
                          style={`width: ${recommender.percentage.toFixed(1)}%`}
                        ></span>
                      </span>
                    </button>
                  {/each}
                </div>
              {:else}
                <p class="text-xs text-surface-700-300">No recommenders recorded yet.</p>
              {/if}
            </div>
            <div class="min-w-0" role="group" aria-labelledby="taste-books-by-year-label">
              <p id="taste-books-by-year-label" class="mb-2 flex min-h-10 items-center text-sm font-semibold text-surface-950-50">
                Books by year
              </p>
              <div class="space-y-1">
                {#each allTimeTasteSummary.years as entry (entry.year)}
                  {const active = $derived(readingHistoryYearFilter === entry.year)}
                  <button
                    type="button"
                    aria-pressed={active}
                    data-taste-year={entry.year}
                    class={`flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                    onclick={() => toggleYearFilter(entry.year)}
                  >
                    <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                      <span class="min-w-0 truncate">{entry.year}</span>
                      <span class="shrink-0">{entry.count}</span>
                    </span>
                    <span
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <span
                        class={`block h-full rounded-full transition-[width] ${active ? "bg-primary-500" : "bg-surface-500/70"}`}
                        style={`width: ${entry.percentage.toFixed(1)}%`}
                      ></span>
                    </span>
                  </button>
                {/each}
                {#if allTimeTasteSummary.undatedCount > 0}
                  {const active = $derived(readingHistoryYearFilter === "undated")}
                  <button
                    type="button"
                    aria-pressed={active}
                    data-taste-year="undated"
                    class={`flex min-h-10 w-full flex-col justify-center gap-1 rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${active ? "preset-tonal-primary font-semibold" : "text-surface-800-200 hover:bg-surface-200-800/60"}`}
                    onclick={() => toggleYearFilter("undated")}
                  >
                    <span class="flex w-full items-center justify-between gap-2 tabular-nums">
                      <span class="min-w-0 truncate">Undated</span>
                      <span class="shrink-0">{allTimeTasteSummary.undatedCount}</span>
                    </span>
                    <span
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <span
                        class={`block h-full rounded-full transition-[width] ${active ? "bg-primary-500" : "bg-surface-500/70"}`}
                        style={`width: ${allTimeTasteSummary.undatedPercentage.toFixed(1)}%`}
                      ></span>
                    </span>
                  </button>
                {/if}
              </div>
            </div>
          </div>
          <div
            class="mt-5 border-t border-surface-300-700/40 pt-4"
            role="group"
            aria-labelledby="taste-world-coverage-label"
            data-taste-world-coverage
          >
            <div class="mb-3 flex flex-wrap items-baseline justify-between gap-2">
              <p
                id="taste-world-coverage-label"
                class="text-sm font-semibold text-surface-950-50"
              >
                World &amp; translation coverage
              </p>
              <p class="text-xs text-surface-700-300 tabular-nums" data-taste-world-coverage-stats>
                {#if tasteSummary.worldCoverage.hasAnyCoverage}
                  {tasteSummary.worldCoverage.translatedCount} translated ({Math.round(tasteSummary.worldCoverage.translatedPercentage)}%) · {tasteSummary.worldCoverage.distinctLanguageCount} {tasteSummary.worldCoverage.distinctLanguageCount === 1 ? "language" : "languages"} · {tasteSummary.worldCoverage.distinctCountryCount} {tasteSummary.worldCoverage.distinctCountryCount === 1 ? "country" : "countries"} · {tasteSummary.worldCoverage.coveredRegionCount}/6 regions
                {:else}
                  Tag original language, translator, or country on reads to track coverage.
                {/if}
              </p>
            </div>
            {#if tasteSummary.totalBooks > 0 && (worldCoverageMissingCountryCount > 0 || worldCoverageMissingLanguageCount > 0)}
              <div
                data-world-coverage-gaps
                class="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-surface-700-300"
              >
                <span>Metadata gaps:</span>
                {#if worldCoverageMissingCountryCount > 0}
                  <button
                    type="button"
                    data-world-coverage-missing-country-btn
                    class="focus-ring inline-flex min-h-8 items-center rounded-md font-medium text-primary-700-300 underline-offset-2 hover:underline tabular-nums"
                    onclick={() => void jumpToMissingMetadataFilter("country")}
                  >
                    {worldCoverageMissingCountryCount} {worldCoverageMissingCountryCount === 1 ? "read" : "reads"} missing country
                  </button>
                {/if}
                {#if worldCoverageMissingLanguageCount > 0}
                  <button
                    type="button"
                    data-world-coverage-missing-language-btn
                    class="focus-ring inline-flex min-h-8 items-center rounded-md font-medium text-primary-700-300 underline-offset-2 hover:underline tabular-nums"
                    onclick={() =>
                      void jumpToMissingMetadataFilter("original_language")}
                  >
                    {worldCoverageMissingLanguageCount} {worldCoverageMissingLanguageCount === 1 ? "read" : "reads"} missing language
                  </button>
                {/if}
              </div>
            {/if}
            {#if tasteSummary.worldCoverage.hasAnyCoverage}
              <div class="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div class="space-y-3">
                  <div>
                    <p class="mb-1.5 text-xs font-medium text-surface-700-300">Top languages</p>
                    {#if tasteSummary.worldCoverage.topLanguages.length > 0}
                      <div class="flex flex-wrap gap-1.5" data-taste-top-languages>
                        {#each tasteSummary.worldCoverage.topLanguages as lang (lang.name)}
                          <span class="badge badge-sm preset-tonal-surface tabular-nums">
                            {lang.name} · {lang.count}
                          </span>
                        {/each}
                      </div>
                    {:else}
                      <p class="text-xs text-surface-700-300">No original languages tagged yet.</p>
                    {/if}
                  </div>
                  <div>
                    <p class="mb-1.5 text-xs font-medium text-surface-700-300">Top countries</p>
                    {#if tasteSummary.worldCoverage.topCountries.length > 0}
                      <div class="flex flex-wrap gap-1.5" data-taste-top-countries>
                        {#each tasteSummary.worldCoverage.topCountries as entry (entry.name)}
                          <span class="badge badge-sm preset-tonal-surface tabular-nums">
                            {entry.name} · {entry.count}
                          </span>
                        {/each}
                      </div>
                    {:else}
                      <p class="text-xs text-surface-700-300">No countries tagged yet.</p>
                    {/if}
                  </div>
                </div>
                <div class="space-y-2" data-taste-world-regions>
                  <p class="text-xs font-medium text-surface-700-300">Regions covered</p>
                  {#each tasteSummary.worldCoverage.regions as region (region.region)}
                    <div class="space-y-1" data-taste-region={region.region}>
                      <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                        <span class="text-surface-800-200">{region.region}</span>
                        <span class="text-surface-700-300">
                          {region.count} {region.count === 1 ? "book" : "books"}{#if region.distinctCountries > 0}{" · "}{region.distinctCountries} {region.distinctCountries === 1 ? "country" : "countries"}{/if}
                        </span>
                      </div>
                      <div
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        aria-hidden="true"
                      >
                        <div
                          class={`h-full rounded-full transition-[width] motion-reduce:transition-none ${region.count > 0 ? "bg-primary-500/80" : "bg-surface-500/40"}`}
                          style={`width: ${region.percentage.toFixed(1)}%`}
                        ></div>
                      </div>
                    </div>
                  {/each}
                </div>
              </div>
            {/if}
            {#if onDiscoverUnreadCountries}
              <div class="mt-3 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-discover-unread-countries-btn
                  class="btn btn-sm btn-reflow min-h-10 gap-1.5 preset-tonal-primary"
                  onclick={() => onDiscoverUnreadCountries()}
                >
                  Discover unread countries <ArrowRight size={14} aria-hidden="true" />
                </button>
              </div>
            {/if}
          </div>
      </section>
      {#if visibleStartedSeries.length > 0 || startedSeriesState === "error"}
        <section
          aria-labelledby="reading-history-started-series-heading"
          class="card mb-5 min-w-0 bg-surface-50-950/60 p-4 sm:p-5"
          data-started-series-section
        >
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
              <p
                id="reading-history-started-series-heading"
                class="text-base font-semibold text-surface-950-50"
              >
                Started series
              </p>
              {#if visibleStartedSeries.length > 0}
                <p
                  class="text-reflow text-xs text-surface-700-300 tabular-nums"
                  data-started-series-count
                >
                  {visibleStartedSeries.length} series in progress
                </p>
              {/if}
            </div>
            {#if visibleStartedSeries.length > 0}
              <div class="flex flex-wrap items-center gap-2">
                {#if !startedSeriesOpen && readingHistorySeriesFilter !== null}
                  <button
                    type="button"
                    data-clear-started-series-filter
                    class="btn btn-xs btn-reflow min-h-10 text-primary-700-300 underline-offset-2 hover:underline"
                    onclick={clearSeriesFilter}
                  >
                    Clear series filter
                  </button>
                {/if}
                <button
                  type="button"
                  id="reading-history-started-series-toggle"
                  class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                  aria-expanded={startedSeriesOpen}
                  aria-controls="reading-history-started-series-body"
                  onclick={() => (startedSeriesOpen = !startedSeriesOpen)}
                >
                  <span>{startedSeriesOpen ? "Hide series" : "Show series"}</span>
                  <ChevronDown
                    size={15}
                    aria-hidden="true"
                    class={startedSeriesOpen
                      ? "rotate-180 transition-transform"
                      : "transition-transform"}
                  />
                </button>
              </div>
            {/if}
          </div>
          {#if startedSeriesState === "error"}
            <InlineAlert tone="error" size="sm" class="mt-4">
              <div class="flex flex-wrap items-center justify-between gap-3">
                <p class="text-reflow">
                  {startedSeriesError || "Started series could not be loaded."}
                </p>
                <button
                  type="button"
                  data-started-series-retry
                  class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                  onclick={() => void loadStartedSeries()}
                >
                  <RefreshCw size={14} aria-hidden="true" />
                  <span>Try again</span>
                </button>
              </div>
            </InlineAlert>
          {:else if startedSeriesOpen}
            <div
              id="reading-history-started-series-body"
              class="mt-4 divide-y divide-surface-300-700/40 border-t border-surface-300-700/40"
            >
              {#each visibleStartedSeries as series (series.series_key)}
                {const active = $derived(readingHistorySeriesFilter === series.series_key)}
                {const mutePendingKey = $derived(`mute-series-${series.series_key}`)}
                {const mutePending = $derived(isPending ? isPending(mutePendingKey) : false)}
                {const holdPendingKey = $derived(`hold-series-${series.series_key}`)}
                {const holdPending = $derived(isPending ? isPending(holdPendingKey) : false)}
                {const isEditingSeriesNote = $derived(editingSeriesNoteKey === series.series_key)}
                {const isSavingSeriesNote = $derived(seriesNoteSavingKey === series.series_key)}
                {const missingVolumes = $derived(series.missing_volumes ?? [])}
                {const rawEntries = $derived(series.entries ?? [])}
                {const seriesSortMode = $derived(startedSeriesSortByKey[series.series_key] ?? "volume")}
                {const orderedEntries = $derived(sortStartedSeriesEntries(rawEntries, seriesSortMode))}
                <div
                  data-started-series-row={series.series_key}
                  class={`flex flex-col gap-2.5 py-3 ${active ? "-mx-2 rounded-lg bg-primary-500/10 px-2" : ""}`}
                >
                  <div class="flex flex-col gap-2.5 md:flex-row md:items-center md:justify-between">
                  <button
                    type="button"
                    data-started-series-select={series.series_key}
                    aria-pressed={active}
                    class="focus-ring flex min-h-10 min-w-0 flex-1 flex-col items-start gap-1.5 rounded-lg text-left sm:flex-row sm:flex-wrap sm:items-center sm:gap-x-3 sm:gap-y-1"
                    onclick={() => toggleSeriesFilter(series.series_key)}
                  >
                    <span class="flex min-w-0 flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
                      <span class="text-reflow text-sm font-semibold text-surface-950-50">{series.display_name}</span>
                      {#if series.author}
                        <span aria-hidden="true" class="text-surface-500">·</span>
                        <span class="text-reflow text-xs text-surface-700-300">{series.author}</span>
                      {/if}
                    </span>
                    <span class="shrink-0 text-xs text-surface-700-300 tabular-nums">
                      {series.read_count} read{#if series.latest_volume} · Latest #{series.latest_volume}{/if}
                    </span>
                    <span class="flex flex-wrap items-center gap-1.5">
                      {#if series.shortlist_count > 0}
                        <span class="badge badge-sm preset-tonal-secondary tabular-nums">{series.shortlist_count} Shortlisted</span>
                      {/if}
                      {#if series.discover_count > 0}
                        <span class="badge badge-sm preset-tonal-primary tabular-nums">{series.discover_count} in Discover</span>
                      {/if}
                      {#if series.upcoming_count > 0}
                        <span class="badge badge-sm preset-tonal-tertiary tabular-nums">{series.upcoming_count} Upcoming</span>
                      {/if}
                      {#if missingVolumes.length > 0}
                        <span
                          data-started-series-gap-badge={series.series_key}
                          class="badge badge-sm preset-tonal-warning tabular-nums"
                        >
                          {formatMissingVolumesLabel(missingVolumes)}
                        </span>
                      {/if}
                      {#if series.is_held}
                        <span
                          data-started-series-held-badge={series.series_key}
                          class="badge badge-sm preset-tonal-warning"
                        >
                          Waiting until complete
                        </span>
                      {/if}
                    </span>
                    {#if series.next_candidate_title}
                      <span class="w-full text-xs text-surface-700-300">
                        Next: {series.next_candidate_title}
                      </span>
                    {/if}
                    {#if series.note?.trim()}
                      <span
                        data-started-series-note-preview={series.series_key}
                        class="text-reflow w-full text-xs text-surface-700-300"
                      >
                        Note: {series.note}
                      </span>
                    {/if}
                  </button>
                  <div class="flex shrink-0 flex-wrap items-center gap-2">
                    <button
                      type="button"
                      data-started-series-lookup={series.series_key}
                      aria-label={`Look up series ${series.display_name}`}
                      class="btn btn-xs btn-reflow min-h-10 preset-tonal-primary"
                      onclick={(event) => openSeriesBacklistModal(series, event.currentTarget)}
                    >
                      <Library size={13} aria-hidden="true" />
                      <span>Look up series</span>
                    </button>
                    <button
                      type="button"
                      data-started-series-filter={series.series_key}
                      aria-pressed={active}
                      class={`btn btn-xs btn-reflow min-h-10 ${active ? "preset-tonal-primary font-semibold" : "preset-tonal-surface"}`}
                      onclick={() => toggleSeriesFilter(series.series_key)}
                    >
                      {active ? "Filtering reads" : "Filter reads"}
                    </button>
                    {#if active}
                      <button
                        type="button"
                        data-show-series-books={series.series_key}
                        class="btn btn-xs btn-reflow min-h-10 preset-filled-primary-500"
                        onclick={() => void showFilteredBooks()}
                      >
                        Show {filteredReadingHistory.length} {filteredReadingHistory.length === 1 ? "book" : "books"}
                      </button>
                    {/if}
                    <button
                      type="button"
                      data-started-series-note-toggle={series.series_key}
                      aria-expanded={isEditingSeriesNote}
                      aria-label={series.note?.trim() ? `Edit series note for ${series.display_name}` : `Add series note for ${series.display_name}`}
                      class={`btn btn-xs btn-reflow min-h-10 ${series.note?.trim() ? "preset-tonal-secondary" : "preset-tonal-surface"}`}
                      onclick={() => void openSeriesNoteEditor(series)}
                    >
                      <Pencil size={12} aria-hidden="true" />
                      <span>{series.note?.trim() ? "Edit note" : "Add note"}</span>
                    </button>
                    {#if onOpenSeriesInView}
                      {#if series.shortlist_count > 0}
                        <button
                          type="button"
                          data-started-series-shortlist={series.series_key}
                          class="btn btn-xs btn-reflow min-h-10 preset-tonal-surface"
                          onclick={() => onOpenSeriesInView("saved", series.display_name)}
                        >
                          View in Shortlist
                        </button>
                      {/if}
                      {#if series.discover_count > 0 || series.shortlist_count === 0}
                        <button
                          type="button"
                          data-started-series-discover={series.series_key}
                          class="btn btn-xs btn-reflow min-h-10 preset-tonal-surface"
                          onclick={() => onOpenSeriesInView("discover", series.display_name)}
                        >
                          View in Discover
                        </button>
                      {/if}
                    {/if}
                    {#if setPending}
                      {#if series.is_held}
                        <form
                          method="POST"
                          action="?/releaseSeriesHold"
                          class="inline-flex"
                          {@attach enhance(setPending(holdPendingKey))}
                        >
                          <ProfileField profileId={profileId ?? undefined} view={activeView} />
                          <input type="hidden" name="key" value={series.series_key} />
                          <input type="hidden" name="name" value={series.display_name} />
                          <button
                            type="submit"
                            data-started-series-release-hold={series.series_key}
                            class="btn btn-xs btn-reflow min-h-10 preset-tonal-warning"
                            aria-label={`Release wait-until-complete hold on ${series.display_name}`}
                            aria-disabled={holdPending}
                            aria-busy={holdPending}
                          >
                            {holdPending ? "Releasing…" : "Release hold"}
                          </button>
                        </form>
                      {:else}
                        <form
                          method="POST"
                          action="?/holdSeries"
                          class="inline-flex"
                          {@attach enhance(setPending(holdPendingKey))}
                        >
                          <ProfileField profileId={profileId ?? undefined} view={activeView} />
                          <input type="hidden" name="series" value={series.display_name} />
                          {#if series.author}
                            <input type="hidden" name="author" value={series.author} />
                          {/if}
                          <button
                            type="submit"
                            data-started-series-hold={series.series_key}
                            class="btn btn-xs btn-reflow min-h-10 preset-tonal-surface"
                            aria-label={`Wait until ${series.display_name} is complete`}
                            title="Move shortlisted books in this series to Waiting until you release the hold"
                            aria-disabled={holdPending}
                            aria-busy={holdPending}
                          >
                            {holdPending ? "Holding…" : "Wait until complete"}
                          </button>
                        </form>
                      {/if}
                      <form
                        method="POST"
                        action="?/muteSeries"
                        class="inline-flex"
                        {@attach enhance(setPending(
                          mutePendingKey,
                          onOptimisticMuteSeries?.(series.display_name, series.author),
                        ))}
                      >
                        <ProfileField profileId={profileId ?? undefined} view={activeView} />
                        <input type="hidden" name="series" value={series.display_name} />
                        {#if series.author}
                          <input type="hidden" name="author" value={series.author} />
                        {/if}
                        <button
                          type="submit"
                          data-started-series-mute={series.series_key}
                          class="btn btn-xs btn-reflow min-h-10 preset-tonal-error"
                          aria-label={`Mute series ${series.display_name}`}
                          aria-busy={mutePending}
                          disabled={mutePending}
                        >
                          {#if mutePending}
                            <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                          {:else}
                            <VolumeX size={14} aria-hidden="true" />
                          {/if}
                          <span>Mute series</span>
                        </button>
                      </form>
                    {/if}
                  </div>
                  </div>
                  {#if orderedEntries.length > 0}
                    <div
                      data-started-series-checklist={series.series_key}
                      class="rounded-container border border-surface-300-700/40 bg-surface-100-900/40 p-2.5"
                    >
                      <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
                        <span class="text-xs font-medium text-surface-700-300 tabular-nums">
                          Series entries ({orderedEntries.length})
                        </span>
                        <div
                          role="group"
                          aria-label={`Order ${series.display_name} entries`}
                          class="inline-flex flex-wrap items-center gap-1"
                        >
                          <button
                            type="button"
                            data-started-series-sort-volume={series.series_key}
                            aria-pressed={seriesSortMode === "volume"}
                            aria-label={`Volume order for ${series.display_name}`}
                            class={`btn btn-xs btn-reflow min-h-10 ${seriesSortMode === "volume" ? "preset-tonal-primary font-semibold" : "preset-tonal-surface"}`}
                            onclick={() => setStartedSeriesSortMode(series.series_key, "volume")}
                          >
                            Volume order
                          </button>
                          <button
                            type="button"
                            data-started-series-sort-publication={series.series_key}
                            aria-pressed={seriesSortMode === "publication"}
                            aria-label={`Publication year for ${series.display_name}`}
                            class={`btn btn-xs btn-reflow min-h-10 ${seriesSortMode === "publication" ? "preset-tonal-primary font-semibold" : "preset-tonal-surface"}`}
                            onclick={() => setStartedSeriesSortMode(series.series_key, "publication")}
                          >
                            Publication year
                          </button>
                        </div>
                      </div>
                      <ol
                        data-started-series-entry-list={series.series_key}
                        class="space-y-1.5"
                      >
                        {#each orderedEntries as entry, entryIndex (`${series.series_key}-${entry.status}-${entry.volume ?? "unnumbered"}-${entry.title}-${entryIndex}`)}
                          {const roleText = $derived(seriesRoleLabel(entry.role))}
                          <li
                            data-started-series-entry={series.series_key}
                            data-entry-role={entry.role ?? ""}
                            data-entry-status={entry.status}
                            class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded px-2 py-1 text-xs odd:bg-surface-500/5"
                          >
                            <span class="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-0.5">
                              {#if entry.volume}
                                <span
                                  data-started-series-entry-volume
                                  class="shrink-0 font-semibold text-surface-800-200 tabular-nums"
                                >
                                  #{entry.volume}
                                </span>
                              {/if}
                              <span
                                data-started-series-entry-title
                                class="text-reflow font-medium text-surface-950-50"
                              >
                                {entry.title}
                              </span>
                            </span>
                            <span class="flex shrink-0 flex-wrap items-center gap-1.5">
                              {#if roleText}
                                <span
                                  data-started-series-entry-role={entry.role ?? ""}
                                  class={`badge badge-sm ${seriesRoleBadgeClass(entry.role)}`}
                                >
                                  {roleText}
                                </span>
                              {/if}
                              <span
                                data-started-series-entry-status={entry.status}
                                class={`badge badge-sm ${entry.status === "read" ? "preset-tonal-success" : "preset-tonal-surface"}`}
                              >
                                {entry.status === "read" ? "Read" : "Unread"}
                              </span>
                              {#if entry.first_publication_year !== null}
                                <span
                                  data-started-series-entry-year
                                  class="text-xs text-surface-700-300 tabular-nums"
                                >
                                  {entry.first_publication_year}
                                </span>
                              {/if}
                            </span>
                          </li>
                        {/each}
                      </ol>
                    </div>
                  {/if}
                  {#if isEditingSeriesNote}
                    <form
                      novalidate
                      data-started-series-note-form={series.series_key}
                      aria-label={`Personal note for series ${series.display_name}`}
                      class="space-y-2 rounded-container bg-surface-500/10 p-3"
                      onsubmit={(event) => {
                        event.preventDefault();
                        void saveSeriesNote(series);
                      }}
                    >
                      <label
                        for={`started-series-note-input-${series.series_key}`}
                        class="block text-xs font-medium text-surface-800-200"
                      >
                        Series note for {series.display_name}
                      </label>
                      <textarea
                        id={`started-series-note-input-${series.series_key}`}
                        data-started-series-note-input={series.series_key}
                        rows="3"
                        maxlength={MAX_ENTITY_NOTE_LENGTH}
                        placeholder="Reading order, character reminders, or where you left off…"
                        value={seriesNoteDraft}
                        readonly={isSavingSeriesNote}
                        aria-busy={isSavingSeriesNote}
                        oninput={(event) => {
                          if (isSavingSeriesNote) return;
                          seriesNoteDraft = (event.currentTarget as HTMLTextAreaElement).value;
                          seriesNoteError = "";
                        }}
                        onkeydown={(event) => {
                          if (event.key === "Escape" && !isSavingSeriesNote) {
                            event.preventDefault();
                            void closeSeriesNoteEditor(series.series_key);
                          }
                        }}
                        class="textarea w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
                      ></textarea>
                      {#if seriesNoteError}
                        <InlineAlert message={seriesNoteError} size="sm" />
                      {/if}
                      <div class="flex flex-wrap items-center gap-2">
                        <button
                          type="submit"
                          data-started-series-note-save={series.series_key}
                          aria-disabled={isSavingSeriesNote || undefined}
                          aria-busy={isSavingSeriesNote}
                          class="btn btn-xs btn-reflow min-h-8 preset-filled-primary-500"
                        >
                          {#if isSavingSeriesNote}
                            <RefreshCw size={12} class="animate-spin" aria-hidden="true" />
                          {/if}
                          <span>Save note</span>
                        </button>
                        {#if series.note?.trim()}
                          <button
                            type="button"
                            data-started-series-note-clear={series.series_key}
                            aria-disabled={isSavingSeriesNote || undefined}
                            aria-busy={isSavingSeriesNote}
                            class="btn btn-xs btn-reflow min-h-8 preset-tonal-error"
                            onclick={() => void saveSeriesNote(series, "")}
                          >
                            Clear note
                          </button>
                        {/if}
                        <button
                          type="button"
                          data-started-series-note-cancel={series.series_key}
                          aria-disabled={isSavingSeriesNote || undefined}
                          class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                          onclick={() => void closeSeriesNoteEditor(series.series_key)}
                        >
                          Cancel
                        </button>
                      </div>
                    </form>
                  {/if}
                </div>
              {/each}
            </div>
          {/if}
        </section>
      {/if}
    </div>
  {/if}
  <div
    id="reading-history-panel-books"
    role={readingHistoryState === "ready" && synchronizedReadingHistory.length > 0 ? "tabpanel" : undefined}
    aria-labelledby={readingHistoryState === "ready" && synchronizedReadingHistory.length > 0 ? "reading-history-tab-books" : undefined}
    hidden={historyTab === "stats" && synchronizedReadingHistory.length > 0}
    data-history-books
  >
  {#if readingHistoryState === "ready"}
    {#if anniversariesHasWeekMatches || anniversariesItems.length > 0 || anniversariesState === "error"}
      <section
        id="reading-history-anniversaries-card"
        data-reading-anniversaries-card
        aria-labelledby="reading-history-anniversaries-heading"
        aria-busy={anniversariesState === "loading"}
        class="card mb-4 min-w-0 bg-surface-50-950/60 p-4"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex min-w-0 flex-wrap items-center gap-2">
            <RotateCcwClock size={16} aria-hidden="true" class="shrink-0 text-primary-600-400" />
            <h3
              id="reading-history-anniversaries-heading"
              class="text-sm font-semibold text-surface-950-50"
            >
              On this day in your reading history
            </h3>
            {#if anniversariesState !== "error"}
              <span
                data-reading-anniversaries-count
                class="badge badge-sm rounded-full preset-tonal-primary tabular-nums"
              >
                {anniversariesItems.length}
              </span>
            {/if}
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <div
              role="group"
              aria-label="Reading anniversaries time window"
              class="inline-flex items-center gap-1"
            >
              <button
                type="button"
                data-anniversaries-window="day"
                aria-pressed={anniversariesWindow === "day"}
                class={`btn btn-xs btn-reflow min-h-8 rounded-full px-2.5 text-xs ${anniversariesWindow === "day" ? "preset-filled-primary-500 font-semibold" : "preset-tonal-surface"}`}
                onclick={() => {
                  if (anniversariesWindow !== "day" || anniversariesState === "error") {
                    void loadReadingAnniversaries("day");
                  }
                }}
              >
                Today
              </button>
              <button
                type="button"
                data-anniversaries-window="week"
                aria-pressed={anniversariesWindow === "week"}
                class={`btn btn-xs btn-reflow min-h-8 rounded-full px-2.5 text-xs ${anniversariesWindow === "week" ? "preset-filled-primary-500 font-semibold" : "preset-tonal-surface"}`}
                onclick={() => {
                  if (anniversariesWindow !== "week" || anniversariesState === "error") {
                    void loadReadingAnniversaries("week");
                  }
                }}
              >
                This week
              </button>
            </div>
            <button
              type="button"
              data-reading-anniversaries-toggle
              aria-expanded={anniversariesExpanded}
              aria-controls="reading-history-anniversaries-list"
              class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
              onclick={() => (anniversariesExpanded = !anniversariesExpanded)}
            >
              {anniversariesExpanded ? "Hide" : "Show"}
              <ChevronDown
                size={14}
                aria-hidden="true"
                class={`transition-transform motion-reduce:transition-none ${anniversariesExpanded ? "rotate-180" : ""}`}
              />
            </button>
          </div>
        </div>
        {#if anniversariesExpanded}
          <div id="reading-history-anniversaries-list" class="mt-3">
            {#if anniversariesItems.length > 0}
              <ul class="space-y-2.5">
                {#each anniversariesItems as anniversary (`${anniversary.read_id}-${anniversary.completion_id}-${anniversary.read_at}`)}
                  <li
                    data-reading-anniversary-item={anniversary.read_id}
                    class="rounded-container border border-surface-300-700/50 bg-surface-100-900/50 p-3"
                  >
                    <div class="flex flex-wrap items-start justify-between gap-2">
                      <div class="min-w-0 flex-1">
                        <p class="text-sm font-semibold text-surface-950-50 break-words">
                          {anniversary.title}
                        </p>
                        {#if anniversary.author}
                          <p class="text-xs text-surface-700-300 break-words">
                            {anniversary.author}
                          </p>
                        {/if}
                        <p class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-surface-700-300 tabular-nums">
                          <span class="badge badge-sm rounded-full preset-tonal-secondary">
                            {anniversary.years_ago} {anniversary.years_ago === 1 ? "year" : "years"} ago
                          </span>
                          <span>Finished {formatHistoryDate(anniversary.read_at)}</span>
                          {#if anniversary.rating !== null}
                            <span class="inline-flex items-center gap-0.5 font-medium text-surface-900-100">
                              <Star size={12} aria-hidden="true" class="fill-current text-warning-500" />
                              {anniversary.rating}/5
                            </span>
                          {/if}
                        </p>
                      </div>
                      <button
                        type="button"
                        data-reading-anniversary-open={anniversary.read_id}
                        aria-label={`Open ${anniversary.title} in reading history`}
                        class="btn btn-xs btn-reflow min-h-8 shrink-0 preset-tonal-surface"
                        onclick={() => void jumpToAnniversaryBook(anniversary.read_id)}
                      >
                        Open book
                      </button>
                    </div>
                    {#if anniversary.review_excerpt}
                      <p class="mt-2 border-l-2 border-primary-500/50 pl-2.5 text-xs leading-5 text-surface-800-200 break-words">
                        “{anniversary.review_excerpt}”
                      </p>
                    {/if}
                  </li>
                {/each}
              </ul>
            {:else if anniversariesState === "error"}
              <InlineAlert tone="error" size="sm">
                <div
                  data-reading-anniversaries-error
                  class="flex flex-wrap items-center justify-between gap-3"
                >
                  <p class="min-w-0 flex-1 text-reflow">
                    {anniversariesError ||
                      "Could not load reading anniversaries. Please try again."}
                  </p>
                  <button
                    type="button"
                    data-reading-anniversaries-retry
                    class="btn btn-xs btn-reflow min-h-8 shrink-0 gap-1.5 rounded-full preset-tonal-surface"
                    onclick={() =>
                      void loadReadingAnniversaries(anniversariesWindow, {
                        fromRetry: true,
                      })}
                  >
                    <RefreshCw size={14} aria-hidden="true" />
                    <span>Retry</span>
                  </button>
                </div>
              </InlineAlert>
            {:else if anniversariesState !== "loading"}
              <p class="text-xs text-surface-700-300">
                No books finished on this exact date in earlier years. Switch to <button
                  type="button"
                  class="underline hover:text-surface-950-50"
                  onclick={() => void loadReadingAnniversaries("week")}
                >This week</button> to see nearby anniversaries.
              </p>
            {/if}
          </div>
        {/if}
      </section>
    {/if}
    <div class="mb-3 grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] items-end gap-3 sm:flex sm:flex-wrap" role="group" aria-label="Filter and sort read books">
      <LabeledSelect
        id="reading-history-rating-filter"
        class="block min-w-0 text-xs font-medium text-surface-800-200 sm:w-44"
        selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
        label="Rating"
        srLabel="for read books"
        bind:value={readingHistoryRatingFilter}
        onchange={() => (immediate = false)}
      >
        <option value="all">Any rating</option>
        <option value="rated">Rated</option>
        {#each STAR_BAND_DEFINITIONS as band (band.key)}
          <option value={band.key}>{band.label}</option>
        {/each}
      </LabeledSelect>
      <button
        type="button"
        data-reading-history-favorites-only
        aria-pressed={readingHistoryFavoritesOnly}
        class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${
          readingHistoryFavoritesOnly
            ? "preset-filled-primary-500"
            : "preset-tonal-surface"
        }`}
        onclick={() => {
          readingHistoryFavoritesOnly = !readingHistoryFavoritesOnly;
          immediate = false;
        }}
      >
        <Heart
          size={14}
          class={readingHistoryFavoritesOnly ? "fill-current" : ""}
          aria-hidden="true"
        />
        <span>Favorites</span>
        {#if favoriteReadCount > 0}
          <span class="tabular-nums">({favoriteReadCount})</span>
        {/if}
      </button>
      {#if onFindSimilarFavorites}
        <button
          type="button"
          data-reading-history-similar-favorites-btn
          class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-tonal-primary"
          disabled={favoriteReadCount === 0}
          title={favoriteReadCount === 0
            ? "Mark at least one read book as a favorite to find similar books"
            : `Find books similar to your ${favoriteReadCount} favorite ${favoriteReadCount === 1 ? "read" : "reads"}`}
          onclick={() => onFindSimilarFavorites?.()}
        >
          <Sparkles size={14} aria-hidden="true" />
          <span>Similar to favorites</span>
        </button>
      {/if}
      <LabeledSelect
        id="reading-history-format-filter"
        class="block min-w-0 text-xs font-medium text-surface-800-200 sm:w-44"
        selectClass={`select mt-1 min-h-11 w-full ${readingHistoryFormatFilter ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
        label="Format"
        srLabel="for read books"
        bind:value={readingHistoryFormatFilter}
        onchange={() => (immediate = false)}
      >
        <option value="">Any format</option>
        {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
          <option value={opt.value}>{opt.label}</option>
        {/each}
      </LabeledSelect>
      <LabeledSelect
        class="block min-w-0 text-xs font-medium text-surface-800-200 sm:w-44"
        selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
        label="Sort by"
        srLabel="for read books"
        bind:value={readingHistorySort}
      >
        <option value="recent">Most recently read</option>
        <option value="oldest">Oldest read</option>
        <option value="score_high">Highest Bookward score</option>
        <option value="score_low">Lowest Bookward score</option>
        <option value="rating_high">Highest rating</option>
        <option value="rating_low">Lowest rating</option>
        <option value="title">Title A–Z</option>
        <option value="author">Author A–Z</option>
        <option value="ddc">Dewey (DDC)</option>
        <option value="lcc">Library of Congress (LCC)</option>
        <option value="call_number">Call number</option>
      </LabeledSelect>
      <label class="block min-w-0 text-xs font-medium text-surface-800-200 sm:w-40">
        <span>Publisher</span>
        <input
          type="search"
          data-reading-history-publisher-filter
          list="reading-history-publishers"
          aria-label="Filter read books by publisher"
          placeholder="All publishers"
          maxlength={MAX_PUBLISHER_LENGTH}
          bind:value={readingHistoryPublisherFilter}
          oninput={() => (immediate = false)}
          class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
            readingHistoryPublisherFilter.trim()
              ? "ring-1 ring-primary-500/60 preset-tonal-primary"
              : "preset-tonal-surface"
          }`}
        />
      </label>
      <label class="block min-w-0 text-xs font-medium text-surface-800-200 sm:w-40">
        <span>Imprint</span>
        <input
          type="search"
          data-reading-history-imprint-filter
          list="reading-history-imprints"
          aria-label="Filter read books by imprint"
          placeholder="All imprints"
          maxlength={MAX_IMPRINT_LENGTH}
          bind:value={readingHistoryImprintFilter}
          oninput={() => (immediate = false)}
          class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
            readingHistoryImprintFilter.trim()
              ? "ring-1 ring-primary-500/60 preset-tonal-primary"
              : "preset-tonal-surface"
          }`}
        />
      </label>
      {#if readingHistoryPublisherFilter.trim() || readingHistoryImprintFilter.trim()}
        <button
          type="button"
          data-clear-reading-history-publisher-imprint
          class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-tonal-surface"
          onclick={() => {
            readingHistoryPublisherFilter = "";
            readingHistoryImprintFilter = "";
            immediate = false;
          }}
        >
          <X size={14} aria-hidden="true" /> Clear filter
        </button>
      {/if}
      <button
        type="button"
        data-reading-history-more-filters
        aria-expanded={moreFiltersOpen}
        aria-controls="reading-history-more-filters"
        class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${moreFiltersOpen ? "preset-tonal-primary" : "preset-tonal-surface"}`}
        onclick={() => (moreFiltersOpen = !moreFiltersOpen)}
      >
        <SlidersHorizontal size={15} aria-hidden="true" /> {moreFiltersCount > 0 ? `More filters (${moreFiltersCount})` : "More filters"}
        <ChevronDown
          size={15}
          aria-hidden="true"
          class={`transition-transform motion-reduce:transition-none ${moreFiltersOpen ? "rotate-180" : ""}`}
        />
      </button>
      <div class="col-span-full flex flex-wrap items-center gap-2 sm:ml-auto">
        <button
          type="button"
          data-reading-history-lists-toggle
          aria-pressed={historyListsPanelOpen}
          class={`btn btn-sm btn-reflow min-h-11 ${
            historyListsPanelOpen
              ? "preset-tonal-primary"
              : "preset-tonal-surface"
          }`}
          onclick={() => {
            historyListsPanelOpen = !historyListsPanelOpen;
            if (historyListsPanelOpen) {
              void refreshHistoryCustomLists();
            }
          }}
        >
          <ListOrdered size={15} aria-hidden="true" />
          {effectiveCustomLists.length > 0
            ? `Lists (${effectiveCustomLists.length})`
            : "Lists"}
        </button>
        <button
          type="button"
          data-reading-history-saved-views-toggle
          aria-expanded={savedViewsOpen}
          aria-controls="reading-history-saved-views"
          class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${savedViewsOpen ? "preset-tonal-primary" : "preset-tonal-surface"}`}
          onclick={() => (savedViewsOpen = !savedViewsOpen)}
        >
          <Bookmark size={15} aria-hidden="true" /> Saved views
          <ChevronDown
            size={15}
            aria-hidden="true"
            class={`transition-transform motion-reduce:transition-none ${savedViewsOpen ? "rotate-180" : ""}`}
          />
        </button>
        <button
          type="button"
          data-reading-history-tools-toggle
          aria-expanded={toolsOpen}
          aria-controls="reading-history-tools"
          class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${toolsOpen ? "preset-tonal-primary" : "preset-tonal-surface"}`}
          onclick={() => (toolsOpen = !toolsOpen)}
        >
          <Wrench size={15} aria-hidden="true" /> Tools
          <ChevronDown
            size={15}
            aria-hidden="true"
            class={`transition-transform motion-reduce:transition-none ${toolsOpen ? "rotate-180" : ""}`}
          />
        </button>
      </div>
    </div>
      <datalist id="reading-history-shelf-locations">
        {#each readingHistoryShelfLocations as location (location)}
          <option value={location}></option>
        {/each}
      </datalist>
      <datalist id="reading-history-acquisition-sources">
        {#each readingHistoryAcquisitionSources as source (source)}
          <option value={source}></option>
        {/each}
      </datalist>
      <datalist id="reading-history-recommenders">
        {#each readingHistoryRecommenders as recommender (recommender)}
          <option value={recommender}></option>
        {/each}
      </datalist>
      <datalist id="reading-history-publishers">
        {#each readingHistoryPublishers as publisher (publisher)}
          <option value={publisher}></option>
        {/each}
      </datalist>
      <datalist id="reading-history-imprints">
        {#each readingHistoryImprints as imprint (imprint)}
          <option value={imprint}></option>
        {/each}
      </datalist>
      <datalist id="reading-history-languages">
        {#each COMMON_LANGUAGE_OPTIONS as language (language)}
          <option value={language}></option>
        {/each}
      </datalist>
      <datalist id="reading-history-countries">
        {#each COMMON_COUNTRY_OPTIONS as country (country)}
          <option value={country}></option>
        {/each}
      </datalist>
    <FilterSlot id="reading-history-more-filters" show={moreFiltersOpen}>
      <div class="mb-3 flex flex-col gap-4 rounded-container bg-surface-50-950/60 p-4" role="group" aria-label="More filters for read books">
        <div class="grid items-end gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <LabeledSelect
            id="reading-history-source-filter"
            class="block text-sm font-medium text-surface-800-200"
            selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
            label="Source"
            srLabel="for read books"
            bind:value={readingHistorySourceFilter}
            onchange={() => (immediate = false)}
          >
            <option value="all">All sources</option>
            {#each readingHistorySources as source (source)}
              <option value={source}>{readingSourceLabel(source)}</option>
            {/each}
          </LabeledSelect>
          {#if readingHistoryTags.length > 0}
            <div class="min-w-0">
              <LabeledSelect
                id="reading-history-tag-filter"
                class="block text-sm font-medium text-surface-800-200"
                selectClass={`select mt-2 min-h-10 w-full ${activeReadingHistoryIncludedTags.length > 0 ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                label="Tag"
                srLabel="to include for read books"
                disabled={availableReadingHistoryIncludeTags.length === 0 || activeReadingHistoryIncludedTags.length >= MAX_PERSONAL_TAGS}
                bind:value={() => readingHistoryIncludeTagSelectValue(), (next) => addReadingHistoryIncludedTag(next)}
              >
                <option value="">{availableReadingHistoryIncludeTags.length === 0 ? "All tags included" : activeReadingHistoryIncludedTags.length >= MAX_PERSONAL_TAGS ? "Tag limit reached" : "Include a tag…"}</option>
                {#each availableReadingHistoryIncludeTags as tag (tag)}
                  <option value={tag}>{tag}</option>
                {/each}
              </LabeledSelect>
              {#if onManageTags}
                <button
                  type="button"
                  data-manage-personal-tags
                  class="focus-ring mt-1.5 inline-flex min-h-8 items-center gap-1 rounded-md px-1 text-xs font-medium text-primary-700-300 underline-offset-2 hover:underline"
                  onclick={onManageTags}
                >
                  Manage tags
                </button>
              {/if}
            </div>
            <LabeledSelect
              id="reading-history-exclude-tag-filter"
              class="block text-sm font-medium text-surface-800-200"
              selectClass={`select mt-2 min-h-10 w-full ${activeReadingHistoryExcludedTags.length > 0 ? "preset-tonal-error ring-1 ring-error-500/60" : "preset-tonal-surface"}`}
              label="Exclude tag"
              srLabel="from read books"
              disabled={availableReadingHistoryExcludeTags.length === 0 || activeReadingHistoryExcludedTags.length >= MAX_PERSONAL_TAGS}
              bind:value={() => readingHistoryExcludeTagSelectValue(), (next) => addReadingHistoryExcludedTag(next)}
            >
              <option value="">{availableReadingHistoryExcludeTags.length === 0 ? "All tags excluded" : activeReadingHistoryExcludedTags.length >= MAX_PERSONAL_TAGS ? "Exclusion limit reached" : "Exclude a tag…"}</option>
              {#each availableReadingHistoryExcludeTags as tag (tag)}
                <option value={tag}>{tag}</option>
              {/each}
            </LabeledSelect>
          {/if}
          <LabeledSelect
            id="reading-history-recommendations-filter"
            class="block text-sm font-medium text-surface-800-200"
            selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
            label="Recommendations"
            srLabel="for read books"
            bind:value={readingHistoryExclusionFilter}
            onchange={() => (immediate = false)}
          >
            <option value="all">All reads</option>
            <option value="included">Included in recs</option>
            <option value="excluded">Excluded from recs</option>
          </LabeledSelect>
        </div>
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-reading-history-owned-only
            aria-pressed={readingHistoryOwnedOnly}
            class={`btn btn-sm btn-reflow min-h-10 ${
              readingHistoryOwnedOnly
                ? "preset-filled-secondary-500"
                : "preset-tonal-surface"
            }`}
            onclick={() => {
              readingHistoryOwnedOnly = !readingHistoryOwnedOnly;
              immediate = false;
            }}
          >
            Owned only
          </button>
          <button
            type="button"
            data-reading-history-on-loan-only
            aria-pressed={readingHistoryOnLoanOnly}
            class={`btn btn-sm btn-reflow min-h-10 ${
              readingHistoryOnLoanOnly
                ? "preset-filled-secondary-500"
                : "preset-tonal-surface"
            }`}
            onclick={() => {
              readingHistoryOnLoanOnly = !readingHistoryOnLoanOnly;
              immediate = false;
            }}
          >
            On loan / Due soon
          </button>
          <button
            type="button"
            data-reading-history-on-hold-only
            aria-pressed={readingHistoryOnHoldOnly}
            class={`btn btn-sm btn-reflow min-h-10 ${
              readingHistoryOnHoldOnly
                ? "preset-filled-secondary-500"
                : "preset-tonal-surface"
            }`}
            onclick={() => {
              readingHistoryOnHoldOnly = !readingHistoryOnHoldOnly;
              immediate = false;
            }}
          >
            On hold
          </button>
          <input
            type="search"
            data-reading-history-shelf-filter
            list="reading-history-shelf-locations"
            aria-label="Filter read books by shelf location"
            placeholder="Shelf location…"
            value={
              readingHistoryShelfFilter === SHELF_FILTER_UNASSIGNED
                ? ""
                : readingHistoryShelfFilter
            }
            oninput={(event) => {
              readingHistoryShelfFilter = event.currentTarget.value;
              readingHistoryShelfFilterMode = "substring";
              immediate = false;
            }}
            class={`input min-h-10 w-40 rounded-lg px-2.5 py-1 text-xs ${
              readingHistoryShelfFilter.trim()
                ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                : "preset-tonal-surface"
            }`}
          />
          <button
            type="button"
            data-reading-history-shelf-browser-toggle
            aria-expanded={readingHistoryShelfBrowserOpen}
            class={`btn btn-sm btn-reflow min-h-10 gap-1.5 ${
              readingHistoryShelfFilter.trim() || readingHistoryShelfBrowserOpen
                ? "preset-tonal-primary ring-1 ring-primary-500/50"
                : "preset-tonal-surface"
            }`}
            onclick={() => {
              readingHistoryShelfBrowserOpen = !readingHistoryShelfBrowserOpen;
            }}
          >
            <BookOpen size={14} aria-hidden="true" />
            <span class="max-w-[14rem] truncate tabular-nums">
              {#if readingHistoryShelfFilter === SHELF_FILTER_UNASSIGNED}
                Unassigned ({readingHistoryShelfBranchCount})
              {:else if readingHistoryShelfFilter.trim()}
                {readingHistoryShelfFilter.trim()} ({readingHistoryShelfBranchCount})
              {:else}
                Browse shelves
              {/if}
            </span>
            {#if readingHistoryShelfBrowserOpen}
              <ChevronUp size={14} aria-hidden="true" />
            {:else}
              <ChevronDown size={14} aria-hidden="true" />
            {/if}
          </button>
          <select
            data-reading-history-inventory-filter
            aria-label="Filter read books by shelf verification status"
            bind:value={readingHistoryInventoryFilter}
            onchange={() => (immediate = false)}
            class={`select min-h-10 w-40 rounded-lg px-2.5 py-1 text-xs ${
              readingHistoryInventoryFilter !== "all"
                ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                : "preset-tonal-surface"
            }`}
          >
            <option value="all">Verification: All</option>
            <option value="unverified">Unverified</option>
            <option value="present">Verified present</option>
            <option value="missing">Marked missing</option>
          </select>
          <select
            data-reading-history-condition-filter
            aria-label="Filter read books by copy condition"
            bind:value={readingHistoryConditionFilter}
            onchange={() => (immediate = false)}
            class={`select min-h-10 w-40 rounded-lg px-2.5 py-1 text-xs ${
              readingHistoryConditionFilter
                ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                : "preset-tonal-surface"
            }`}
          >
            <option value="">Condition: All</option>
            {#each COPY_CONDITION_VALUES as condition (condition)}
              <option value={condition}>{COPY_CONDITION_LABELS[condition]}</option>
            {/each}
          </select>
          <input
            type="search"
            data-reading-history-acquisition-source-filter
            list="reading-history-acquisition-sources"
            aria-label="Filter read books by acquisition source"
            placeholder="Acquired from…"
            bind:value={readingHistoryAcquisitionSourceFilter}
            oninput={() => (immediate = false)}
            class={`input min-h-10 w-40 rounded-lg px-2.5 py-1 text-xs ${
              readingHistoryAcquisitionSourceFilter.trim()
                ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                : "preset-tonal-surface"
            }`}
          />
          <input
            type="search"
            data-reading-history-recommended-by-filter
            list="reading-history-recommenders"
            aria-label="Filter read books by recommender"
            placeholder="Recommended by…"
            bind:value={readingHistoryRecommendedByFilter}
            oninput={() => (immediate = false)}
            class={`input min-h-10 w-40 rounded-lg px-2.5 py-1 text-xs ${
              readingHistoryRecommendedByFilter.trim()
                ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                : "preset-tonal-surface"
            }`}
          />
        </div>
        {#if readingHistoryShelfBrowserOpen}
          <div class="mt-2 w-full">
            <ShelfPathBrowser
              scope="history"
              shelfLocations={readingHistoryAllShelfValues}
              activePath={readingHistoryShelfFilter}
              activeMode={readingHistoryShelfFilterMode}
              {profileHeaders}
              onSelectPath={handleHistoryShelfSelect}
              onRenamed={handleHistoryShelfRenamed}
              {onScanShelf}
            />
          </div>
        {/if}
        <div class="flex w-full flex-wrap items-center gap-2 pt-1">
          <div
            role="group"
            aria-label="Filter read books by pace"
            data-reading-history-pace-filters
            class="flex flex-wrap items-center gap-1.5"
          >
            <span class="text-xs font-medium text-surface-800-200">Pace:</span>
            {#each PACE_OPTIONS as opt (opt.value)}
              <button
                type="button"
                data-reading-history-pace-pill={opt.value}
                aria-pressed={readingHistoryPaceFilter === opt.value}
                class={`btn btn-xs btn-reflow min-h-9 ${
                  readingHistoryPaceFilter === opt.value
                    ? "preset-filled-secondary-500"
                    : "preset-tonal-surface"
                }`}
                onclick={() => {
                  readingHistoryPaceFilter =
                    readingHistoryPaceFilter === opt.value ? "" : opt.value;
                  immediate = false;
                }}
              >
                {opt.label}
              </button>
            {/each}
          </div>
          <div
            role="group"
            aria-label="Filter read books by mood"
            data-reading-history-mood-filters
            class="flex flex-wrap items-center gap-1.5"
          >
            <span class="text-xs font-medium text-surface-800-200">Moods:</span>
            {#each MOOD_OPTIONS as opt (opt.value)}
              {const active = $derived(readingHistoryMoodFilters.includes(opt.value))}
              <button
                type="button"
                data-reading-history-mood-pill={opt.value}
                aria-pressed={active}
                class={`btn btn-xs btn-reflow min-h-9 ${
                  active
                    ? "preset-filled-secondary-500"
                    : "preset-tonal-surface"
                }`}
                onclick={() => {
                  readingHistoryMoodFilters = active
                    ? readingHistoryMoodFilters.filter((entry) => entry !== opt.value)
                    : normalizeMoods([...readingHistoryMoodFilters, opt.value]);
                  immediate = false;
                }}
              >
                {opt.label}
              </button>
            {/each}
          </div>
        </div>
        {#if readingHistorySettingPlaceOptions.length > 0 || readingHistorySettingPeriodOptions.length > 0}
          <div class="flex w-full flex-wrap items-center gap-2 pt-1">
            {#if readingHistorySettingPlaceOptions.length > 0}
              <div
                role="group"
                aria-label="Filter read books by setting place"
                data-reading-history-setting-place-filters
                class="flex flex-wrap items-center gap-1.5"
              >
                <span class="text-xs font-medium text-surface-700-300">Setting:</span>
                {#each readingHistorySettingPlaceOptions as opt (opt.value)}
                  {const active =
                    $derived(readingHistorySettingPlaceFilter.toLowerCase() ===
                    opt.value.toLowerCase())}
                  <button
                    type="button"
                    data-reading-history-setting-place-pill={opt.value}
                    aria-pressed={active}
                    class={`btn btn-xs btn-reflow min-h-9 ${
                      active
                        ? "preset-filled-secondary-500"
                        : "preset-tonal-surface"
                    }`}
                    onclick={() => toggleSettingPlaceFilter(opt.value)}
                  >
                    {opt.value}
                  </button>
                {/each}
              </div>
            {/if}
            {#if readingHistorySettingPeriodOptions.length > 0}
              <div
                role="group"
                aria-label="Filter read books by historical period"
                data-reading-history-setting-period-filters
                class="flex flex-wrap items-center gap-1.5"
              >
                <span class="text-xs font-medium text-surface-700-300">Era:</span>
                {#each readingHistorySettingPeriodOptions as opt (opt.value)}
                  {const active =
                    $derived(readingHistorySettingPeriodFilter.toLowerCase() ===
                    opt.value.toLowerCase())}
                  <button
                    type="button"
                    data-reading-history-setting-period-pill={opt.value}
                    aria-pressed={active}
                    class={`btn btn-xs btn-reflow min-h-9 ${
                      active
                        ? "preset-filled-secondary-500"
                        : "preset-tonal-surface"
                    }`}
                    onclick={() => toggleSettingPeriodFilter(opt.value)}
                  >
                    {opt.value}
                  </button>
                {/each}
              </div>
            {/if}
          </div>
        {/if}
        {#if customFieldDefinitions.length > 0}
          <div class="w-full pt-1">
            <CustomFieldFilterControl
              definitions={customFieldDefinitions}
              fieldSlug={readingHistoryCustomFieldSlug}
              filterValue={readingHistoryCustomFieldValue}
              scope="history"
              onFieldChange={(nextSlug) => {
                readingHistoryCustomFieldSlug = nextSlug;
                readingHistoryCustomFieldOperator =
                  defaultCustomFieldFilterOperator(
                    customFieldDefinitions.find((def) => def.slug === nextSlug)
                      ?.field_type,
                  );
                readingHistoryCustomFieldValue = "";
                immediate = false;
              }}
              onValueChange={(nextValue) => {
                readingHistoryCustomFieldValue = nextValue;
                immediate = false;
              }}
              onClear={() => {
                readingHistoryCustomFieldSlug = "";
                readingHistoryCustomFieldOperator = "eq";
                readingHistoryCustomFieldValue = "";
                immediate = false;
              }}
            />
          </div>
        {/if}
      </div>
    </FilterSlot>
    <FilterSlot id="reading-history-saved-views" show={savedViewsOpen}>
      <SavedViewsBar
        view="history"
        profileId={profileId ?? undefined}
        allPresets={savedFilterPresets}
        currentFilters={currentHistoryPresetFilters}
        presetCounts={historyPresetCounts}
        isPending={isPending ?? (() => false)}
        setPending={setPending ?? (() => noopSubmit)}
        onApply={applyHistoryFilterPreset}
      />
    </FilterSlot>
    <FilterSlot id="reading-history-tools" show={toolsOpen}>
      <div class="mb-3 flex flex-col gap-3 rounded-container bg-surface-50-950/60 p-4">
        <div class="flex flex-wrap items-center gap-2">
          <button
            type="button"
            data-reading-history-quotes-search-toggle
            aria-expanded={quotesSearchOpen}
            aria-controls="reading-history-quotes-search-panel"
            class={`btn btn-sm btn-reflow min-h-10 ${
              quotesSearchOpen
                ? "preset-tonal-primary"
                : "preset-tonal-surface"
            }`}
            onclick={() => void toggleQuotesSearchPanel()}
          >
            <Quote size={14} aria-hidden="true" />
            <span>Search quotes</span>
          </button>
          <button
            type="button"
            data-reading-history-quotes-import-toggle
            aria-expanded={quotesImportOpen}
            aria-controls="reading-history-quotes-import-panel"
            class={`btn btn-sm btn-reflow min-h-10 ${
              quotesImportOpen
                ? "preset-tonal-primary"
                : "preset-tonal-surface"
            }`}
            onclick={() => void toggleQuotesImportPanel()}
          >
            <Upload size={14} aria-hidden="true" />
            <span>Import highlights</span>
          </button>
          <button
            bind:this={duplicateReviewOpenerEl}
            type="button"
            data-reading-history-find-duplicates
            class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
            onclick={() => {
              duplicateReviewOpen = true;
            }}
          >
            <Search size={14} aria-hidden="true" />
            <span>Find duplicates</span>
          </button>
        </div>
        {#if synchronizedReadingHistory.length > 0}
          <div
            data-reading-history-metadata-audit
            class="flex w-full flex-col gap-2 rounded-container bg-surface-500/10 px-3 py-2 text-xs text-surface-700-300"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <button
                type="button"
                data-reading-history-metadata-audit-toggle
                aria-expanded={metadataAuditOpen || readingHistoryMissingFilter !== ""}
                aria-controls="reading-history-missing-metadata-filters"
                class="focus-ring inline-flex min-h-8 items-center gap-2 rounded-md text-left font-medium text-surface-900-100"
                onclick={() => {
                  metadataAuditOpen = !metadataAuditOpen;
                }}
              >
                <ChevronDown
                  size={14}
                  aria-hidden="true"
                  class={metadataAuditOpen || readingHistoryMissingFilter !== ""
                    ? "rotate-180 transition-transform motion-reduce:transition-none"
                    : "transition-transform motion-reduce:transition-none"}
                />
                <span>Metadata audit</span>
                <span class="font-normal text-surface-700-300 tabular-nums" data-reading-history-metadata-audit-summary>
                  {#if readingHistoryCompletenessSummary.hasAnyMissing}
                    {readingHistoryCompletenessSummary.incompleteCount} of {readingHistoryCompletenessSummary.totalBooks} {readingHistoryCompletenessSummary.totalBooks === 1 ? "book" : "books"} missing details
                  {:else}
                    All {readingHistoryCompletenessSummary.totalBooks} {readingHistoryCompletenessSummary.totalBooks === 1 ? "book" : "books"} complete
                  {/if}
                </span>
              </button>
              {#if readingHistoryMissingFilter !== ""}
                <button
                  type="button"
                  data-reading-history-clear-missing-filter
                  class="focus-ring inline-flex min-h-8 items-center rounded-md px-1.5 text-xs font-medium text-primary-700-300 underline-offset-2 hover:underline"
                  onclick={() => {
                    readingHistoryMissingFilter = "";
                    immediate = false;
                  }}
                >
                  Show all
                </button>
              {/if}
            </div>
            {#if metadataAuditOpen || readingHistoryMissingFilter !== ""}
              <div
                id="reading-history-missing-metadata-filters"
                role="group"
                aria-label="Filter read books by missing metadata"
                data-reading-history-missing-filters
                class="flex flex-wrap items-center gap-1.5"
              >
                <button
                  type="button"
                  data-reading-history-missing-pill="any"
                  aria-pressed={readingHistoryMissingFilter === "any"}
                  class={`btn btn-xs btn-reflow min-h-9 tabular-nums ${
                    readingHistoryMissingFilter === "any"
                      ? "preset-filled-secondary-500"
                      : "preset-tonal-surface"
                  }`}
                  onclick={() => {
                    readingHistoryMissingFilter =
                      readingHistoryMissingFilter === "any" ? "" : "any";
                    immediate = false;
                  }}
                >
                  Any missing ({readingHistoryCompletenessSummary.incompleteCount})
                </button>
                {#each MISSING_METADATA_FIELD_OPTIONS as opt (opt.field)}
                  {const active = $derived(readingHistoryMissingFilter === opt.field)}
                  {const count = $derived(readingHistoryCompletenessSummary.counts[opt.field])}
                  <button
                    type="button"
                    data-reading-history-missing-pill={opt.field}
                    aria-pressed={active}
                    class={`btn btn-xs btn-reflow min-h-9 tabular-nums ${
                      active
                        ? "preset-filled-secondary-500"
                        : "preset-tonal-surface"
                    }`}
                    onclick={() => {
                      readingHistoryMissingFilter = active ? "" : opt.field;
                      immediate = false;
                    }}
                  >
                    {opt.label} ({count})
                  </button>
                {/each}
              </div>
            {/if}
          </div>
        {/if}
      </div>
    </FilterSlot>
    <div class="mb-3 flex flex-wrap items-center gap-2 empty:hidden">
      {#if statsOnlyFilterActive}
        <button
          type="button"
          data-clear-stats-filters
          class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
          onclick={clearStatsOnlyFilters}
        >
          <X size={14} aria-hidden="true" /> Clear filters from Stats
        </button>
      {/if}
      {#if readingHistoryOwnedOnly || readingHistoryFormatFilter || readingHistoryOnLoanOnly || readingHistoryOnHoldOnly || readingHistoryInventoryFilter !== "all" || Boolean(readingHistoryConditionFilter) || readingHistoryShelfFilter.trim() || readingHistoryAcquisitionSourceFilter.trim() || readingHistoryRecommendedByFilter.trim() || readingHistoryPublisherFilter.trim() || readingHistoryImprintFilter.trim() || readingHistoryPaceFilter || readingHistoryMoodFilters.length > 0 || readingHistoryMissingFilter !== "" || Boolean(readingHistorySettingPlaceFilter) || Boolean(readingHistorySettingPeriodFilter)}
        <button
          type="button"
          data-clear-reading-history-owned-format
          class="focus-ring inline-flex min-h-9 items-center rounded-md px-2 text-xs font-medium text-primary-700-300 underline-offset-2 hover:underline"
          onclick={() => {
            readingHistoryOwnedOnly = false;
            readingHistoryFormatFilter = "";
            readingHistoryShelfFilter = "";
            readingHistoryInventoryFilter = "all";
            readingHistoryConditionFilter = "";
            readingHistoryAcquisitionSourceFilter = "";
            readingHistoryRecommendedByFilter = "";
            readingHistoryPublisherFilter = "";
            readingHistoryImprintFilter = "";
            readingHistoryOnLoanOnly = false;
            readingHistoryOnHoldOnly = false;
            readingHistoryPaceFilter = "";
            readingHistoryMoodFilters = [];
            readingHistoryMissingFilter = "";
            readingHistorySettingPlaceFilter = "";
            readingHistorySettingPeriodFilter = "";
            immediate = false;
          }}
        >
          Clear library filters
        </button>
      {/if}
      {#if readingHistoryShelfAuditSummary}
        <div
          data-reading-history-shelf-audit-summary
          class="flex w-full flex-wrap items-center gap-2 rounded-container bg-surface-500/10 px-3 py-1.5 text-xs text-surface-700-300"
        >
          <span class="font-semibold text-surface-900-100">
            Shelf audit ({readingHistoryShelfFilter.trim()}):
          </span>
          <span class="font-medium text-success-700-300">
            {readingHistoryShelfAuditSummary.present} verified
          </span>
          <span aria-hidden="true">·</span>
          <span>{readingHistoryShelfAuditSummary.unverified} unverified</span>
          <span aria-hidden="true">·</span>
          <span class="font-medium text-warning-700-300">
            {readingHistoryShelfAuditSummary.missing} missing
          </span>
          <span class="opacity-75">
            ({readingHistoryShelfAuditSummary.total} total)
          </span>
        </div>
      {/if}
    </div>
    <datalist id="reading-history-quote-theme-suggestions">
      {#each quoteThemeTags as entry (entry.tag)}
        <option value={entry.tag}></option>
      {/each}
    </datalist>
    {#if quotesSearchOpen}
      <section
        id="reading-history-quotes-search-panel"
        data-quotes-search-panel
        aria-label="Search saved quotes across your library"
        class="card mb-5 min-w-0 bg-surface-50-950/60 p-4"
      >
        {#if quoteThemeTags.length > 0 || quotesSearchTag}
          <div
            role="group"
            aria-label="Filter quotes by theme"
            data-quotes-theme-filters
            class="mb-3 flex flex-wrap items-center gap-1.5"
          >
            <button
              type="button"
              data-quotes-theme-chip=""
              aria-pressed={!quotesSearchTag}
              class={`btn btn-xs btn-reflow min-h-8 rounded-full px-2.5 text-xs ${!quotesSearchTag ? "preset-filled-secondary-500 font-semibold" : "preset-tonal-surface"}`}
              onclick={() => selectQuotesThemeTag("")}
            >
              All themes
            </button>
            {#each quoteThemeTags as entry (entry.tag)}
              {const isSelected = $derived(quotesSearchTag === entry.tag)}
              <button
                type="button"
                data-quotes-theme-chip={entry.tag}
                aria-pressed={isSelected}
                class={`btn btn-xs btn-reflow min-h-8 rounded-full px-2.5 text-xs tabular-nums ${isSelected ? "preset-filled-secondary-500 font-semibold" : "preset-tonal-surface"}`}
                onclick={() => selectQuotesThemeTag(entry.tag)}
              >
                <span>#{entry.tag}</span>
                <span class="opacity-75">({entry.count})</span>
              </button>
            {/each}
          </div>
        {/if}
        {#if resurfacedQuote && resurfacedQuoteTotal > 0}
          {const rediscoverLocBadge = $derived(formatQuoteLocationBadge(
            resurfacedQuote.location_type,
            resurfacedQuote.location_value,
          ))}
          {const isCaughtUp = $derived(resurfacedQuoteDueCount === 0 && !resurfacedQuoteIsDue)}
          {const showQuoteContent = $derived(!isCaughtUp || previewUpcomingQuote)}
          <article
            data-rediscover-quote-card={resurfacedQuote.id}
            aria-labelledby="rediscover-quote-heading"
            tabindex="-1"
            class="focus-ring mb-4 rounded-container bg-surface-500/10 p-3.5"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3
                id="rediscover-quote-heading"
                class="flex flex-wrap items-center gap-1.5 text-xs font-semibold text-primary-700-300"
              >
                <span>Rediscover a quote</span>
                {#if quotesSearchTag}
                  <span
                    data-rediscover-quote-theme
                    class="badge badge-sm rounded-full normal-case preset-tonal-primary"
                  >
                    #{quotesSearchTag}
                  </span>
                {/if}
                <span
                  data-rediscover-quote-status
                  class={`badge badge-sm rounded-full normal-case tabular-nums ${isCaughtUp ? "preset-tonal-secondary" : "preset-filled-primary-500"}`}
                >
                  {isCaughtUp
                    ? "Caught up"
                    : resurfacedQuoteIsDue
                      ? `${resurfacedQuoteDueCount} due`
                      : `Not due yet · ${resurfacedQuoteDueCount} due`}
                </span>
              </h3>
              {#if showQuoteContent}
                <div class="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    data-rediscover-quote-open={resurfacedQuote.read_id}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                    onclick={() => {
                      if (resurfacedQuote) {
                        void jumpToQuoteBook(resurfacedQuote.read_id);
                      }
                    }}
                  >
                    Open in book
                  </button>
                  <button
                    type="button"
                    data-rediscover-quote-next
                    disabled={resurfacedQuoteTotal <= 1 || resurfacedQuoteState === "loading"}
                    aria-busy={resurfacedQuoteState === "loading"}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-primary"
                    onclick={() => {
                      if (resurfacedQuote && resurfacedQuoteTotal > 1) {
                        void loadResurfacedQuote({
                          excludeId: resurfacedQuote.id,
                          markSurfaced: true,
                          tag: quotesSearchTag,
                        });
                      }
                    }}
                  >
                    <RefreshCw
                      size={12}
                      aria-hidden="true"
                      class={resurfacedQuoteState === "loading" ? "animate-spin" : ""}
                    />
                    Show another
                  </button>
                </div>
              {/if}
            </div>
            {#if isCaughtUp}
              <div
                data-rediscover-quote-caught-up
                class="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-surface-100-900/70 px-3 py-2 text-xs text-surface-700-300"
              >
                <p class="text-reflow">
                  You’re caught up{quotesSearchTag ? ` on #${quotesSearchTag} quotes` : ""}.
                  {#if resurfacedQuote.next_review_at}
                    Next scheduled review: <span class="font-medium text-surface-900-100 tabular-nums">{formatQuoteReviewDate(resurfacedQuoteNextDueAt ?? resurfacedQuote.next_review_at)}</span>.
                  {/if}
                </p>
                <button
                  type="button"
                  data-rediscover-quote-preview-upcoming
                  aria-expanded={previewUpcomingQuote}
                  class="btn btn-xs btn-reflow min-h-8 preset-tonal-primary"
                  onclick={() => {
                    previewUpcomingQuote = !previewUpcomingQuote;
                  }}
                >
                  {previewUpcomingQuote ? "Hide preview" : "Preview next scheduled quote"}
                </button>
              </div>
            {/if}
            {#if showQuoteContent}
              <blockquote class="text-reflow mt-2 border-l-2 border-primary-500/60 pl-2.5 text-sm leading-5 text-surface-950-50">
                “{resurfacedQuote.quote_text}”
              </blockquote>
              {#if resurfacedQuote.note}
                <p class="text-reflow mt-1.5 text-xs leading-4 text-surface-700-300">
                  {resurfacedQuote.note}
                </p>
              {/if}
              {#if Array.isArray(resurfacedQuote.tags) && resurfacedQuote.tags.length > 0}
                <div class="mt-2 flex flex-wrap items-center gap-1" data-rediscover-quote-tags>
                  {#each resurfacedQuote.tags as tag (tag)}
                    <span class="badge badge-sm rounded-full preset-tonal-primary text-xs">
                      #{tag}
                    </span>
                  {/each}
                </div>
              {/if}
              <div class="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                <span class="font-semibold text-surface-900-100">{resurfacedQuote.book_title}</span>
                {#if resurfacedQuote.book_author}
                  <span aria-hidden="true">·</span>
                  <span>{resurfacedQuote.book_author}</span>
                {/if}
                {#if rediscoverLocBadge}
                  <span class="badge badge-sm rounded-full preset-tonal-secondary tabular-nums">
                    {rediscoverLocBadge}
                  </span>
                {/if}
              </div>
              <div
                role="group"
                aria-label="Schedule next quote review"
                data-rediscover-quote-actions
                class="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-surface-300-700/50 pt-2.5"
              >
                <div class="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    data-rediscover-quote-action="soon"
                    disabled={resurfacedQuoteState === "loading"}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-secondary"
                    onclick={() => {
                      if (resurfacedQuote) {
                        void loadResurfacedQuote({
                          quoteId: resurfacedQuote.id,
                          action: "soon",
                          tag: quotesSearchTag,
                        });
                      }
                    }}
                  >
                    Soon
                  </button>
                  <button
                    type="button"
                    data-rediscover-quote-action="later"
                    disabled={resurfacedQuoteState === "loading"}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-secondary"
                    onclick={() => {
                      if (resurfacedQuote) {
                        void loadResurfacedQuote({
                          quoteId: resurfacedQuote.id,
                          action: "later",
                          tag: quotesSearchTag,
                        });
                      }
                    }}
                  >
                    Later
                  </button>
                  <button
                    type="button"
                    data-rediscover-quote-action="someday"
                    disabled={resurfacedQuoteState === "loading"}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-secondary"
                    onclick={() => {
                      if (resurfacedQuote) {
                        void loadResurfacedQuote({
                          quoteId: resurfacedQuote.id,
                          action: "someday",
                          tag: quotesSearchTag,
                        });
                      }
                    }}
                  >
                    Someday
                  </button>
                </div>
                <div class="flex flex-wrap items-center gap-1.5">
                  <button
                    type="button"
                    data-rediscover-quote-action="master"
                    disabled={resurfacedQuoteState === "loading"}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                    onclick={() => {
                      if (resurfacedQuote) {
                        void loadResurfacedQuote({
                          quoteId: resurfacedQuote.id,
                          action: "master",
                          tag: quotesSearchTag,
                        });
                      }
                    }}
                  >
                    Master
                  </button>
                  <button
                    type="button"
                    data-rediscover-quote-action="archive"
                    disabled={resurfacedQuoteState === "loading"}
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                    onclick={() => {
                      if (resurfacedQuote) {
                        void loadResurfacedQuote({
                          quoteId: resurfacedQuote.id,
                          action: "archive",
                          tag: quotesSearchTag,
                        });
                      }
                    }}
                  >
                    Archive
                  </button>
                </div>
              </div>
            {/if}
            {#if resurfacedQuoteState === "error" && resurfacedQuoteError}
              <InlineAlert size="sm" message={resurfacedQuoteError} class="mt-2" />
            {/if}
          </article>
        {:else if resurfacedQuoteState === "ready" && resurfacedQuoteTotal === 0 && resurfacedQuoteRetiredCount > 0}
          <article
            data-rediscover-quote-empty
            aria-labelledby="rediscover-quote-empty-heading"
            tabindex="-1"
            class="focus-ring mb-4 rounded-container bg-surface-500/10 p-3.5"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <h3
                id="rediscover-quote-empty-heading"
                class="flex flex-wrap items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-surface-700-300"
              >
                <span>Rediscover a quote</span>
                {#if quotesSearchTag}
                  <span
                    data-rediscover-quote-theme
                    class="badge badge-sm rounded-full normal-case preset-tonal-primary"
                  >
                    #{quotesSearchTag}
                  </span>
                {/if}
                <span
                  data-rediscover-quote-status
                  class="badge badge-sm rounded-full normal-case preset-tonal-surface tabular-nums"
                >
                  0 active
                </span>
              </h3>
              <div class="flex flex-wrap items-center gap-1.5">
                {#if resurfacedQuoteMasteredCount > 0}
                  <button
                    type="button"
                    data-rediscover-quote-view-mastered
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                    onclick={() => selectQuotesReviewState("mastered")}
                  >
                    View mastered ({resurfacedQuoteMasteredCount})
                  </button>
                {/if}
                {#if resurfacedQuoteArchivedCount > 0}
                  <button
                    type="button"
                    data-rediscover-quote-view-archived
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                    onclick={() => selectQuotesReviewState("archived")}
                  >
                    View archived ({resurfacedQuoteArchivedCount})
                  </button>
                {/if}
              </div>
            </div>
            <p class="text-reflow mt-2 text-xs leading-4 text-surface-700-300">
              All {resurfacedQuoteRetiredCount} saved {resurfacedQuoteRetiredCount === 1 ? "quote" : "quotes"}{quotesSearchTag ? ` tagged #${quotesSearchTag}` : ""} are mastered or archived. Filter below to restore any quote to active review.
            </p>
          </article>
        {/if}
        <div
          role="group"
          aria-label="Filter quotes by review state"
          data-quotes-review-state-filters
          class="mb-3 flex flex-wrap items-center gap-1.5"
        >
          {#each [
            { value: "" as const, label: "All quotes" },
            { value: "active" as const, label: "Active" },
            { value: "mastered" as const, label: "Mastered" },
            { value: "archived" as const, label: "Archived" },
          ] as option (option.value)}
            {const isSelected = $derived(quotesSearchReviewState === option.value)}
            <button
              type="button"
              data-quotes-review-state-chip={option.value}
              aria-pressed={isSelected}
              class={`btn btn-xs btn-reflow min-h-8 rounded-full px-2.5 text-xs ${isSelected ? "preset-filled-secondary-500 font-semibold" : "preset-tonal-surface"}`}
              onclick={() => selectQuotesReviewState(option.value)}
            >
              {option.label}
            </button>
          {/each}
        </div>
        <form
          aria-label="Search saved quotes"
          class="flex flex-wrap items-center gap-2"
          onsubmit={(event) => {
            event.preventDefault();
            void runQuotesSearch(
              quotesSearchQuery,
              quotesSearchTag,
              quotesSearchReviewState,
            );
          }}
        >
          <label for="reading-history-quotes-search" class="sr-only">
            Search saved quotes across your library
          </label>
          <div class="relative min-w-[14rem] flex-1">
            <Search
              size={15}
              aria-hidden="true"
              class="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-surface-700-300"
            />
            <input
              id="reading-history-quotes-search"
              data-quotes-search-input
              type="search"
              autocomplete="off"
              placeholder="Search quote text, notes, book titles, or authors…"
              value={quotesSearchQuery}
              oninput={(event) => {
                quotesSearchQuery = (event.currentTarget as HTMLInputElement).value;
                void runQuotesSearch(
                  quotesSearchQuery,
                  quotesSearchTag,
                  quotesSearchReviewState,
                );
              }}
              class="input min-h-10 w-full rounded-xl pl-9 pr-3 text-sm preset-tonal-surface"
            />
          </div>
          <button
            type="submit"
            data-quotes-search-submit
            disabled={quotesSearchState === "loading"}
            class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
          >
            Search
          </button>
          {#if quotesSearchQuery.trim() || quotesSearchTag || quotesSearchReviewState}
            <button
              type="button"
              data-quotes-search-clear
              class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
              onclick={clearQuotesSearch}
            >
              Clear
            </button>
          {/if}
        </form>
        <div class="mt-3">
          {#if quotesSearchState === "loading"}
            <p class="flex items-center gap-2 text-xs text-surface-700-300" aria-busy="true">
              <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
              Searching saved quotes…
            </p>
          {:else if quotesSearchState === "error"}
            <InlineAlert size="sm" message={quotesSearchError} />
          {:else if quotesSearchState === "ready"}
            <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
              <p data-quotes-search-summary class="text-xs text-surface-700-300 tabular-nums">
                {quotesSearchTotal} {quotesSearchReviewState ? `${quotesSearchReviewState} ` : ""}{quotesSearchTotal === 1 ? "quote" : "quotes"}{quotesSearchTag ? ` tagged #${quotesSearchTag}` : ""}{quotesSearchQuery.trim() ? ` matching “${quotesSearchQuery.trim()}”` : !quotesSearchTag && !quotesSearchReviewState ? " saved across your library" : ""}
              </p>
              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  data-quotes-export-markdown
                  disabled={quotesSearchTotal === 0}
                  aria-disabled={quotesExportPending !== null || undefined}
                  aria-busy={quotesExportPending === "search:markdown"}
                  class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                  onclick={() =>
                    void downloadQuotesExport({
                      format: "markdown",
                      q: quotesSearchQuery,
                      tag: quotesSearchTag,
                      reviewState: quotesSearchReviewState,
                    })}
                >
                  <Download size={13} aria-hidden="true" />
                  <span>{quotesExportPending === "search:markdown" ? "Exporting…" : "Export Markdown"}</span>
                </button>
                <button
                  type="button"
                  data-quotes-export-csv
                  disabled={quotesSearchTotal === 0}
                  aria-disabled={quotesExportPending !== null || undefined}
                  aria-busy={quotesExportPending === "search:csv"}
                  class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                  onclick={() =>
                    void downloadQuotesExport({
                      format: "csv",
                      q: quotesSearchQuery,
                      tag: quotesSearchTag,
                      reviewState: quotesSearchReviewState,
                    })}
                >
                  <Download size={13} aria-hidden="true" />
                  <span>{quotesExportPending === "search:csv" ? "Exporting…" : "Export CSV"}</span>
                </button>
              </div>
            </div>
            {#if quotesExportError}
              <div class="mb-2">
                <InlineAlert size="sm" message={quotesExportError} />
              </div>
            {/if}
            {#if quotesSearchResults.length === 0}
              <p data-quotes-search-empty class="text-xs text-surface-700-300">
                {quotesSearchQuery.trim() || quotesSearchTag || quotesSearchReviewState
                  ? "No saved quotes match that filter yet."
                  : "No quotes saved yet. Open any book's Quotes drawer below to add one."}
              </p>
            {:else}
              <div class="divide-y divide-surface-300-700/50 rounded-container bg-surface-500/10">
                {#each quotesSearchResults as match (match.id)}
                  {const locBadge = $derived(formatQuoteLocationBadge(match.location_type, match.location_value))}
                  {const matchReviewState = $derived(match.review_state ?? "active")}
                  {const isRetiredMatch = $derived(matchReviewState === "mastered" || matchReviewState === "archived")}
                  <div
                    data-quote-search-result={match.id}
                    class="flex flex-col gap-2 px-3 py-2.5 sm:flex-row sm:items-start sm:justify-between"
                  >
                    <div class="min-w-0 flex-1 space-y-1">
                      <blockquote class="text-reflow border-l-2 border-primary-500/60 pl-2.5 text-sm leading-5 text-surface-950-50">
                        “{match.quote_text}”
                      </blockquote>
                      {#if match.note}
                        <p class="text-reflow text-xs leading-4 text-surface-700-300">
                          {match.note}
                        </p>
                      {/if}
                      {#if Array.isArray(match.tags) && match.tags.length > 0}
                        <div class="flex flex-wrap items-center gap-1" data-quote-search-result-tags={match.id}>
                          {#each match.tags as tag (tag)}
                            <button
                              type="button"
                              class="badge badge-sm rounded-full preset-tonal-primary text-xs hover:opacity-90"
                              aria-label={`Filter quotes by theme ${tag}`}
                              onclick={() => selectQuotesThemeTag(tag)}
                            >
                              #{tag}
                            </button>
                          {/each}
                        </div>
                      {/if}
                      <div class="flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                        <span class="font-semibold text-surface-900-100">{match.book_title}</span>
                        {#if match.book_author}
                          <span aria-hidden="true">·</span>
                          <span>{match.book_author}</span>
                        {/if}
                        {#if locBadge}
                          <span class="badge badge-sm rounded-full preset-tonal-secondary tabular-nums">
                            {locBadge}
                          </span>
                        {/if}
                        {#if isRetiredMatch}
                          <span
                            data-quote-review-state-badge={match.id}
                            class="badge badge-sm rounded-full preset-tonal-surface capitalize"
                          >
                            {matchReviewState}
                          </span>
                        {:else if match.next_review_at}
                          <span class="tabular-nums">
                            Next review: {formatQuoteReviewDate(match.next_review_at)}
                          </span>
                        {/if}
                      </div>
                    </div>
                    <div class="flex shrink-0 flex-wrap items-center gap-1.5">
                      {#if isRetiredMatch}
                        <button
                          type="button"
                          data-restore-quote={match.id}
                          disabled={restoringQuoteId === match.id}
                          aria-busy={restoringQuoteId === match.id}
                          class="btn btn-xs btn-reflow min-h-8 shrink-0 preset-tonal-primary"
                          onclick={() => void restoreQuoteToActive(match)}
                        >
                          Restore to review
                        </button>
                      {/if}
                      <button
                        type="button"
                        data-jump-to-quote-book={match.read_id}
                        class="btn btn-xs btn-reflow min-h-8 shrink-0 preset-tonal-surface"
                        onclick={() => void jumpToQuoteBook(match.read_id)}
                      >
                        Open in book
                      </button>
                    </div>
                  </div>
                {/each}
              </div>
            {/if}
          {/if}
        </div>
      </section>
    {/if}
    {#if quotesImportOpen}
      <section
        id="reading-history-quotes-import-panel"
        data-quotes-import-panel
        aria-label="Import Kindle, Readwise CSV, Kobo, Apple Books, or KOReader highlights"
        class="card mb-5 min-w-0 bg-surface-50-950/60 p-4"
      >
        <div class="flex flex-wrap items-start justify-between gap-2">
          <div class="min-w-0 flex-1">
            <h3 class="text-sm font-semibold text-surface-950-50">
              Import highlights
            </h3>
            <p class="mt-0.5 text-xs text-surface-700-300">
              Upload a Kindle <code class="font-mono">My Clippings.txt</code> file, a Readwise CSV export, a Kobo export (<code class="font-mono">KoboReader.sqlite</code>, <code class="font-mono">.db</code>, <code class="font-mono">.txt</code>, or <code class="font-mono">.json</code>), macOS Apple Books SQLite files (select both <code class="font-mono">AEAnnotation*.sqlite</code> and <code class="font-mono">BKLibrary*.sqlite</code>), or a KOReader export (<code class="font-mono">.json</code> or <code class="font-mono">.md</code>), up to 10 MB total. Inline Action Tags (<code class="font-mono">.c1</code>/<code class="font-mono">.c2</code>, <code class="font-mono">.h1</code>/<code class="font-mono">.h2</code>, <code class="font-mono">.tag</code>) are normalized automatically.
            </p>
          </div>
          <button
            type="button"
            data-quotes-import-close
            aria-label="Close import highlights panel"
            class="btn btn-xs btn-reflow min-h-8 shrink-0 preset-tonal-surface"
            onclick={() => void toggleQuotesImportPanel()}
          >
            <X size={14} aria-hidden="true" />
            <span>Close</span>
          </button>
        </div>

        <div class="mt-3 flex flex-wrap items-center gap-2">
          <label
            for="reading-history-quotes-import-file"
            class="sr-only"
          >
            Choose Kindle, Readwise CSV, Kobo, Apple Books, or KOReader highlights file
          </label>
          <input
            bind:this={quotesImportInputEl}
            id="reading-history-quotes-import-file"
            data-quotes-import-file
            type="file"
            multiple
            accept=".txt,.csv,.sqlite,.db,.json,.md,text/plain,text/csv,text/markdown,application/json,application/x-sqlite3,application/vnd.sqlite3"
            disabled={quotesImportState === "previewing" || quotesImportState === "committing"}
            onchange={handleQuotesImportFileChange}
            class="input min-h-10 max-w-full flex-1 rounded-xl px-3 py-1.5 text-xs preset-tonal-surface file:mr-3 file:rounded-lg file:border-0 file:bg-primary-500/15 file:px-2.5 file:py-1 file:text-xs file:font-semibold file:text-primary-700-300"
          />
          {#if quotesImportFileName || quotesImportPreview || quotesImportResult || quotesImportError}
            <button
              type="button"
              data-quotes-import-clear
              disabled={quotesImportState === "previewing" || quotesImportState === "committing"}
              class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
              onclick={clearQuotesImport}
            >
              Clear
            </button>
          {/if}
        </div>

        {#if quotesImportState === "previewing"}
          <p
            data-quotes-import-loading
            class="mt-3 flex items-center gap-2 text-xs text-surface-700-300"
            aria-busy="true"
          >
            <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
            Analyzing {quotesImportFileName}…
          </p>
        {:else if quotesImportState === "error"}
          <div class="mt-3">
            <InlineAlert size="sm" message={quotesImportError} />
          </div>
        {:else if quotesImportState === "done" && quotesImportResult}
          <div
            data-quotes-import-success
            class="mt-3 rounded-container bg-success-500/10 p-3 text-xs text-surface-950-50"
          >
            <div class="flex flex-wrap items-center gap-2">
              <span class="badge badge-sm rounded-full preset-tonal-success font-semibold">
                {formatQuoteImportSource(quotesImportResult.source)}
              </span>
              <span class="font-semibold tabular-nums">
                Imported {quotesImportResult.imported} {quotesImportResult.imported === 1 ? "quote" : "quotes"}
                {#if quotesImportResult.notes_merged > 0}
                  · Merged {quotesImportResult.notes_merged} {quotesImportResult.notes_merged === 1 ? "note" : "notes"}
                {/if}
                {#if quotesImportResult.duplicates > 0}
                  · {quotesImportResult.duplicates} {quotesImportResult.duplicates === 1 ? "duplicate" : "duplicates"} skipped
                {/if}
              </span>
            </div>
            {#if quotesImportResult.unmatched_books.length > 0}
              <p class="mt-1.5 text-surface-700-300">
                {quotesImportResult.unmatched_books.length} unmatched {quotesImportResult.unmatched_books.length === 1 ? "book was" : "books were"} skipped. Add missing books to Reading History and re-import to include them.
              </p>
            {/if}
          </div>
        {:else if (quotesImportState === "ready" || quotesImportState === "committing") && quotesImportPreview}
          {const preview = $derived(quotesImportPreview)}
          {const canCommit = $derived(preview.ready_to_import > 0 || preview.notes_merged > 0)}
          <div
            data-quotes-import-preview
            class="mt-3 space-y-3 rounded-container bg-surface-500/10 p-3"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-1.5 text-xs">
                <span
                  data-quotes-import-source
                  class="badge badge-sm rounded-full preset-tonal-secondary font-semibold"
                >
                  {formatQuoteImportSource(preview.source)}
                </span>
                <span data-quotes-import-counts class="text-surface-800-200 tabular-nums">
                  {preview.ready_to_import} ready to import
                  · {preview.matched_books} {preview.matched_books === 1 ? "matched book" : "matched books"}
                  {#if preview.notes_merged > 0}
                    · {preview.notes_merged} {preview.notes_merged === 1 ? "note merge" : "note merges"}
                  {/if}
                  {#if preview.duplicates > 0}
                    · {preview.duplicates} {preview.duplicates === 1 ? "duplicate" : "duplicates"}
                  {/if}
                  {#if preview.skipped_bookmarks > 0}
                    · {preview.skipped_bookmarks} {preview.skipped_bookmarks === 1 ? "bookmark" : "bookmarks"} skipped
                  {/if}
                  {#if preview.skipped_invalid > 0}
                    · {preview.skipped_invalid} invalid skipped
                  {/if}
                </span>
              </div>
              <button
                type="button"
                data-quotes-import-confirm
                disabled={!canCommit || quotesImportState === "committing"}
                class="btn btn-sm btn-reflow min-h-9 preset-filled-primary-500 disabled:opacity-50"
                onclick={() => void confirmQuotesImport()}
              >
                {#if quotesImportState === "committing"}
                  <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                  <span>Importing…</span>
                {:else}
                  <span>Confirm import</span>
                {/if}
              </button>
            </div>

            {#if preview.items.length > 0}
              <div
                data-quotes-import-sample
                class="max-h-56 divide-y divide-surface-300-700/50 overflow-y-auto rounded-container bg-surface-500/10"
              >
                {#each preview.items as item, index (`${item.read_id}-${index}`)}
                  {const locBadge = $derived(formatQuoteLocationBadge(item.location_type, item.location_value))}
                  <div class="space-y-1 px-3 py-2 text-xs">
                    <div class="flex flex-wrap items-center justify-between gap-1.5">
                      <span class="font-semibold text-surface-900-100">
                        {item.book_title}{#if item.book_author}<span class="mx-1 font-normal text-surface-700-300" aria-hidden="true">·</span>{item.book_author}{/if}
                      </span>
                      <div class="flex flex-wrap items-center gap-1">
                        {#if locBadge}
                          <span class="badge badge-sm rounded-full preset-tonal-secondary tabular-nums">
                            {locBadge}
                          </span>
                        {/if}
                        <span
                          class={`badge badge-sm rounded-full ${
                            item.action === "import"
                              ? "preset-tonal-primary"
                              : item.action === "merge_note"
                                ? "preset-tonal-warning"
                                : "preset-tonal-surface"
                          }`}
                        >
                          {item.action === "import"
                            ? "New"
                            : item.action === "merge_note"
                              ? "Merge note"
                              : "Duplicate"}
                        </span>
                      </div>
                    </div>
                    <p class="line-clamp-2 text-surface-800-200">
                      “{item.quote_text}”
                    </p>
                    {#if item.note}
                      <p class="line-clamp-1 text-xs text-surface-700-300">
                        Note: {item.note}
                      </p>
                    {/if}
                    {#if Array.isArray(item.tags) && item.tags.length > 0}
                      <div
                        class="flex flex-wrap items-center gap-1"
                        data-quotes-import-item-tags
                      >
                        {#each item.tags as tag (tag)}
                          <span class="badge badge-sm rounded-full preset-tonal-primary text-xs">
                            #{tag}
                          </span>
                        {/each}
                      </div>
                    {/if}
                  </div>
                {/each}
              </div>
              {#if preview.truncated_items > 0}
                <p class="text-xs text-surface-700-300 tabular-nums">
                  Showing first {preview.items.length} matched quotes ({preview.truncated_items} more in file).
                </p>
              {/if}
            {:else if preview.unmatched_books.length === 0}
              <p class="text-xs text-surface-700-300">
                No importable highlights were found in this file.
              </p>
            {/if}

            {#if preview.unmatched_books.length > 0}
              <div
                data-quotes-import-unmatched
                class="rounded-container bg-warning-500/10 p-2.5 text-xs"
              >
                <p class="font-semibold text-surface-950-50 tabular-nums">
                  Unmatched books ({preview.unmatched_books.length + preview.truncated_unmatched_books}, {preview.unmatched_quotes} {preview.unmatched_quotes === 1 ? "highlight" : "highlights"} skipped)
                </p>
                <p class="mt-0.5 text-xs text-surface-700-300">
                  Add these books to Reading History and re-import to save their highlights:
                </p>
                <ul class="mt-1.5 list-disc space-y-0.5 pl-4 text-xs text-surface-800-200">
                  {#each preview.unmatched_books as book (`${book.title}::${book.author}`)}
                    <li>
                      <span class="font-medium">{book.title}</span>{#if book.author}<span class="mx-1" aria-hidden="true">—</span>{book.author}{/if} ({book.quote_count})
                    </li>
                  {/each}
                </ul>
                {#if preview.truncated_unmatched_books > 0}
                  <p class="mt-1 text-xs text-surface-700-300 tabular-nums">
                    …and {preview.truncated_unmatched_books} more unmatched {preview.truncated_unmatched_books === 1 ? "book" : "books"}.
                  </p>
                {/if}
              </div>
            {/if}
          </div>
        {/if}
      </section>
    {/if}
    {#if historyListsPanelOpen}
      <CustomListsPanel
        bind:this={historyListsPanelRef}
        lists={effectiveCustomLists}
        listsLoading={effectiveCustomListsLoading}
        listsError={effectiveCustomListsError}
        selectedListId={selectedHistoryListId}
        {profileHeaders}
        onSelectList={(id) => (selectedHistoryListId = id)}
        onListsChanged={refreshHistoryCustomLists}
        onRetryLists={refreshHistoryCustomLists}
        {onFindSimilarList}
        onClose={() => (historyListsPanelOpen = false)}
      />
    {/if}
  {/if}
  {#if readingHistoryScoreState === "loading"}
    <p class="mb-4 text-sm text-surface-700-300">
      Calculating Bookward scores for {scoredReadingHistoryCount} of {readingHistory.length} read books…
    </p>
  {:else if readingHistoryScoreState === "error"}
    <div class="mb-4 flex flex-wrap items-center gap-3">
      <InlineAlert
        tone="warning"
        size="sm"
        message={`${ensureTerminalPunctuation(readingHistoryScoreError)} Scores loaded for ${scoredReadingHistoryCount} of ${readingHistory.length} books.`}
      />
      <button type="button" data-reading-history-score-retry class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => void retryReadingHistoryScoring()}>Retry scoring</button>
    </div>
  {/if}
  {#if historyBulkUndoBanner}
    <div
      data-history-bulk-undo-banner
      role="group"
      aria-label="Bulk edit undo notification"
      class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-container preset-tonal-success px-4 py-3 text-sm"
    >
      <p class="min-w-0 flex-1 text-surface-950-50">{historyBulkUndoBanner.message}</p>
      <div class="flex shrink-0 items-center gap-2">
        <button
          type="button"
          data-history-bulk-undo-btn
          class="btn btn-sm min-h-9 preset-tonal-primary"
          disabled={historyBulkUndoPending}
          aria-busy={historyBulkUndoPending}
          onclick={() => void undoHistoryBulkEdit()}
        >
          {#if historyBulkUndoPending}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} aria-hidden="true" />{/if}
          Undo
        </button>
        <button
          type="button"
          data-history-bulk-undo-dismiss
          class="btn btn-icon btn-sm min-h-8 min-w-8 preset-tonal-surface"
          aria-label="Dismiss undo notification"
          onclick={dismissHistoryBulkUndoBanner}
        >
          <X size={15} aria-hidden="true" />
        </button>
      </div>
    </div>
  {/if}
  {#if readingHistoryState === "idle" || readingHistoryState === "loading"}
    <div class="card flex min-h-48 items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-sm text-surface-700-300" aria-busy="true"><RefreshCw size={17} class="animate-spin" />Loading your read books…</div>
  {:else if readingHistoryState === "error"}
    <div class="card flex min-h-48 flex-col items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-center">
      <InlineAlert message={readingHistoryError} />
      <button type="button" data-reading-history-retry class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" onclick={() => void loadReadingHistory({ fromRetry: true })}><RefreshCw size={14} /> Try again</button>
    </div>
  {:else if readingHistoryState === "ready" && visibleReadingHistory.length > 0}
    <datalist id="reading-history-tag-suggestions">
      {#each readingHistoryTags as suggestion (suggestion)}
        <option value={suggestion}></option>
      {/each}
    </datalist>
    {#if readingHistorySeriesFilter !== null}
      <div
        data-reading-history-active-series-bar
        class="mb-3 flex flex-wrap items-center gap-3 text-xs text-surface-700-300"
      >
        <p>
          Showing {filteredReadingHistory.length} {filteredReadingHistory.length === 1 ? "book" : "books"} in <span class="font-semibold text-surface-950-50">{activeStartedSeriesEntry?.display_name ?? readingHistorySeriesFilter}</span>
        </p>
        <button
          type="button"
          data-clear-started-series-filter
          class="btn btn-xs btn-reflow min-h-10 text-primary-700-300 underline-offset-2 hover:underline"
          onclick={clearSeriesFilter}
        >Clear series filter</button>
      </div>
    {/if}
    {#if activeReadingHistoryIncludedTags.length > 0 || activeReadingHistoryExcludedTags.length > 0}
      <div
        data-reading-history-active-tag-bar
        class="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 px-3 py-2 text-xs text-surface-700-300"
      >
        <div class="flex min-w-0 flex-wrap items-center gap-2">
          <p class="shrink-0">
            Showing {filteredReadingHistory.length} {filteredReadingHistory.length === 1 ? "book" : "books"}
          </p>
          {#each activeReadingHistoryIncludedTags as includedTag (includedTag)}
            <button
              type="button"
              data-reading-history-included-tag-chip={includedTag}
              aria-label={`Remove included tag ${includedTag}`}
              class="focus-ring inline-flex min-h-8 items-center gap-1.5 rounded-full preset-tonal-primary px-3 py-1 text-xs font-medium transition-opacity hover:opacity-85"
              onclick={() => removeReadingHistoryIncludedTag(includedTag)}
            >
              <span class="text-reflow">{includedTag}</span>
              <X size={13} aria-hidden="true" />
            </button>
          {/each}
          {#each activeReadingHistoryExcludedTags as excludedTag (excludedTag)}
            <button
              type="button"
              data-reading-history-excluded-tag-chip={excludedTag}
              aria-label={`Remove excluded tag ${excludedTag}`}
              class="focus-ring inline-flex min-h-8 items-center gap-1.5 rounded-full preset-tonal-error px-3 py-1 text-xs font-medium transition-opacity hover:opacity-85"
              onclick={() => removeReadingHistoryExcludedTag(excludedTag)}
            >
              <span class="text-reflow">-{excludedTag}</span>
              <X size={13} aria-hidden="true" />
            </button>
          {/each}
        </div>
        <button
          type="button"
          data-clear-reading-history-tag
          class="focus-ring inline-flex min-h-8 shrink-0 items-center px-1.5 font-medium text-primary-700-300 hover:underline"
          onclick={clearReadingHistoryTagFilters}
        >{activeReadingHistoryIncludedTags.length + activeReadingHistoryExcludedTags.length > 1 ? "Clear tags" : "Clear tag"}</button>
      </div>
    {/if}
    <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
      <p class="text-xs text-surface-800-200">Showing {visibleReadingHistory.length} of {filteredReadingHistory.length} books</p>
      <div class="flex flex-wrap items-center gap-2">
        <ExportReferencesControl
          books={visibleReadingHistory}
          exportName={readingHistorySeriesFilter !== null
            ? `bookward-reading-history-${activeStartedSeriesEntry?.display_name ?? readingHistorySeriesFilter}`
            : activeReadingHistoryIncludedTags.length > 0 || activeReadingHistoryExcludedTags.length > 0
              ? `bookward-reading-history-${[...activeReadingHistoryIncludedTags, ...activeReadingHistoryExcludedTags.map((t) => `not-${t}`)].join("-")}`
              : "bookward-reading-history"}
          controlId="reading-history"
          loadedCount={visibleReadingHistory.length}
          totalCount={filteredReadingHistory.length}
          partial={visibleReadingHistory.length < filteredReadingHistory.length}
          scopeNoun="view"
          includeCopyBibliography={true}
          compact
          onSuccess={announceActionSuccess}
          onError={announceActionError}
        />
        <button
          bind:this={historySelectToggleButtonEl}
          type="button"
          data-history-select-toggle
          class={`btn btn-sm btn-reflow min-h-9 shrink-0 ${historySelectMode ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
          aria-pressed={historySelectMode}
          onclick={toggleHistorySelectMode}
        >
          <Check size={14} aria-hidden="true" /> {historySelectMode ? "Done selecting" : "Select"}
        </button>
      </div>
    </div>
    {#if visibleReadingHistory.length < filteredReadingHistory.length}
      <p
        data-reading-history-export-partial
        class="mb-3 text-xs text-surface-700-300"
      >
        Reference export covers the {visibleReadingHistory.length} currently loaded books ({filteredReadingHistory.length} total matching). Load more to include additional books.
      </p>
    {/if}
    {#if historyBulkUndoBanner}
      <div
        data-history-bulk-undo-banner
        role="group"
        aria-label="Bulk edit undo notification"
        class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-container preset-tonal-success px-4 py-3 text-sm"
      >
        <p class="min-w-0 flex-1 text-surface-950-50">{historyBulkUndoBanner.message}</p>
        <div class="flex shrink-0 items-center gap-2">
          <button
            type="button"
            data-history-bulk-undo-btn
            class="btn btn-sm min-h-9 preset-tonal-primary"
            disabled={historyBulkUndoPending}
            aria-busy={historyBulkUndoPending}
            onclick={() => void undoHistoryBulkEdit()}
          >
            {#if historyBulkUndoPending}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} aria-hidden="true" />{/if}
            Undo
          </button>
          <button
            type="button"
            data-history-bulk-undo-dismiss
            class="btn btn-icon btn-sm min-h-8 min-w-8 preset-tonal-surface"
            aria-label="Dismiss undo notification"
            onclick={dismissHistoryBulkUndoBanner}
          >
            <X size={15} aria-hidden="true" />
          </button>
        </div>
      </div>
    {/if}
    {#if historySelectMode}
      <section
        bind:this={historyBulkBarEl}
        data-history-bulk-bar
        aria-label="Reading history bulk actions"
        class="mb-4 flex flex-col gap-3 rounded-container preset-tonal-secondary p-4"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-2">
            <span class="badge preset-filled-secondary-500 tabular-nums" data-history-selected-count>
              {selectedHistoryCount} selected
            </span>
            <button
              bind:this={historyBulkSelectAllButtonEl}
              type="button"
              data-history-select-all
              class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
              disabled={historyBulkPending || visibleReadingHistory.length === 0}
              onclick={() => selectVisibleHistoryBooks(visibleReadingHistory)}
            >
              Select all visible
            </button>
            {#if selectedHistoryCount > 0}
              <button
                bind:this={historyBulkClearButtonEl}
                type="button"
                data-history-clear-selection
                class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                disabled={historyBulkPending}
                onclick={() => clearHistorySelection()}
              >
                Clear selection
              </button>
            {/if}
          </div>
          <button
            bind:this={historyBulkDoneButtonEl}
            type="button"
            data-history-select-done
            class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
            disabled={historyBulkPending}
            onclick={() => exitHistorySelectMode({ restoreFocus: true })}
          >
            Done
          </button>
        </div>
        <div class="flex flex-wrap items-end gap-2.5">
          <form
            class="flex min-w-[min(100%,17rem)] flex-1 flex-wrap items-end gap-2 sm:flex-nowrap"
            onsubmit={(event) => {
              event.preventDefault();
              submitHistoryBulkAddTags();
            }}
          >
            <label class="block min-w-0 flex-1 text-xs font-medium text-surface-800-200">
              <span>Add tags (comma-separated)</span>
              <input
                type="text"
                data-history-bulk-add-input
                list="reading-history-tag-suggestions"
                class="input mt-1 min-h-10 w-full preset-tonal-surface"
                placeholder="e.g. technical, reference"
                bind:value={historyBulkTagInput}
                disabled={historyBulkPending}
              />
            </label>
            <button
              type="submit"
              data-history-bulk-add-btn
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-filled-primary-500"
              disabled={historyBulkPending || selectedHistoryCount === 0}
              aria-busy={historyBulkPending}
            >
              {#if historyBulkPending}<RefreshCw size={14} class="animate-spin" />{:else}<Tag size={14} aria-hidden="true" />{/if}
              Add tags
            </button>
          </form>
          {#if selectedHistoryTags.length > 0}
            <div class="flex flex-wrap items-end gap-2">
              <label class="block min-w-[10rem] text-xs font-medium text-surface-800-200">
                <span>Remove tag</span>
                <select
                  data-history-bulk-remove-select
                  class="select mt-1 min-h-10 w-full preset-tonal-surface"
                  bind:value={historyBulkRemoveTag}
                  disabled={historyBulkPending}
                >
                  <option value="">Choose tag…</option>
                  {#each selectedHistoryTags as tag (tag)}
                    <option value={tag}>{tag}</option>
                  {/each}
                </select>
              </label>
              <button
                type="button"
                data-history-bulk-remove-tag-btn
                class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                disabled={historyBulkPending || !historyBulkRemoveTag}
                onclick={submitHistoryBulkRemoveTag}
              >
                Remove tag
              </button>
            </div>
          {/if}
          <form
            class="flex min-w-[min(100%,17rem)] flex-1 flex-wrap items-end gap-2 sm:flex-nowrap"
            onsubmit={(event) => {
              event.preventDefault();
              submitHistoryBulkOriginalLanguage();
            }}
          >
            <label class="block min-w-0 flex-1 text-xs font-medium text-surface-800-200">
              <span>Original language</span>
              <input
                type="text"
                data-history-bulk-language-input
                list="reading-history-languages"
                maxlength={MAX_ORIGINAL_LANGUAGE_LENGTH}
                class="input mt-1 min-h-10 w-full preset-tonal-surface"
                placeholder="e.g. Japanese"
                bind:value={historyBulkOriginalLanguage}
                disabled={historyBulkPending}
              />
            </label>
            <button
              type="submit"
              data-history-bulk-language-btn
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
              disabled={historyBulkPending || selectedHistoryCount === 0}
              aria-busy={historyBulkPending}
            >
              Set language
            </button>
          </form>
          <form
            class="flex min-w-[min(100%,17rem)] flex-1 flex-wrap items-end gap-2 sm:flex-nowrap"
            onsubmit={(event) => {
              event.preventDefault();
              submitHistoryBulkCountry();
            }}
          >
            <label class="block min-w-0 flex-1 text-xs font-medium text-surface-800-200">
              <span>Country</span>
              <input
                type="text"
                data-history-bulk-country-input
                list="reading-history-countries"
                maxlength={MAX_COUNTRY_LENGTH}
                class="input mt-1 min-h-10 w-full preset-tonal-surface"
                placeholder="e.g. Japan"
                bind:value={historyBulkCountry}
                disabled={historyBulkPending}
              />
            </label>
            <button
              type="submit"
              data-history-bulk-country-btn
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
              disabled={historyBulkPending || selectedHistoryCount === 0}
              aria-busy={historyBulkPending}
            >
              Set country
            </button>
          </form>
          <form
            data-history-bulk-shelf-form
            class="basis-full space-y-1.5 border-t border-surface-200-800/70 pt-2.5"
            onsubmit={(event) => {
              event.preventDefault();
              submitHistoryBulkShelfLocation();
            }}
          >
            <div class="flex flex-wrap items-end gap-2">
              <label class="block min-w-[min(100%,16rem)] flex-1 text-xs font-medium text-surface-800-200">
                <span>Move to shelf</span>
                <input
                  type="text"
                  data-history-bulk-shelf-input
                  list="reading-history-shelf-locations"
                  maxlength={MAX_SHELF_LOCATION_LENGTH}
                  class="input mt-1 min-h-10 w-full preset-tonal-surface"
                  placeholder="Living Room > Bookcase B > Shelf 1"
                  bind:value={historyBulkShelfLocation}
                  disabled={historyBulkPending}
                />
              </label>
              <button
                type="submit"
                data-history-bulk-shelf-btn
                class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-filled-primary-500"
                disabled={historyBulkPending || selectedHistoryCount === 0}
                aria-busy={historyBulkPending}
              >
                Apply move
              </button>
              <button
                type="button"
                data-history-bulk-shelf-clear-btn
                class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                disabled={historyBulkPending || selectedHistoryCount === 0}
                onclick={submitHistoryBulkClearShelfLocation}
              >
                Clear shelf
              </button>
            </div>
            {#if historyBulkShelfQuickChips.length > 0}
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="text-[11px] text-surface-700-300">Quick pick:</span>
                {#each historyBulkShelfQuickChips as chip (chip)}
                  <button
                    type="button"
                    data-history-bulk-shelf-chip={chip}
                    class="badge preset-tonal-surface cursor-pointer text-[11px] hover:preset-tonal-primary"
                    disabled={historyBulkPending}
                    onclick={() => {
                      historyBulkShelfLocation = chip;
                    }}
                  >
                    {chip}
                  </button>
                {/each}
              </div>
            {/if}
          </form>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              data-history-bulk-favorite-btn
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-primary"
              disabled={historyBulkPending || selectedHistoryCount === 0}
              aria-busy={historyBulkPending}
              onclick={() => void applyHistoryBulkEdit({ isFavorite: true })}
            >
              <Heart size={14} aria-hidden="true" />
              <span>Mark favorite</span>
            </button>
            <button
              type="button"
              data-history-bulk-unfavorite-btn
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
              disabled={historyBulkPending || selectedHistoryCount === 0}
              aria-busy={historyBulkPending}
              onclick={() => void applyHistoryBulkEdit({ isFavorite: false })}
            >
              Remove favorite
            </button>
            <button
              type="button"
              data-history-bulk-exclude-btn
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-warning"
              disabled={historyBulkPending || selectedHistoryCount === 0}
              aria-busy={historyBulkPending}
              onclick={() => void applyHistoryBulkEdit({ excludeFromRecommendations: true })}
            >
              Exclude from recs
            </button>
            <button
              type="button"
              data-history-bulk-include-btn
              class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
              disabled={historyBulkPending || selectedHistoryCount === 0}
              aria-busy={historyBulkPending}
              onclick={() => void applyHistoryBulkEdit({ excludeFromRecommendations: false })}
            >
              Include in recs
            </button>
          </div>
        </div>
        {#if historyBulkError}
          <p class="text-xs font-medium text-error-700-300" role="alert" data-history-bulk-error>
            {historyBulkError}
          </p>
        {/if}
      </section>
    {/if}
    <div class="grid min-w-0 gap-3 sm:gap-4 lg:grid-cols-2">
      {#each visibleReadingHistory as item (item.id)}
        {const contributors = $derived(formatReadContributors(item.author, item.additional_authors))}
        {const savedReview = $derived(item.review ?? "")}
        {const reviewDraft = $derived(readReviewDrafts[item.id] ?? savedReview)}
        {const reviewPending = $derived(pendingReadReviewIds.has(item.id))}
        {const reviewUnchanged = $derived(normalizeReadReview(reviewDraft) === savedReview)}
        {const savedReadCwNote = $derived(normalizeContentWarningsNote(item.content_warnings) ?? "")}
        {const readCwDraft = $derived(Object.prototype.hasOwnProperty.call(readContentWarningsDrafts, item.id) ? readContentWarningsDrafts[item.id] : savedReadCwNote)}
        {const readCwPending = $derived(pendingReadContentWarningsIds.has(item.id))}
        {const readCwUnchanged = $derived((normalizeContentWarningsNote(readCwDraft) ?? "") === savedReadCwNote)}
        {const excluded = $derived(Boolean(item.exclude_from_recommendations))}
        {const excludePending = $derived(pendingExclusionIds.has(item.id))}
        {const isFavorite = $derived(Boolean(item.is_favorite))}
        {const favoritePending = $derived(pendingFavoriteIds.has(item.id))}
        {const readTags = $derived(item.tags ?? [])}
        {const readTagsEditorOpen = $derived(openReadTagsIds.has(item.id))}
        {const readTagInputValue = $derived(readTagInputs[item.id] ?? "")}
        {const readTagsPending = $derived(pendingReadTagsIds.has(item.id))}
        {const readTagError = $derived(readTagErrors[item.id])}
        {const itemCompletions = $derived(getItemCompletions(item))}
        {const readHistoryOpen = $derived(openReadHistoryIds.has(item.id))}
        {const itemQuotes = $derived(getItemQuotes(item))}
        {const itemQuoteCount = $derived(getItemQuoteCount(item))}
        {const bookQuotesOpen = $derived(openBookQuotesIds.has(item.id))}
        {const quotePending = $derived(pendingQuoteReadIds.has(item.id))}
        {const newQuoteFormOpen = $derived(openNewQuoteIds.has(item.id))}
        {const newQuoteDraft = $derived(newQuoteDrafts[item.id])}
        {const editingQuote = $derived(editingQuoteByReadId[item.id])}
        {const newReadthroughOpen = $derived(openNewReadthroughIds.has(item.id))}
        {const newReadthroughDraft = $derived(newReadthroughDrafts[item.id] ?? { read_at: "", rating: null, review: "" })}
        {const editingCompletion = $derived(editingCompletionByReadId[item.id])}
        {const completionPending = $derived(pendingCompletionReadIds.has(item.id))}
        {const readOwned = $derived(Boolean(item.owned))}
        {const readFormat = $derived(normalizeBookFormat(item.book_format) ?? "")}
        {const readMetaPending = $derived(pendingReadMetadataIds.has(item.id))}
        {const readMetaError = $derived(readMetadataErrors[item.id] ?? "")}
        <article data-read-card={item.id} class="relative isolate card group grid h-full min-w-0 grid-cols-1 overflow-hidden bg-surface-50-950/60 shadow-lg shadow-primary-500/5 sm:grid-cols-[10rem_minmax(0,1fr)]">
          <BookCoverTrigger
            title={item.title}
            hasCover={Boolean(item.cover_url)}
            expanded={detailsReadId === item.id}
            class="sm:min-h-60 sm:self-stretch"
            onclick={() => openReadDetails(item.id)}
          >
            {#if item.cover_url}
              <img
                src={item.cover_url}
                alt=""
                width="160"
                height="240"
                loading="lazy"
                decoding="async"
                data-read-cover-img={item.id}
                class="absolute inset-0 h-full w-full object-cover"
                onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)}
              />
            {/if}
          </BookCoverTrigger>
          <div class="z-10 flex min-w-0 flex-col gap-2 p-3 sm:z-auto sm:gap-2.5 sm:p-4">
            <div class="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-surface-700-300">
              {#if historySelectMode}
              <label class="grid size-9 shrink-0 cursor-pointer place-items-center rounded-lg preset-filled-surface-50-950 shadow-sm" title={`Select ${item.title}`}>
                <input
                  class="checkbox size-6 accent-secondary-500"
                  type="checkbox"
                  data-history-select-checkbox={item.id}
                  checked={selectedHistoryIds.has(item.id)}
                  onchange={() => toggleHistoryBook(item.id)}
                  aria-label={`Select ${item.title}`}
                />
              </label>
              {/if}
              <span class="badge badge-sm preset-tonal-success tabular-nums" data-read-count-badge={item.id}>{itemCompletions.length > 1 ? `Read ${itemCompletions.length}×` : "Read"}</span>
              {#if isFavorite}
                <span
                  class="badge badge-sm preset-tonal-primary inline-flex items-center gap-1"
                  data-favorite-read-badge={item.id}
                >
                  <Heart size={11} class="fill-current" aria-hidden="true" />
                  <span>Favorite</span>
                </span>
              {/if}
              {#if excluded}
                <span
                  class="badge badge-sm border border-warning-500/40 preset-tonal-warning"
                  data-excluded-recs-badge={item.id}
                >Excluded from recs</span>
              {/if}
              {#if item.series_label}
                <span class="badge badge-sm preset-tonal-surface tabular-nums" data-read-series-badge={item.id}>{item.series_label}</span>
              {/if}
              {#if item.rating !== null && item.rating > 0}
                <StarRatingBadge rating={item.rating} />
              {:else}
                <span class="badge badge-sm preset-tonal-surface">Unrated</span>
              {/if}
              {#if item.read_at}<span>{formatHistoryDate(item.read_at)}</span>{/if}
            </div>
            <div class="min-w-0">
              <h2 class="text-reflow line-clamp-2 text-xl font-semibold tracking-tight text-surface-950-50">{item.title}</h2>
              {#if onOpenAuthorModal && (item.author || contributors)}
                <p class="mt-1 text-sm text-surface-700-300">
                  <button
                    type="button"
                    data-history-author-trigger={item.id}
                    class="focus-ring inline-flex min-h-8 max-w-full cursor-pointer items-center gap-1 rounded-sm text-left text-sm text-surface-700-300 transition-colors hover:text-primary-700-300"
                    aria-label={`View backlist for ${item.author || contributors}`}
                    title={`View all books by ${item.author || contributors}`}
                    onclick={(event) =>
                      onOpenAuthorModal?.(
                        item.author || contributors,
                        event.currentTarget,
                      )}
                  >
                    <span class="text-reflow">{contributors}</span>
                  </button>
                </p>
              {:else}
                <p class="text-reflow mt-1 text-sm text-surface-700-300">{contributors}</p>
              {/if}
            </div>
              <p class="text-xs text-surface-700-300">Bookward score <span class="font-semibold text-surface-950-50">{item.algorithm_score === null ? isReadingHistoryItemScorePending(item) ? "Calculating…" : "Unavailable" : `${item.algorithm_score.toFixed(1)} / 100`}</span></p>
          {#if normalizeContentWarningsNote(item.content_warnings)}
            {const savedReadCw = $derived(normalizeContentWarningsNote(item.content_warnings))}
            <details
              data-read-content-warning-badge={item.id}
              class="group/rcw rounded-container bg-warning-500/10 px-3 py-1.5 text-xs text-surface-900-100"
            >
              <summary
                class="focus-ring flex min-h-8 cursor-pointer list-none items-center gap-2 font-medium text-warning-800-200 [&::-webkit-details-marker]:hidden"
              >
                <TriangleAlert size={14} class="shrink-0" aria-hidden="true" />
                <span>Content note</span>
                <ChevronDown
                  size={14}
                  class="ml-auto shrink-0 transition group-open/rcw:rotate-180"
                  aria-hidden="true"
                />
              </summary>
              <p class="mt-2 whitespace-pre-wrap border-t border-warning-500/25 pt-2 text-reflow text-xs leading-5 text-surface-900-100">
                {savedReadCw}
              </p>
            </details>
          {/if}
            {#if savedReview}
              <p class="line-clamp-2 text-sm leading-6 text-surface-800-200">{savedReview}</p>
            {/if}
            <div class="mt-auto flex flex-wrap items-center gap-2 pt-1">
              <button
                type="button"
                data-favorite-read-toggle={item.id}
                class={`btn btn-sm btn-reflow min-h-10 ${isFavorite ? "preset-tonal-primary" : "preset-tonal-surface"}`}
                aria-pressed={isFavorite}
                aria-label={isFavorite ? `Remove ${item.title} from favorites` : `Mark ${item.title} as favorite`}
                disabled={favoritePending}
                aria-busy={favoritePending}
                onclick={() => void toggleReadFavorite(item)}
              >
                <Heart size={14} class={isFavorite ? "fill-current" : ""} aria-hidden="true" />
                <span>{isFavorite ? "Favorited" : "Favorite"}</span>
              </button>
              <button
                type="button"
                data-card-action="details"
                class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                aria-label={`Details for ${item.title}`}
                aria-haspopup="dialog"
                onclick={() => openReadDetails(item.id)}
              ><SlidersHorizontal size={15} aria-hidden="true" /> Details</button>
                {#if onFindSimilar}
                  <button
                    type="button"
                    data-find-similar-read={item.id}
                    class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                    aria-label={`Find similar books to ${item.title} by ${contributors}`}
                    onclick={() =>
                      onFindSimilar({
                        id: item.id,
                        title: item.title,
                        author: item.author,
                      })}
                  >
                    <Sparkles size={14} aria-hidden="true" />
                    <span>Find similar</span>
                  </button>
                {/if}
              {#if onRequestRemoveRead}
                <button
                  type="button"
                  data-remove-read-trigger={`history-${item.id}`}
                  class="btn btn-sm min-h-10 preset-tonal-surface"
                  aria-label={`Remove from read: ${item.title} by ${contributors}`}
                  onclick={(event) =>
                    onRequestRemoveRead({
                      item: {
                        id: item.id,
                        title: item.title,
                        author: contributors,
                        source: item.source,
                      },
                      surface: "history",
                      listIds: visibleReadingHistory.map((entry) => entry.id),
                      opener: event.currentTarget,
                      modalComponent: RemoveReadModal,
                    })}
                >
                  Remove
                </button>
              {/if}
            </div>
            {#if detailsReadId === item.id && BookDetailsModalComponent}
              {const BookDetailsModal = $derived(BookDetailsModalComponent)}
              <BookDetailsModal
                bookId={item.id}
                title={item.title}
                author={contributors}
                opener={detailsReadOpener}
                notice={detailsNotice}
                onClose={closeReadDetails}
              >
                {#snippet traitMixer()}
                  {#if onApplyTraitMixer}
                    <BookTraitMixer
                      bookId={item.id}
                      book={item}
                      targetView="discover"
                      onApply={(selection) =>
                        leaveReadDetails(() => onApplyTraitMixer(item, selection))}
                    />
                  {/if}
                {/snippet}
            <StarRating
              value={item.rating}
              label={`Rating for ${item.title}`}
              busy={pendingRatingIds.has(item.id)}
              groupKey={`history-${item.id}`}
              onchange={(nextRating, trigger, clearedViaButton) =>
                void ratingSession.controller.update(item, nextRating, "history", trigger, clearedViaButton)}
            />
              {#if item.narrator || item.translator}
                <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300" data-read-contributor-credits={item.id}>
                  {#each [["narrator", "Narrated by", item.narrator], ["translator", "Translated by", item.translator]] as const as [role, label, credit] (role)}
                    {#each credit ? splitContributorCredit(credit) : [] as name (name)}
                      {#if onOpenContributorModal}
                        <button
                          type="button"
                          data-contributor-chip={role}
                          class="focus-ring inline-flex min-h-8 max-w-full cursor-pointer items-center gap-1 rounded-full border border-surface-300-700/60 bg-surface-500/10 px-2.5 py-0.5 text-left text-xs text-surface-800-200 transition-colors hover:border-primary-500/50 hover:text-primary-700-300"
                          aria-label={`View ${role} profile for ${name}`}
                          title={`View ${role} profile for ${name}`}
                          onclick={(event) => onOpenContributorModal?.(role, name, event.currentTarget)}
                        ><span class="text-reflow">{label} {name}</span></button>
                      {:else}
                        <span class="text-reflow">{label} {name}</span>
                      {/if}
                    {/each}
                  {/each}
                </div>
              {/if}
              {#if item.publisher || item.imprint}
                <p class="text-reflow mt-0.5 text-xs text-surface-700-300" data-read-publisher-imprint={item.id}>
                  {#if item.publisher}<span>{item.publisher}</span>{/if}{#if item.publisher && item.imprint}<span aria-hidden="true"> · </span>{/if}{#if item.imprint}<span>{item.imprint}</span>{/if}
                </p>
              {/if}
              {#if item.original_language || item.country}
                <p class="text-reflow mt-0.5 text-xs text-surface-700-300" data-read-world-origin={item.id}>
                  {#if item.original_language}<span>{item.original_language}</span>{/if}{#if item.original_language && item.country}<span aria-hidden="true"> · </span>{/if}{#if item.country}<span>{item.country}</span>{/if}
                </p>
              {/if}
              {#if normalizeSettingFacets(item.setting_places).length > 0 || normalizeSettingFacets(item.setting_periods).length > 0}
                {const readSettingPlaces = $derived(normalizeSettingFacets(item.setting_places))}
                {const readSettingPeriods = $derived(normalizeSettingFacets(item.setting_periods))}
                <div
                  class="mt-1.5 flex flex-wrap items-center gap-1"
                  data-read-setting-facets={item.id}
                >
                  {#each readSettingPlaces as place (place)}
                    {const placeActive =
                      $derived(readingHistorySettingPlaceFilter.toLowerCase() ===
                      place.toLowerCase())}
                    <button
                      type="button"
                      data-read-setting-place-badge={item.id}
                      aria-pressed={placeActive}
                      title="Open Library narrative setting (read-only)"
                      class={`badge badge-sm border text-xs transition ${
                        placeActive
                          ? "preset-filled-secondary-500"
                          : "border-secondary-500/30 preset-tonal-secondary hover:border-secondary-500/60"
                      }`}
                      onclick={() => leaveReadDetails(() => toggleSettingPlaceFilter(place))}
                    >
                      {place}
                    </button>
                  {/each}
                  {#each readSettingPeriods as period (period)}
                    {const periodActive =
                      $derived(readingHistorySettingPeriodFilter.toLowerCase() ===
                      period.toLowerCase())}
                    <button
                      type="button"
                      data-read-setting-period-badge={item.id}
                      aria-pressed={periodActive}
                      title="Open Library historical period (read-only)"
                      class={`badge badge-sm border text-xs transition ${
                        periodActive
                          ? "preset-filled-secondary-500"
                          : "border-tertiary-500/30 preset-tonal-tertiary hover:border-tertiary-500/60"
                      }`}
                      onclick={() => leaveReadDetails(() => toggleSettingPeriodFilter(period))}
                    >
                      {period}
                    </button>
                  {/each}
                </div>
              {/if}
            <div data-reading-details={item.id}>
              <dl class="grid gap-2 text-xs">
                <div class="flex justify-between gap-3"><dt class="text-surface-700-300">Imported from</dt><dd class="text-right text-surface-800-200">{readingSourceLabel(item.source)}</dd></div>
                {#if item.isbn && item.isbn.trim()}
                  <div class="flex justify-between gap-3"><dt class="text-surface-700-300">ISBN</dt><dd class="min-w-0 text-reflow text-right font-mono text-surface-800-200">{item.isbn.trim()}</dd></div>
                {/if}
                <div class="flex justify-between gap-3"><dt class="text-surface-700-300">Read date</dt><dd class="text-right text-surface-800-200">{formatHistoryDate(item.read_at)}</dd></div>
                <div class="flex justify-between gap-3"><dt class="text-surface-700-300">Added to Bookward</dt><dd class="text-right text-surface-800-200">{formatHistoryDate(item.created_at)}</dd></div>
              </dl>
              {#if externalLinkTemplates.length > 0}
                <div class="mt-3 flex flex-wrap items-center gap-2">
                  <ExternalLookupControl
                    book={{
                      title: item.title,
                      author: item.author,
                      isbn: item.isbn,
                    }}
                    templates={externalLinkTemplates}
                    controlId={`history-${item.id}`}
                    onManageLinks={onManageExternalLinks && (() => leaveReadDetails(() => onManageExternalLinks()))}
                    compact
                  />
                </div>
              {/if}
              <form
                novalidate
                data-read-review-field={item.id}
                class="mt-3 border-t border-surface-300-700/40 pt-3"
                onsubmit={(event) => {
                  event.preventDefault();
                  void saveReadHistoryReview(item);
                }}
              >
                <FormField
                  id={`read-review-${item.id}`}
                  label="Personal review"
                  class="grid gap-2"
                  labelClass="text-xs font-semibold text-surface-950-50"
                  error={readReviewErrors[item.id]}
                  errorRole="alert"
                  errorClass="text-xs font-medium leading-4 text-error-700-300"
                >
                  {#snippet children(field)}
                    <textarea
                      {...field}
                      rows="3"
                      maxlength={MAX_READ_REVIEW_LENGTH}
                      placeholder="Add a private note or review…"
                      value={reviewDraft}
                      readonly={reviewPending}
                      aria-busy={reviewPending}
                      oninput={(event) => {
                        if (reviewPending) return;
                        reviewSession.setDraft(
                          activeCacheKey,
                          item.id,
                          (event.currentTarget as HTMLTextAreaElement).value,
                        );
                        reviewSession.clearError(activeCacheKey, item.id);
                      }}
                      class="textarea w-full resize-y rounded-lg px-2.5 py-2 text-xs leading-5 preset-tonal-surface"
                    ></textarea>
                  {/snippet}
                </FormField>
                <div class="mt-2 flex flex-wrap items-center gap-1.5">
                  <button
                    type="submit"
                    class="btn btn-xs btn-reflow min-h-9 preset-tonal-secondary"
                    aria-label={`Save personal review for ${item.title}`}
                    data-save-read-review={item.id}
                    disabled={reviewUnchanged && !reviewPending}
                    aria-disabled={reviewPending}
                    aria-busy={reviewPending}
                  >Save review</button>
                  <button
                    type="button"
                    class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                    aria-label={`Clear personal review for ${item.title}`}
                    data-clear-read-review={item.id}
                    disabled={!savedReview && !reviewDraft && !reviewPending}
                    aria-disabled={reviewPending}
                    aria-busy={reviewPending}
                    onclick={(event) => {
                      if (reviewPending) {
                        event.preventDefault();
                        return;
                      }
                      void saveReadHistoryReview(item, "");
                    }}
                  >Clear</button>
                </div>
              </form>
              <form
                novalidate
                data-read-content-warnings-field={item.id}
                class="mt-3 border-t border-surface-300-700/40 pt-3"
                onsubmit={(event) => {
                  event.preventDefault();
                  void saveReadHistoryContentWarnings(item);
                }}
              >
                <FormField
                  id={`read-content-warnings-${item.id}`}
                  label="Content warning note"
                  class="grid gap-2"
                  labelClass="text-xs font-semibold text-surface-950-50"
                  error={readContentWarningsErrors[item.id]}
                  errorRole="alert"
                  errorClass="text-xs font-medium leading-4 text-error-700-300"
                >
                  {#snippet children(field)}
                    <textarea
                      {...field}
                      rows="2"
                      maxlength={MAX_CONTENT_WARNINGS_NOTE_LENGTH}
                      placeholder="Add sensitive themes to remember for rereads or backups…"
                      value={readCwDraft}
                      readonly={readCwPending}
                      aria-busy={readCwPending}
                      oninput={(event) => {
                        if (readCwPending) return;
                        readContentWarningsDrafts = {
                          ...readContentWarningsDrafts,
                          [item.id]: (event.currentTarget as HTMLTextAreaElement).value,
                        };
                        if (Object.prototype.hasOwnProperty.call(readContentWarningsErrors, item.id)) {
                          const nextErrors = { ...readContentWarningsErrors };
                          delete nextErrors[item.id];
                          readContentWarningsErrors = nextErrors;
                        }
                      }}
                      class="textarea w-full resize-y rounded-lg px-2.5 py-2 text-xs leading-5 preset-tonal-surface"
                    ></textarea>
                  {/snippet}
                </FormField>
                <div class="mt-2 flex flex-wrap items-center gap-1.5">
                  <button
                    type="submit"
                    class="btn btn-xs btn-reflow min-h-9 preset-tonal-warning"
                    aria-label={`Save content warning note for ${item.title}`}
                    data-save-read-content-warnings={item.id}
                    disabled={readCwUnchanged && !readCwPending}
                    aria-disabled={readCwPending}
                    aria-busy={readCwPending}
                  >Save content note</button>
                  <button
                    type="button"
                    class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                    aria-label={`Clear content warning note for ${item.title}`}
                    data-clear-read-content-warnings={item.id}
                    disabled={!savedReadCwNote && !readCwDraft && !readCwPending}
                    aria-disabled={readCwPending}
                    aria-busy={readCwPending}
                    onclick={(event) => {
                      if (readCwPending) {
                        event.preventDefault();
                        return;
                      }
                      void saveReadHistoryContentWarnings(item, "");
                    }}
                  >Clear</button>
                </div>
              </form>
              <div class="mt-3 border-t border-surface-300-700/40 pt-3 text-xs leading-5">
                {#if item.algorithm_score !== null}
                  <p class="font-semibold text-surface-950-50">Current profile score: {item.algorithm_score.toFixed(1)} / 100</p>
                  <p class="mt-1 text-surface-700-300">This relative score compares the book with your other rated reads, excluding this title to avoid a self-match. It is not a probability or star rating.</p>
                  {#if item.algorithm_explanation.length}
                    <ul class="mt-2 list-disc space-y-1 pl-4 text-surface-700-300">
                      {#each item.algorithm_explanation as reason (reason)}<li>{reason}</li>{/each}
                    </ul>
                  {:else}
                    <p class="mt-2 text-surface-700-300">There are not yet other rated reads to compare with this title.</p>
                  {/if}
                {:else}
                  <p class="text-surface-700-300">Bookward could not calculate a current profile score. Try again later.</p>
                {/if}
                {#if item.rank_score !== null}
                  <p class="mt-3 border-t border-surface-300-700/40 pt-3 font-semibold text-surface-950-50">Score when Bookward last recommended it: {item.rank_score.toFixed(1)} / 100</p>
                {:else}
                  <p class="mt-3 border-t border-surface-300-700/40 pt-3 text-surface-700-300">Bookward had not previously recommended this title.</p>
                {/if}
              </div>
            </div>
                <div class="flex flex-col gap-3 border-t border-surface-300-700/40 pt-4">
            <div data-read-tags-section={item.id} class="pb-1">
              <div class="flex flex-wrap items-center gap-1.5">
                {#each readTags as tag (tag)}
                  <span
                    data-read-tag-chip={tag}
                    class="inline-flex items-center gap-1 rounded-container bg-surface-500/10 px-2 py-0.5 text-xs font-medium text-surface-900-100"
                  >
                    <Tag size={11} class="shrink-0 text-surface-700-300" aria-hidden="true" />
                    <span>{tag}</span>
                    <button
                      type="button"
                      data-remove-read-tag={`${item.id}:${tag}`}
                      aria-label={`Remove ${tag} tag from ${item.title}`}
                      disabled={readTagsPending}
                      class="focus-ring -mr-0.5 inline-flex size-6 items-center justify-center rounded text-surface-700-300 transition-colors hover:text-surface-950-50 disabled:opacity-50"
                      onclick={() => void handleRemoveReadTag(item, tag)}
                    >
                      <X size={12} aria-hidden="true" />
                    </button>
                  </span>
                {/each}
                {#if !readTagsEditorOpen && readTags.length < MAX_PERSONAL_TAGS}
                  <button
                    type="button"
                    data-add-read-tag={item.id}
                    disabled={readTagsPending}
                    class="focus-ring inline-flex min-h-7 items-center gap-1 rounded-lg border border-dashed border-surface-400-600 px-2 py-0.5 text-xs font-medium text-surface-700-300 transition-colors hover:border-primary-500 hover:text-surface-950-50 disabled:opacity-50"
                    aria-label={`Add tag to ${item.title}`}
                    onclick={() => void openReadTagsEditor(item)}
                  >
                    <Plus size={12} aria-hidden="true" />
                    <span>Add tag</span>
                  </button>
                {/if}
              </div>
              {#if readTagsEditorOpen}
                <form
                  novalidate
                  data-read-tags-form={item.id}
                  class="mt-2 rounded-container bg-surface-500/10 p-2.5"
                  onsubmit={(event) => {
                    event.preventDefault();
                    void submitReadTagAdd(item);
                  }}
                >
                  <FormField
                    id={`read-tag-input-${item.id}`}
                    label={`Add a personal tag for ${item.title}`}
                    labelClass="sr-only"
                    class="grid gap-1"
                    error={readTagError}
                    errorRole="alert"
                    errorClass="text-xs font-medium leading-4 text-error-700-300"
                  >
                    {#snippet children(field)}
                      <input
                        {...field}
                        type="text"
                        list="reading-history-tag-suggestions"
                        maxlength={MAX_PERSONAL_TAG_LENGTH}
                        placeholder="Add a tag…"
                        value={readTagInputValue}
                        readonly={readTagsPending}
                        aria-busy={readTagsPending}
                        onkeydown={(event) => {
                          if (event.key === "Escape" && !readTagsPending) {
                            event.preventDefault();
                            void closeReadTagsEditor(item.id);
                          }
                        }}
                        oninput={(event) => {
                          if (readTagsPending) return;
                          readTagInputs = {
                            ...readTagInputs,
                            [item.id]: (event.currentTarget as HTMLInputElement).value,
                          };
                          clearReadTagError(item.id);
                        }}
                        class="input min-h-9 w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
                      />
                    {/snippet}
                  </FormField>
                  <div class="mt-2 flex flex-wrap items-center justify-end gap-1.5">
                    <button
                      type="button"
                      class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                      data-cancel-read-tag={item.id}
                      disabled={readTagsPending}
                      onclick={() => void closeReadTagsEditor(item.id)}
                    >Cancel</button>
                    <button
                      type="submit"
                      class="btn btn-xs btn-reflow min-h-8 preset-filled-primary-500"
                      data-save-read-tag={item.id}
                      disabled={readTagsPending}
                      aria-busy={readTagsPending}
                    >Save</button>
                  </div>
                </form>
              {:else if readTagError}
                <p role="alert" class="mt-1 text-xs font-medium leading-4 text-error-700-300">{readTagError}</p>
              {/if}
            </div>
            <BookReviewDimensionsControls
              itemId={item.id}
              bookTitle={item.title}
              reviewDimensions={item.review_dimensions ?? {}}
              pending={readMetaPending}
              onSave={(input) => persistReadOwnedAndFormat(item, input)}
            />
            <CustomListPicker
              target={{ kind: "read", id: item.id, title: item.title }}
              lists={effectiveCustomLists}
              {profileHeaders}
              onListsChanged={refreshHistoryCustomLists}
              onOpenList={(id) => {
                leaveReadDetails(() => {
                  selectedHistoryListId = id;
                  historyListsPanelOpen = true;
                  void refreshHistoryCustomLists();
                });
              }}
            />
            <BookRelationshipsControl
              target={{ kind: "read", id: item.id, title: item.title, author: item.author }}
              relationships={effectiveBookRelationships}
              {profileHeaders}
              onRelationshipsChanged={refreshHistoryBookRelationships}
              onNavigateToBook={(book) => leaveReadDetails(() => handleNavigateToLinkedBook(book))}
            />
            <BookCompanionLinksControl
              itemId={item.id}
              scope="history"
              bookTitle={item.title}
              links={item.companion_links ?? []}
              {profileHeaders}
              onLinksChange={(nextLinks) =>
                markCachedReadingHistoryMetadata(cacheKey, item.id, {
                  companion_links: nextLinks,
                })}
            />
            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                data-read-owned-toggle={item.id}
                aria-pressed={readOwned}
                aria-busy={readMetaPending}
                disabled={readMetaPending}
                aria-label={readOwned
                  ? `Owned · Mark ${item.title} as not owned`
                  : `Mark ${item.title} as owned`}
                class={`btn btn-xs btn-reflow min-h-9 ${
                  readOwned
                    ? "preset-tonal-primary"
                    : "preset-tonal-surface"
                }`}
                onclick={() => void persistReadOwnedAndFormat(item, { owned: !readOwned })}
              >
                {readOwned ? "Owned" : "Not owned"}
              </button>
              <select
                data-read-format-select={item.id}
                aria-label={`Reading format for ${item.title}`}
                disabled={readMetaPending}
                value={readFormat}
                onchange={(event) => {
                  const nextVal = (event.currentTarget as HTMLSelectElement).value;
                  void persistReadOwnedAndFormat(item, {
                    book_format: normalizeBookFormat(nextVal),
                  });
                }}
                class="select min-h-9 flex-1 basis-28 rounded-lg px-2 py-1 text-xs preset-tonal-surface"
              >
                <option value="">Format…</option>
                {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                  <option value={opt.value}>{opt.label}</option>
                {/each}
              </select>
              <BookLoanControls
                itemId={item.id}
                scope="history"
                bookTitle={item.title}
                owned={readOwned}
                activeLoan={item.active_loan ?? null}
                pending={pendingReadLoanIds.has(item.id)}
                error={readLoanErrors[item.id] ?? ""}
                onSave={(input) => persistReadLoan(item, input)}
                onReturn={() => returnReadLoan(item)}
                onCheckoutHold={(input) => checkoutReadHold(item, input)}
              />
              <BookShelfAcquisitionControls
                itemId={item.id}
                scope="history"
                bookTitle={item.title}
                shelfLocation={item.shelf_location ?? null}
                acquisitionSource={item.acquisition_source ?? null}
                acquiredAt={item.acquired_at ?? null}
                purchasePrice={item.purchase_price ?? null}
                replacementValue={item.replacement_value ?? null}
                copyCondition={item.copy_condition ?? null}
                inventoryStatus={item.inventory_status ?? null}
                lastVerifiedAt={item.last_verified_at ?? null}
                dispositionStatus={item.disposition_status ?? null}
                deaccessionedAt={item.deaccessioned_at ?? null}
                disposalProceeds={item.disposal_proceeds ?? null}
                activeLoan={item.active_loan ?? null}
                shelfDatalistId="reading-history-shelf-locations"
                sourceDatalistId="reading-history-acquisition-sources"
                pending={readMetaPending}
                onSave={(input: ShelfAcquisitionMetadata) =>
                  persistReadOwnedAndFormat(item, input)}
                copies={item.copies ?? []}
                copyCount={item.copy_count ?? (item.copies?.length ?? 0)}
                bookFormat={readFormat || null}
                isbn={item.isbn ?? null}
                workDdc={item.work_ddc ?? null}
                workLcc={item.work_lcc ?? null}
                effectiveDdc={item.ddc ?? null}
                effectiveLcc={item.lcc ?? null}
                effectiveCallNumber={item.call_number ?? null}
                copiesPending={pendingReadCopyIds.has(item.id)}
                copiesError={readCopyErrors[item.id] ?? ""}
                onCreateCopy={(input) => createReadCopy(item, input)}
                onUpdateCopy={(copyId, input) => updateReadCopy(item, copyId, input)}
                onPromoteCopy={(copyId) => promoteReadCopy(item, copyId)}
                onDeleteCopy={(copyId) => deleteReadCopy(item, copyId)}
              />
              <BookMoodPaceControls
                itemId={item.id}
                scope="history"
                bookTitle={item.title}
                moods={item.moods ?? []}
                pace={item.pace ?? null}
                pending={readMetaPending}
                onSave={(input: BookMoodPaceMetadata) =>
                  persistReadOwnedAndFormat(item, input)}
              />
              <BookAwardControls
                itemId={item.id}
                scope="history"
                bookTitle={item.title}
                awards={item.awards ?? []}
                pending={pendingReadAwardIds.has(item.id)}
                error={readAwardErrors[item.id] ?? ""}
                onCreate={(input) => createReadAward(item, input)}
                onUpdate={(awardId, input) => updateReadAward(item, awardId, input)}
                onDelete={(awardId) => deleteReadAward(item, awardId)}
              />
              <BookComponentsControl
                itemId={item.id}
                scope="history"
                bookTitle={item.title}
                components={item.components ?? []}
                pending={pendingReadComponentIds.has(item.id)}
                error={readComponentErrors[item.id] ?? ""}
                onCreate={(input) => createReadComponent(item, input)}
                onUpdate={(componentId, input) =>
                  updateReadComponent(item, componentId, input)}
                onReorder={(orderedIds) =>
                  reorderReadComponents(item, orderedIds)}
                onDelete={(componentId) =>
                  deleteReadComponent(item, componentId)}
              />
              <BookCoverPicker
                itemId={item.id}
                scope="history"
                bookTitle={item.title}
                bookAuthor={item.author ?? ""}
                isbn={item.isbn ?? null}
                coverUrl={item.cover_url ?? null}
                pending={readMetaPending}
                error={readMetaError}
                {profileHeaders}
                onSave={(nextCoverUrl) =>
                  persistReadOwnedAndFormat(item, { cover_url: nextCoverUrl })}
              />
            </div>
            <div
              class={`grid grid-cols-1 gap-2 ${readFormat === "audiobook" || item.audio_minutes != null ? "sm:grid-cols-4" : "sm:grid-cols-3"}`}
            >
              <input
                type="text"
                data-read-narrator-input={item.id}
                aria-label={`Narrator for ${item.title}`}
                placeholder="Narrator…"
                maxlength={MAX_CONTRIBUTOR_CREDIT_LENGTH}
                disabled={readMetaPending}
                value={item.narrator ?? ""}
                onchange={(event) => {
                  const nextVal = normalizeContributorCredit(
                    (event.currentTarget as HTMLInputElement).value,
                  );
                  if (nextVal === normalizeContributorCredit(item.narrator)) return;
                  void persistReadOwnedAndFormat(item, { narrator: nextVal });
                }}
                onkeydown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    (event.currentTarget as HTMLInputElement).blur();
                  }
                }}
                class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
              />
              <input
                type="text"
                data-read-translator-input={item.id}
                aria-label={`Translator for ${item.title}`}
                placeholder="Translator…"
                maxlength={MAX_CONTRIBUTOR_CREDIT_LENGTH}
                disabled={readMetaPending}
                value={item.translator ?? ""}
                onchange={(event) => {
                  const nextVal = normalizeContributorCredit(
                    (event.currentTarget as HTMLInputElement).value,
                  );
                  if (nextVal === normalizeContributorCredit(item.translator)) return;
                  void persistReadOwnedAndFormat(item, { translator: nextVal });
                }}
                onkeydown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    (event.currentTarget as HTMLInputElement).blur();
                  }
                }}
                class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
              />
              {#if readFormat === "audiobook" || item.audio_minutes != null}
                <input
                  type="text"
                  data-read-audio-minutes-input={item.id}
                  aria-label={`Audio duration for ${item.title}`}
                  placeholder="Duration (e.g. 12h 30m)…"
                  maxlength={32}
                  disabled={readMetaPending}
                  value={formatAudioDuration(item.audio_minutes)}
                  onchange={(event) => {
                    const inputEl = event.currentTarget as HTMLInputElement;
                    const parsed = parseAudioDurationInput(inputEl.value);
                    if (!parsed.ok) {
                      readMetadataErrors = {
                        ...readMetadataErrors,
                        [item.id]: parsed.message,
                      };
                      return;
                    }
                    if (item.id in readMetadataErrors) {
                      const nextErrors = { ...readMetadataErrors };
                      delete nextErrors[item.id];
                      readMetadataErrors = nextErrors;
                    }
                    if (parsed.value === normalizeAudioMinutes(item.audio_minutes)) {
                      inputEl.value = formatAudioDuration(parsed.value);
                      return;
                    }
                    inputEl.value = formatAudioDuration(parsed.value);
                    void persistReadOwnedAndFormat(item, {
                      audio_minutes: parsed.value,
                    });
                  }}
                  onkeydown={(event) => {
                    if (event.key === "Enter") {
                      event.preventDefault();
                      (event.currentTarget as HTMLInputElement).blur();
                    }
                  }}
                  class="input focus-ring min-h-9 rounded-lg px-2.5 py-1 text-xs tabular-nums preset-tonal-surface"
                />
              {/if}
              <input
                type="text"
                list="reading-history-recommenders"
                data-read-recommended-by-input={item.id}
                aria-label={`Recommended by for ${item.title}`}
                placeholder="Recommended by…"
                maxlength={MAX_RECOMMENDED_BY_LENGTH}
                disabled={readMetaPending}
                value={item.recommended_by ?? ""}
                onchange={(event) => {
                  const nextVal = normalizeRecommendedBy(
                    (event.currentTarget as HTMLInputElement).value,
                  );
                  if (nextVal === normalizeRecommendedBy(item.recommended_by)) return;
                  void persistReadOwnedAndFormat(item, { recommended_by: nextVal });
                }}
                onkeydown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    (event.currentTarget as HTMLInputElement).blur();
                  }
                }}
                class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
              />
            </div>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input
                type="text"
                list="reading-history-publishers"
                data-read-publisher-input={item.id}
                aria-label={`Publisher for ${item.title}`}
                placeholder="Publisher…"
                maxlength={MAX_PUBLISHER_LENGTH}
                disabled={readMetaPending}
                value={item.publisher ?? ""}
                onchange={(event) => {
                  const inputEl = event.currentTarget as HTMLInputElement;
                  const nextVal = normalizePublisher(inputEl.value);
                  inputEl.value = nextVal ?? "";
                  if (nextVal === normalizePublisher(item.publisher)) return;
                  void persistReadOwnedAndFormat(item, { publisher: nextVal });
                }}
                onkeydown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    (event.currentTarget as HTMLInputElement).blur();
                  }
                }}
                class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
              />
              <input
                type="text"
                list="reading-history-imprints"
                data-read-imprint-input={item.id}
                aria-label={`Imprint for ${item.title}`}
                placeholder="Imprint…"
                maxlength={MAX_IMPRINT_LENGTH}
                disabled={readMetaPending}
                value={item.imprint ?? ""}
                onchange={(event) => {
                  const inputEl = event.currentTarget as HTMLInputElement;
                  const nextVal = normalizeImprint(inputEl.value);
                  inputEl.value = nextVal ?? "";
                  if (nextVal === normalizeImprint(item.imprint)) return;
                  void persistReadOwnedAndFormat(item, { imprint: nextVal });
                }}
                onkeydown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    (event.currentTarget as HTMLInputElement).blur();
                  }
                }}
                class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
              />
            </div>
            <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input
                type="text"
                list="reading-history-languages"
                data-read-language-input={item.id}
                aria-label={`Original language for ${item.title}`}
                placeholder="Original language…"
                maxlength={MAX_ORIGINAL_LANGUAGE_LENGTH}
                disabled={readMetaPending}
                value={item.original_language ?? ""}
                onchange={(event) => {
                  const inputEl = event.currentTarget as HTMLInputElement;
                  const nextVal = normalizeOriginalLanguage(inputEl.value);
                  inputEl.value = nextVal ?? "";
                  if (nextVal === normalizeOriginalLanguage(item.original_language)) return;
                  void persistReadOwnedAndFormat(item, { original_language: nextVal });
                }}
                onkeydown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    (event.currentTarget as HTMLInputElement).blur();
                  }
                }}
                class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
              />
              <input
                type="text"
                list="reading-history-countries"
                data-read-country-input={item.id}
                aria-label={`Country for ${item.title}`}
                placeholder="Country…"
                maxlength={MAX_COUNTRY_LENGTH}
                disabled={readMetaPending}
                value={item.country ?? ""}
                onchange={(event) => {
                  const inputEl = event.currentTarget as HTMLInputElement;
                  const nextVal = normalizeCountry(inputEl.value);
                  inputEl.value = nextVal ?? "";
                  if (nextVal === normalizeCountry(item.country)) return;
                  void persistReadOwnedAndFormat(item, { country: nextVal });
                }}
                onkeydown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    (event.currentTarget as HTMLInputElement).blur();
                  }
                }}
                class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
              />
            </div>
            {#if readMetaError}
              <p role="alert" class="text-xs font-medium leading-4 text-error-700-300">{readMetaError}</p>
            {/if}
            <button
              type="button"
              data-exclude-recs-toggle={item.id}
              aria-pressed={excluded}
              aria-busy={excludePending}
              aria-disabled={excludePending}
              aria-label={excluded
                ? `Excluded from recommendations · Include ${item.title}`
                : `Exclude from recommendations: ${item.title}`}
              class={`btn btn-xs btn-reflow min-h-9 w-full justify-center gap-1.5 ${
                excluded
                  ? "border-warning-500/40 preset-tonal-warning"
                  : "preset-tonal-surface"
              }`}
              onclick={(event) => {
                if (excludePending) {
                  event.preventDefault();
                  return;
                }
                void toggleReadExclusion(item);
              }}
            >
              {#if excluded}
                <svg
                  class="size-3.5 shrink-0"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.8"
                  viewBox="0 0 24 24"
                  aria-hidden="true"
                >
                  <path
                    d="M5 3v4M3 5h4M6 17v4m-2-2h4m5-16l2.286 6.857L21 12l-5.714 2.143L13 21l-2.286-6.857L5 12l5.714-2.143L13 3z"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                  ></path>
                  <path d="M3 3l18 18" stroke-linecap="round" stroke-linejoin="round"></path>
                </svg>
                <span>Excluded from recommendations · Include</span>
              {:else}
                <span>Exclude from recommendations</span>
              {/if}
            </button>
            {#if readExclusionErrors[item.id]}
              <p
                role="alert"
                data-exclude-recs-error={item.id}
                class="text-xs font-medium leading-4 text-error-700-300"
              >
                {readExclusionErrors[item.id]}
              </p>
            {/if}
            <div data-read-history-section={item.id} class="mt-1">
              {#if !readHistoryOpen}
                <button
                  type="button"
                  data-read-history-toggle={item.id}
                  aria-expanded="false"
                  aria-controls={`read-history-panel-${item.id}`}
                  aria-label={`Read history (${itemCompletions.length}) for ${item.title}`}
                  class="focus-ring flex min-h-9 w-full items-center justify-between rounded-container bg-surface-500/10 px-3 py-2 text-xs font-medium text-surface-900-100 transition-colors hover:bg-surface-50-950"
                  onclick={() => toggleReadHistoryPanel(item.id)}
                >
                  <span class="tabular-nums">Read history ({itemCompletions.length})</span>
                  <ChevronDown size={15} aria-hidden="true" class="shrink-0 text-surface-700-300" />
                </button>
              {:else}
                <div
                  id={`read-history-panel-${item.id}`}
                  class="overflow-hidden rounded-container bg-surface-500/10"
                >
                  <div class="flex flex-wrap items-center justify-between gap-2 border-b border-surface-300-700/50 bg-surface-50-950 px-3 py-2">
                    <button
                      type="button"
                      data-read-history-toggle={item.id}
                      aria-expanded="true"
                      aria-controls={`read-history-panel-${item.id}`}
                      aria-label={`Collapse read history (${itemCompletions.length}) for ${item.title}`}
                      class="focus-ring inline-flex min-h-8 items-center gap-1.5 rounded text-xs font-medium text-surface-950-50 transition-colors hover:text-primary-700-300"
                      onclick={() => toggleReadHistoryPanel(item.id)}
                    >
                      <ChevronUp size={15} aria-hidden="true" class="shrink-0 text-surface-700-300" />
                      <span class="tabular-nums">Read history ({itemCompletions.length})</span>
                    </button>
                    <button
                      type="button"
                      data-add-readthrough={item.id}
                      disabled={completionPending}
                      class="focus-ring inline-flex min-h-8 items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold preset-tonal-success transition-colors hover:opacity-90 disabled:opacity-50"
                      aria-label={`Add readthrough for ${item.title}`}
                      onclick={() => void openNewReadthroughForm(item)}
                    >
                      <Plus size={12} aria-hidden="true" />
                      <span>Add readthrough</span>
                    </button>
                  </div>
                  <div class="divide-y divide-surface-300-700/50">
                    {#each itemCompletions as completion, compIndex (completion.id || `fallback-${item.id}-${compIndex}`)}
                      {const isEditingThis = $derived(editingCompletion?.id === completion.id && completion.id > 0)}
                      <div
                        data-completion-entry={completion.id || `fallback-${compIndex}`}
                        class="px-3 py-2.5"
                      >
                        {#if isEditingThis && editingCompletion}
                          <form
                            novalidate
                            data-edit-completion-form={`${item.id}:${completion.id}`}
                            class="space-y-2"
                            onsubmit={(event) => {
                              event.preventDefault();
                              void submitEditCompletion(item);
                            }}
                          >
                            <div class="flex flex-wrap items-center gap-2">
                              <FormField
                                id={`edit-completion-date-${item.id}-${completion.id}`}
                                label={`Edit completion date for ${item.title}`}
                                labelClass="sr-only"
                                class="min-w-[8rem] flex-1"
                                hint="Enter YYYY, YYYY-MM, or YYYY-MM-DD. Future dates are not allowed."
                                hintClass="mt-1 text-xs leading-4 text-surface-700-300"
                                error={editCompletionErrors[item.id]}
                                errorRole="alert"
                                errorClass="mt-1 text-xs font-medium leading-4 text-error-700-300"
                                describedBy={item.source === "goodreads_rss"
                                  ? `read-date-rss-warning-${item.id}`
                                  : undefined}
                              >
                                {#snippet children(field)}
                                  <input
                                    {...field}
                                    type="text"
                                    autocomplete="off"
                                    placeholder="YYYY-MM-DD"
                                    value={editingCompletion.read_at}
                                    readonly={completionPending}
                                    aria-busy={completionPending}
                                    onfocus={() => onRefreshToday?.()}
                                    oninput={(event) => {
                                      if (completionPending) return;
                                      editingCompletionByReadId = {
                                        ...editingCompletionByReadId,
                                        [item.id]: {
                                          ...editingCompletion,
                                          read_at: (event.currentTarget as HTMLInputElement).value,
                                        },
                                      };
                                      clearEditCompletionError(item.id);
                                    }}
                                    onkeydown={(event) => {
                                      if (
                                        event.key === "Escape" &&
                                        !completionPending
                                      ) {
                                        event.preventDefault();
                                        closeEditCompletionForm(item.id);
                                        return;
                                      }
                                      if (
                                        event.key !== "Enter" ||
                                        event.isComposing ||
                                        event.keyCode === 229
                                      ) {
                                        return;
                                      }
                                      event.preventDefault();
                                      if (completionPending) return;
                                      void submitEditCompletion(item);
                                    }}
                                    class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs tabular-nums preset-tonal-surface"
                                  />
                                {/snippet}
                              </FormField>
                              <div
                                role="group"
                                aria-label={`Edit rating for ${item.title}`}
                                class="flex items-center gap-0.5"
                              >
                                {#each [1, 2, 3, 4, 5] as star (star)}
                                  {const selected = $derived((editingCompletion.rating ?? 0) >= star)}
                                  <button
                                    type="button"
                                    disabled={completionPending}
                                    aria-label={`Set readthrough rating to ${star} ${star === 1 ? "star" : "stars"}`}
                                    aria-pressed={editingCompletion.rating === star}
                                    class={`focus-ring inline-flex size-7 items-center justify-center rounded transition-colors ${
                                      selected
                                        ? "text-warning-500"
                                        : "text-surface-400-600 hover:text-warning-500"
                                    }`}
                                    onclick={() => {
                                      editingCompletionByReadId = {
                                        ...editingCompletionByReadId,
                                        [item.id]: {
                                          ...editingCompletion,
                                          rating: editingCompletion.rating === star ? null : star,
                                        },
                                      };
                                    }}
                                  >
                                    <Star
                                      size={14}
                                      aria-hidden="true"
                                      fill={selected ? "currentColor" : "none"}
                                    />
                                  </button>
                                {/each}
                              </div>
                            </div>
                            <input
                              id={`edit-completion-note-${item.id}-${completion.id}`}
                              type="text"
                              aria-label={`Edit readthrough note for ${item.title}`}
                              maxlength={MAX_READ_REVIEW_LENGTH}
                              placeholder="Add a short note…"
                              value={editingCompletion.review}
                              readonly={completionPending}
                              oninput={(event) => {
                                if (completionPending) return;
                                editingCompletionByReadId = {
                                  ...editingCompletionByReadId,
                                  [item.id]: {
                                    ...editingCompletion,
                                    review: (event.currentTarget as HTMLInputElement).value,
                                  },
                                };
                                clearEditCompletionError(item.id);
                              }}
                              class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                            />
                            <div class="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
                              <select
                                id={`edit-completion-format-${item.id}-${completion.id}`}
                                data-edit-completion-format={completion.id}
                                aria-label={`Edit readthrough format for ${item.title}`}
                                disabled={completionPending}
                                value={editingCompletion.book_format}
                                onchange={(event) => {
                                  const nextVal = (event.currentTarget as HTMLSelectElement).value;
                                  editingCompletionByReadId = {
                                    ...editingCompletionByReadId,
                                    [item.id]: {
                                      ...editingCompletion,
                                      book_format: normalizeBookFormat(nextVal) ?? "",
                                    },
                                  };
                                  clearEditCompletionError(item.id);
                                }}
                                class="select focus-ring min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
                              >
                                <option value="">Format…</option>
                                {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                                  <option value={opt.value}>{opt.label}</option>
                                {/each}
                              </select>
                              {#if editingCompletion.book_format === "audiobook" || editingCompletion.narrator.trim() !== "" || editingCompletion.audio_minutes_input.trim() !== ""}
                                <input
                                  id={`edit-completion-narrator-${item.id}-${completion.id}`}
                                  data-edit-completion-narrator={completion.id}
                                  type="text"
                                  aria-label={`Edit readthrough narrator for ${item.title}`}
                                  placeholder="Narrator…"
                                  maxlength={MAX_CONTRIBUTOR_CREDIT_LENGTH}
                                  value={editingCompletion.narrator}
                                  readonly={completionPending}
                                  oninput={(event) => {
                                    if (completionPending) return;
                                    editingCompletionByReadId = {
                                      ...editingCompletionByReadId,
                                      [item.id]: {
                                        ...editingCompletion,
                                        narrator: (event.currentTarget as HTMLInputElement).value,
                                      },
                                    };
                                    clearEditCompletionError(item.id);
                                  }}
                                  class="input focus-ring min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                                />
                                <input
                                  id={`edit-completion-audio-${item.id}-${completion.id}`}
                                  data-edit-completion-audio={completion.id}
                                  type="text"
                                  aria-label={`Edit readthrough audio duration for ${item.title}`}
                                  placeholder="Duration (e.g. 12h 30m)…"
                                  maxlength={32}
                                  value={editingCompletion.audio_minutes_input}
                                  readonly={completionPending}
                                  oninput={(event) => {
                                    if (completionPending) return;
                                    editingCompletionByReadId = {
                                      ...editingCompletionByReadId,
                                      [item.id]: {
                                        ...editingCompletion,
                                        audio_minutes_input: (event.currentTarget as HTMLInputElement).value,
                                      },
                                    };
                                    clearEditCompletionError(item.id);
                                  }}
                                  class="input focus-ring min-h-8 w-full rounded-lg px-2.5 py-1 text-xs tabular-nums preset-tonal-surface"
                                />
                              {/if}
                            </div>
                            <fieldset class="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                              <legend class="sr-only">
                                Edit rubric scores for {item.title}
                              </legend>
                              {#each REVIEW_DIMENSION_OPTIONS as dim (dim.key)}
                                <div class="flex flex-col gap-0.5">
                                  <label
                                    for={`edit-completion-rubric-${dim.key}-${item.id}-${completion.id}`}
                                    class="text-[11px] font-medium text-surface-700-300"
                                  >
                                    {dim.label}
                                  </label>
                                  <select
                                    id={`edit-completion-rubric-${dim.key}-${item.id}-${completion.id}`}
                                    data-edit-completion-rubric={`${completion.id}:${dim.key}`}
                                    disabled={completionPending}
                                    value={editingCompletion.review_dimensions[dim.key] !== undefined
                                      ? String(editingCompletion.review_dimensions[dim.key])
                                      : ""}
                                    onchange={(event) => {
                                      const rawVal = (event.currentTarget as HTMLSelectElement).value;
                                      const nextDims: ReviewDimensions = {
                                        ...editingCompletion.review_dimensions,
                                      };
                                      if (!rawVal) {
                                        delete nextDims[dim.key as ReviewDimensionKey];
                                      } else {
                                        nextDims[dim.key as ReviewDimensionKey] = Number(rawVal);
                                      }
                                      editingCompletionByReadId = {
                                        ...editingCompletionByReadId,
                                        [item.id]: {
                                          ...editingCompletion,
                                          review_dimensions: nextDims,
                                        },
                                      };
                                      clearEditCompletionError(item.id);
                                    }}
                                    class="select focus-ring min-h-8 w-full rounded-lg px-2 py-1 text-xs tabular-nums preset-tonal-surface"
                                  >
                                    <option value="">—</option>
                                    {#each COMPLETION_RUBRIC_SCORES as score (score)}
                                      <option value={String(score)}>{score}★</option>
                                    {/each}
                                  </select>
                                </div>
                              {/each}
                            </fieldset>
                            <div class="flex flex-wrap items-center gap-1.5">
                              <button
                                type="submit"
                                data-save-edit-completion={completion.id}
                                disabled={completionPending}
                                aria-busy={completionPending}
                                class="btn btn-xs btn-reflow min-h-8 preset-filled-primary-500"
                              >Save</button>
                              <button
                                type="button"
                                data-cancel-edit-completion={completion.id}
                                disabled={completionPending}
                                class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                                onclick={() => closeEditCompletionForm(item.id)}
                              >Cancel</button>
                            </div>
                          </form>
                        {:else}
                          <div class="flex items-start justify-between gap-2">
                            <div class="min-w-0 flex-1">
                              <div class="flex flex-wrap items-center gap-1 text-xs font-medium text-surface-950-50 tabular-nums">
                                <span>{completion.read_at ? completion.read_at : "Undated"}</span>
                                {#if completion.rating !== null && completion.rating > 0}
                                  <span aria-hidden="true" class="text-surface-500">·</span>
                                  <span class="inline-flex items-center gap-0.5">
                                    <span>{completion.rating}</span>
                                    <Star
                                      size={12}
                                      aria-hidden="true"
                                      class="text-warning-500"
                                      fill="currentColor"
                                    />
                                  </span>
                                {/if}
                              </div>
                              {#if completion.book_format || completion.narrator || (completion.audio_minutes != null && completion.audio_minutes > 0) || (completion.review_dimensions && hasReviewDimensions(completion.review_dimensions))}
                                <div class="mt-1 flex flex-wrap items-center gap-1">
                                  {#if completion.book_format}
                                    <span
                                      data-completion-format={completion.id}
                                      class="inline-flex items-center rounded-full bg-surface-200-800 px-2 py-0.5 text-[11px] font-medium text-surface-800-200"
                                    >
                                      {formatBookFormatLabel(completion.book_format)}
                                    </span>
                                  {/if}
                                  {#if completion.audio_minutes != null && completion.audio_minutes > 0}
                                    <span
                                      data-completion-audio={completion.id}
                                      class="inline-flex items-center rounded-full bg-surface-200-800 px-2 py-0.5 text-[11px] font-medium tabular-nums text-surface-800-200"
                                    >
                                      {formatAudioDuration(completion.audio_minutes)}
                                    </span>
                                  {/if}
                                  {#if completion.narrator}
                                    <span
                                      data-completion-narrator={completion.id}
                                      class="inline-flex items-center rounded-full bg-surface-200-800 px-2 py-0.5 text-[11px] text-surface-700-300"
                                    >
                                      Narrated by {completion.narrator}
                                    </span>
                                  {/if}
                                  {#if completion.review_dimensions && hasReviewDimensions(completion.review_dimensions)}
                                    {#each REVIEW_DIMENSION_OPTIONS as dim (dim.key)}
                                      {#if completion.review_dimensions[dim.key] !== undefined}
                                        <span
                                          data-completion-rubric={`${completion.id}:${dim.key}`}
                                          class="inline-flex items-center rounded-full bg-primary-500/10 px-2 py-0.5 text-[11px] font-medium tabular-nums text-primary-900-100"
                                        >
                                          {dim.label} {completion.review_dimensions[dim.key]}★
                                        </span>
                                      {/if}
                                    {/each}
                                  {/if}
                                </div>
                              {/if}
                              {#if completion.review}
                                <p class="mt-0.5 text-xs leading-4 text-surface-700-300 text-reflow">
                                  {completion.review}
                                </p>
                              {/if}
                            </div>
                            {#if completion.id > 0}
                              <div class="flex shrink-0 items-center gap-0.5">
                                <button
                                  type="button"
                                  data-edit-completion={completion.id}
                                  disabled={completionPending}
                                  aria-label={`Edit readthrough ${completion.read_at ?? "undated"} for ${item.title}`}
                                  class="focus-ring inline-flex min-h-8 min-w-8 items-center justify-center rounded-lg text-surface-700-300 transition-colors hover:bg-surface-200-800 hover:text-surface-950-50 disabled:opacity-40"
                                  onclick={() => void openEditCompletionForm(item, completion)}
                                >
                                  <Pencil size={13} aria-hidden="true" />
                                </button>
                                <button
                                  type="button"
                                  data-delete-completion={completion.id}
                                  disabled={completionPending || itemCompletions.length <= 1}
                                  title={itemCompletions.length <= 1
                                    ? "Remove the book from reading history to delete the only readthrough."
                                    : "Delete readthrough"}
                                  aria-label={`Delete readthrough ${completion.read_at ?? "undated"} for ${item.title}`}
                                  class="focus-ring inline-flex min-h-8 min-w-8 items-center justify-center rounded-lg text-surface-700-300 transition-colors hover:bg-surface-200-800 hover:text-error-700-300 disabled:opacity-40"
                                  onclick={() => void deleteReadCompletion(item, completion)}
                                >
                                  <Trash size={13} aria-hidden="true" />
                                </button>
                              </div>
                            {/if}
                          </div>
                        {/if}
                      </div>
                    {/each}
                  </div>
                  {#if newReadthroughOpen}
                    <form
                      novalidate
                      data-new-readthrough-form={item.id}
                      class="space-y-2 border-t border-surface-300-700/60 bg-surface-100-900/50 px-3 py-2.5"
                      onsubmit={(event) => {
                        event.preventDefault();
                        void submitNewReadthrough(item);
                      }}
                    >
                      <div class="text-xs font-semibold text-surface-700-300">
                        New readthrough
                      </div>
                      <div class="flex flex-wrap items-center gap-2">
                        <FormField
                          id={`new-readthrough-date-${item.id}`}
                          label={`Readthrough date for ${item.title}`}
                          labelClass="sr-only"
                          class="min-w-[8rem] flex-1"
                          hint="Enter YYYY, YYYY-MM, or YYYY-MM-DD. Future dates are not allowed."
                          hintClass="mt-1 text-xs leading-4 text-surface-700-300"
                          error={newReadthroughErrors[item.id]}
                          errorRole="alert"
                          errorClass="mt-1 text-xs font-medium leading-4 text-error-700-300"
                          describedBy={item.source === "goodreads_rss"
                            ? `read-date-rss-warning-${item.id}`
                            : undefined}
                        >
                          {#snippet children(field)}
                            <input
                              {...field}
                              type="text"
                              autocomplete="off"
                              placeholder="YYYY-MM-DD"
                              value={newReadthroughDraft.read_at}
                              readonly={completionPending}
                              aria-busy={completionPending}
                              onfocus={() => onRefreshToday?.()}
                              oninput={(event) => {
                                if (completionPending) return;
                                newReadthroughDrafts = {
                                  ...newReadthroughDrafts,
                                  [item.id]: {
                                    ...newReadthroughDraft,
                                    read_at: (event.currentTarget as HTMLInputElement).value,
                                  },
                                };
                                clearNewReadthroughError(item.id);
                              }}
                              onkeydown={(event) => {
                                if (
                                  event.key === "Escape" &&
                                  !completionPending
                                ) {
                                  event.preventDefault();
                                  closeNewReadthroughForm(item.id);
                                  return;
                                }
                                if (
                                  event.key !== "Enter" ||
                                  event.isComposing ||
                                  event.keyCode === 229
                                ) {
                                  return;
                                }
                                event.preventDefault();
                                if (completionPending) return;
                                void submitNewReadthrough(item);
                              }}
                              class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs tabular-nums preset-tonal-surface"
                            />
                          {/snippet}
                        </FormField>
                        <div
                          role="group"
                          aria-label={`Select rating for ${item.title} readthrough`}
                          class="flex items-center gap-0.5"
                        >
                          {#each [1, 2, 3, 4, 5] as star (star)}
                            {const selected = $derived((newReadthroughDraft.rating ?? 0) >= star)}
                            <button
                              type="button"
                              disabled={completionPending}
                              aria-label={`Rate readthrough ${star} ${star === 1 ? "star" : "stars"}`}
                              aria-pressed={newReadthroughDraft.rating === star}
                              class={`focus-ring inline-flex size-7 items-center justify-center rounded transition-colors ${
                                selected
                                  ? "text-warning-500"
                                  : "text-surface-400-600 hover:text-warning-500"
                              }`}
                              onclick={() => {
                                newReadthroughDrafts = {
                                  ...newReadthroughDrafts,
                                  [item.id]: {
                                    ...newReadthroughDraft,
                                    rating: newReadthroughDraft.rating === star ? null : star,
                                  },
                                };
                              }}
                            >
                              <Star
                                size={14}
                                aria-hidden="true"
                                fill={selected ? "currentColor" : "none"}
                              />
                            </button>
                          {/each}
                        </div>
                      </div>
                      <input
                        id={`new-readthrough-note-${item.id}`}
                        type="text"
                        aria-label={`Readthrough note for ${item.title}`}
                        maxlength={MAX_READ_REVIEW_LENGTH}
                        placeholder="Add a short note…"
                        value={newReadthroughDraft.review}
                        readonly={completionPending}
                        oninput={(event) => {
                          if (completionPending) return;
                          newReadthroughDrafts = {
                            ...newReadthroughDrafts,
                            [item.id]: {
                              ...newReadthroughDraft,
                              review: (event.currentTarget as HTMLInputElement).value,
                            },
                          };
                          clearNewReadthroughError(item.id);
                        }}
                        class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                      <div class="grid grid-cols-1 gap-1.5 sm:grid-cols-3">
                        <select
                          id={`new-readthrough-format-${item.id}`}
                          data-new-readthrough-format={item.id}
                          aria-label={`Readthrough format for ${item.title}`}
                          disabled={completionPending}
                          value={newReadthroughDraft.book_format}
                          onchange={(event) => {
                            const nextVal = (event.currentTarget as HTMLSelectElement).value;
                            newReadthroughDrafts = {
                              ...newReadthroughDrafts,
                              [item.id]: {
                                ...newReadthroughDraft,
                                book_format: normalizeBookFormat(nextVal) ?? "",
                              },
                            };
                            clearNewReadthroughError(item.id);
                          }}
                          class="select focus-ring min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
                        >
                          <option value="">Format…</option>
                          {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                            <option value={opt.value}>{opt.label}</option>
                          {/each}
                        </select>
                        {#if newReadthroughDraft.book_format === "audiobook" || newReadthroughDraft.narrator.trim() !== "" || newReadthroughDraft.audio_minutes_input.trim() !== ""}
                          <input
                            id={`new-readthrough-narrator-${item.id}`}
                            data-new-readthrough-narrator={item.id}
                            type="text"
                            aria-label={`Readthrough narrator for ${item.title}`}
                            placeholder="Narrator…"
                            maxlength={MAX_CONTRIBUTOR_CREDIT_LENGTH}
                            value={newReadthroughDraft.narrator}
                            readonly={completionPending}
                            oninput={(event) => {
                              if (completionPending) return;
                              newReadthroughDrafts = {
                                ...newReadthroughDrafts,
                                [item.id]: {
                                  ...newReadthroughDraft,
                                  narrator: (event.currentTarget as HTMLInputElement).value,
                                },
                              };
                              clearNewReadthroughError(item.id);
                            }}
                            class="input focus-ring min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                          />
                          <input
                            id={`new-readthrough-audio-${item.id}`}
                            data-new-readthrough-audio={item.id}
                            type="text"
                            aria-label={`Readthrough audio duration for ${item.title}`}
                            placeholder="Duration (e.g. 12h 30m)…"
                            maxlength={32}
                            value={newReadthroughDraft.audio_minutes_input}
                            readonly={completionPending}
                            oninput={(event) => {
                              if (completionPending) return;
                              newReadthroughDrafts = {
                                ...newReadthroughDrafts,
                                [item.id]: {
                                  ...newReadthroughDraft,
                                  audio_minutes_input: (event.currentTarget as HTMLInputElement).value,
                                },
                              };
                              clearNewReadthroughError(item.id);
                            }}
                            class="input focus-ring min-h-8 w-full rounded-lg px-2.5 py-1 text-xs tabular-nums preset-tonal-surface"
                          />
                        {/if}
                      </div>
                      <fieldset class="grid grid-cols-2 gap-1.5 sm:grid-cols-4">
                        <legend class="sr-only">
                          Rubric scores for {item.title} readthrough
                        </legend>
                        {#each REVIEW_DIMENSION_OPTIONS as dim (dim.key)}
                          <div class="flex flex-col gap-0.5">
                            <label
                              for={`new-readthrough-rubric-${dim.key}-${item.id}`}
                              class="text-[11px] font-medium text-surface-700-300"
                            >
                              {dim.label}
                            </label>
                            <select
                              id={`new-readthrough-rubric-${dim.key}-${item.id}`}
                              data-new-readthrough-rubric={`${item.id}:${dim.key}`}
                              disabled={completionPending}
                              value={newReadthroughDraft.review_dimensions[dim.key] !== undefined
                                ? String(newReadthroughDraft.review_dimensions[dim.key])
                                : ""}
                              onchange={(event) => {
                                const rawVal = (event.currentTarget as HTMLSelectElement).value;
                                const nextDims: ReviewDimensions = {
                                  ...newReadthroughDraft.review_dimensions,
                                };
                                if (!rawVal) {
                                  delete nextDims[dim.key as ReviewDimensionKey];
                                } else {
                                  nextDims[dim.key as ReviewDimensionKey] = Number(rawVal);
                                }
                                newReadthroughDrafts = {
                                  ...newReadthroughDrafts,
                                  [item.id]: {
                                    ...newReadthroughDraft,
                                    review_dimensions: nextDims,
                                  },
                                };
                                clearNewReadthroughError(item.id);
                              }}
                              class="select focus-ring min-h-8 w-full rounded-lg px-2 py-1 text-xs tabular-nums preset-tonal-surface"
                            >
                              <option value="">—</option>
                              {#each COMPLETION_RUBRIC_SCORES as score (score)}
                                <option value={String(score)}>{score}★</option>
                              {/each}
                            </select>
                          </div>
                        {/each}
                      </fieldset>
                      <div class="flex flex-wrap items-center gap-1.5">
                        <button
                          type="submit"
                          data-save-new-readthrough={item.id}
                          disabled={completionPending}
                          aria-busy={completionPending}
                          class="btn btn-xs btn-reflow min-h-8 preset-filled-primary-500"
                        >Save readthrough</button>
                        <button
                          type="button"
                          data-cancel-new-readthrough={item.id}
                          disabled={completionPending}
                          class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                          onclick={() => closeNewReadthroughForm(item.id)}
                        >Cancel</button>
                      </div>
                    </form>
                  {/if}
                  {#if completionActionErrors[item.id]}
                    <p
                      role="alert"
                      data-read-history-error={item.id}
                      class="border-t border-surface-300-700/50 px-3 py-2 text-xs font-medium leading-4 text-error-700-300"
                    >
                      {completionActionErrors[item.id]}
                    </p>
                  {/if}
                </div>
              {/if}
            </div>
            <div data-book-quotes-section={item.id} class="mt-1">
              {#if !bookQuotesOpen}
                <button
                  type="button"
                  data-book-quotes-toggle={item.id}
                  aria-expanded="false"
                  aria-controls={`book-quotes-panel-${item.id}`}
                  aria-label={`Quotes (${itemQuoteCount}) for ${item.title}`}
                  class="focus-ring flex min-h-9 w-full items-center justify-between rounded-container bg-surface-500/10 px-3 py-2 text-xs font-medium text-surface-900-100 transition-colors hover:bg-surface-50-950"
                  onclick={() => toggleBookQuotesPanel(item.id)}
                >
                  <span class="inline-flex items-center gap-1.5 tabular-nums">
                    <Quote size={13} aria-hidden="true" class="shrink-0 text-surface-700-300" />
                    <span>Quotes ({itemQuoteCount})</span>
                  </span>
                  <ChevronDown size={15} aria-hidden="true" class="shrink-0 text-surface-700-300" />
                </button>
              {:else}
                <div
                  id={`book-quotes-panel-${item.id}`}
                  class="overflow-hidden rounded-container bg-surface-500/10"
                >
                  <div class="flex flex-wrap items-center justify-between gap-2 border-b border-surface-300-700/50 bg-surface-50-950 px-3 py-2">
                    <button
                      type="button"
                      data-book-quotes-toggle={item.id}
                      aria-expanded="true"
                      aria-controls={`book-quotes-panel-${item.id}`}
                      aria-label={`Collapse quotes (${itemQuoteCount}) for ${item.title}`}
                      class="focus-ring inline-flex min-h-8 items-center gap-1.5 rounded text-xs font-medium text-surface-950-50 transition-colors hover:text-primary-700-300"
                      onclick={() => toggleBookQuotesPanel(item.id)}
                    >
                      <ChevronUp size={15} aria-hidden="true" class="shrink-0 text-surface-700-300" />
                      <span class="tabular-nums">Quotes ({itemQuoteCount})</span>
                    </button>
                    <div class="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        data-export-book-quotes={item.id}
                        disabled={itemQuoteCount === 0}
                        aria-disabled={quotesExportPending !== null || undefined}
                        aria-busy={quotesExportPending === `book:${item.id}:markdown`}
                        class="focus-ring inline-flex min-h-8 items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold preset-tonal-surface transition-colors hover:opacity-90 disabled:opacity-50"
                        aria-label={`Export quotes for ${item.title} as Markdown`}
                        onclick={() =>
                          void downloadQuotesExport({
                            format: "markdown",
                            readId: item.id,
                            bookTitle: item.title,
                          })}
                      >
                        <Download size={12} aria-hidden="true" />
                        <span>{quotesExportPending === `book:${item.id}:markdown` ? "Exporting…" : "Export .md"}</span>
                      </button>
                      <button
                        type="button"
                        data-add-book-quote={item.id}
                        disabled={quotePending}
                        class="focus-ring inline-flex min-h-8 items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold preset-tonal-primary transition-colors hover:opacity-90 disabled:opacity-50"
                        aria-label={`Add quote for ${item.title}`}
                        onclick={() => void openNewQuoteForm(item)}
                      >
                        <Plus size={12} aria-hidden="true" />
                        <span>Add quote</span>
                      </button>
                    </div>
                  </div>
                  {#if itemQuotes.length > 0}
                    <div class="divide-y divide-surface-300-700/50">
                      {#each itemQuotes as quote (quote.id)}
                        {const isEditingQuote = $derived(editingQuote?.id === quote.id)}
                        {const locBadge = $derived(formatQuoteLocationBadge(quote.location_type, quote.location_value))}
                        {const quoteDate = $derived(formatQuoteTimestamp(quote.created_at))}
                        <div
                          data-book-quote-entry={quote.id}
                          class="px-3 py-2.5"
                        >
                          {#if isEditingQuote && editingQuote}
                            <form
                              novalidate
                              data-edit-book-quote-form={`${item.id}:${quote.id}`}
                              class="space-y-2"
                              onsubmit={(event) => {
                                event.preventDefault();
                                void submitEditQuote(item);
                              }}
                            >
                              <FormField
                                id={`edit-book-quote-text-${item.id}-${quote.id}`}
                                label={`Edit quote text for ${item.title}`}
                                labelClass="sr-only"
                                error={editQuoteErrors[item.id]}
                                errorRole="alert"
                                errorClass="mt-1 text-xs font-medium leading-4 text-error-700-300"
                              >
                                {#snippet children(field)}
                                  <textarea
                                    {...field}
                                    rows="3"
                                    maxlength={MAX_BOOK_QUOTE_TEXT_LENGTH}
                                    placeholder="Enter quote passage…"
                                    value={editingQuote.quote_text}
                                    readonly={quotePending}
                                    aria-busy={quotePending}
                                    oninput={(event) => {
                                      if (quotePending) return;
                                      editingQuoteByReadId = {
                                        ...editingQuoteByReadId,
                                        [item.id]: {
                                          ...editingQuote,
                                          quote_text: (event.currentTarget as HTMLTextAreaElement).value,
                                        },
                                      };
                                      clearEditQuoteError(item.id);
                                    }}
                                    onkeydown={(event) => {
                                      if (event.key === "Escape" && !quotePending) {
                                        event.preventDefault();
                                        void closeEditQuoteForm(item.id, quote.id);
                                      }
                                    }}
                                    class="textarea w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
                                  ></textarea>
                                {/snippet}
                              </FormField>
                              <div class="flex flex-wrap items-center gap-2">
                                <select
                                  id={`edit-book-quote-location-type-${item.id}-${quote.id}`}
                                  aria-label={`Location type for quote in ${item.title}`}
                                  value={editingQuote.location_type}
                                  disabled={quotePending}
                                  onchange={(event) => {
                                    const nextType = (event.currentTarget as HTMLSelectElement)
                                      .value as BookQuoteLocationType | "";
                                    editingQuoteByReadId = {
                                      ...editingQuoteByReadId,
                                      [item.id]: {
                                        ...editingQuote,
                                        location_type: nextType,
                                        location_value: nextType ? editingQuote.location_value : "",
                                      },
                                    };
                                    clearEditQuoteError(item.id);
                                  }}
                                  class="select min-h-8 w-28 rounded-lg px-2 py-1 text-xs preset-tonal-surface"
                                >
                                  <option value="">No location</option>
                                  {#each BOOK_QUOTE_LOCATION_OPTIONS as opt (opt.value)}
                                    <option value={opt.value}>{opt.label}</option>
                                  {/each}
                                </select>
                                <input
                                  id={`edit-book-quote-location-value-${item.id}-${quote.id}`}
                                  type="text"
                                  aria-label={`Location value for quote in ${item.title}`}
                                  maxlength={MAX_BOOK_QUOTE_LOCATION_LENGTH}
                                  placeholder={BOOK_QUOTE_LOCATION_OPTIONS.find((o) => o.value === editingQuote.location_type)?.placeholder ?? "Location (optional)"}
                                  value={editingQuote.location_value}
                                  readonly={quotePending}
                                  oninput={(event) => {
                                    if (quotePending) return;
                                    editingQuoteByReadId = {
                                      ...editingQuoteByReadId,
                                      [item.id]: {
                                        ...editingQuote,
                                        location_value: (event.currentTarget as HTMLInputElement).value,
                                      },
                                    };
                                    clearEditQuoteError(item.id);
                                  }}
                                  class="input min-h-8 min-w-[7rem] flex-1 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                                />
                              </div>
                              <input
                                id={`edit-book-quote-note-${item.id}-${quote.id}`}
                                type="text"
                                aria-label={`Edit reflection note for quote in ${item.title}`}
                                maxlength={MAX_BOOK_QUOTE_NOTE_LENGTH}
                                placeholder="Add a brief reflection note (optional)…"
                                value={editingQuote.note}
                                readonly={quotePending}
                                oninput={(event) => {
                                  if (quotePending) return;
                                  editingQuoteByReadId = {
                                    ...editingQuoteByReadId,
                                    [item.id]: {
                                      ...editingQuote,
                                      note: (event.currentTarget as HTMLInputElement).value,
                                    },
                                  };
                                  clearEditQuoteError(item.id);
                                }}
                                class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                              />
                              <input
                                id={`edit-book-quote-tags-${item.id}-${quote.id}`}
                                type="text"
                                list="reading-history-quote-theme-suggestions"
                                aria-label={`Edit theme tags for quote in ${item.title}`}
                                placeholder="Theme tags, comma-separated (e.g. craft, grief)"
                                value={editingQuote.tagsText}
                                readonly={quotePending}
                                oninput={(event) => {
                                  if (quotePending) return;
                                  editingQuoteByReadId = {
                                    ...editingQuoteByReadId,
                                    [item.id]: {
                                      ...editingQuote,
                                      tagsText: (event.currentTarget as HTMLInputElement).value,
                                    },
                                  };
                                  clearEditQuoteError(item.id);
                                }}
                                class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                              />
                              <div class="flex flex-wrap items-center gap-1.5">
                                <button
                                  type="submit"
                                  data-save-edit-book-quote={quote.id}
                                  disabled={quotePending}
                                  aria-busy={quotePending}
                                  class="btn btn-xs btn-reflow min-h-8 preset-filled-primary-500"
                                >Save</button>
                                <button
                                  type="button"
                                  data-cancel-edit-book-quote={quote.id}
                                  disabled={quotePending}
                                  class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                                  onclick={() => void closeEditQuoteForm(item.id, quote.id)}
                                >Cancel</button>
                              </div>
                            </form>
                          {:else}
                            <div class="flex items-start justify-between gap-2">
                              <div class="min-w-0 flex-1 space-y-1">
                                <blockquote class="text-reflow border-l-2 border-primary-500/60 pl-2.5 text-xs leading-5 text-surface-950-50">
                                  “{quote.quote_text}”
                                </blockquote>
                                {#if quote.note}
                                  <p class="text-reflow text-xs leading-4 text-surface-700-300">
                                    {quote.note}
                                  </p>
                                {/if}
                                {#if Array.isArray(quote.tags) && quote.tags.length > 0}
                                  <div class="flex flex-wrap items-center gap-1" data-book-quote-tags={quote.id}>
                                    {#each quote.tags as tag (tag)}
                                      <span class="badge badge-sm rounded-full preset-tonal-primary text-xs">
                                        #{tag}
                                      </span>
                                    {/each}
                                  </div>
                                {/if}
                                {#if locBadge || quoteDate}
                                  <div class="flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300 tabular-nums">
                                    {#if locBadge}
                                      <span
                                        data-book-quote-location={quote.id}
                                        class="badge badge-sm rounded-full preset-tonal-secondary"
                                      >
                                        {locBadge}
                                      </span>
                                    {/if}
                                    {#if quoteDate}
                                      <span>{quoteDate}</span>
                                    {/if}
                                  </div>
                                {/if}
                              </div>
                              <div class="flex shrink-0 items-center gap-0.5">
                                <button
                                  type="button"
                                  data-edit-book-quote={quote.id}
                                  disabled={quotePending}
                                  aria-label={`Edit quote from ${item.title}`}
                                  class="focus-ring inline-flex min-h-8 min-w-8 items-center justify-center rounded-lg text-surface-700-300 transition-colors hover:bg-surface-200-800 hover:text-surface-950-50 disabled:opacity-40"
                                  onclick={() => void openEditQuoteForm(item, quote)}
                                >
                                  <Pencil size={13} aria-hidden="true" />
                                </button>
                                <button
                                  type="button"
                                  data-delete-book-quote={quote.id}
                                  disabled={quotePending}
                                  aria-label={`Delete quote from ${item.title}`}
                                  class="focus-ring inline-flex min-h-8 min-w-8 items-center justify-center rounded-lg text-surface-700-300 transition-colors hover:bg-error-500/15 hover:text-error-700-300 disabled:opacity-40"
                                  onclick={() => void submitDeleteQuote(item, quote)}
                                >
                                  <Trash size={13} aria-hidden="true" />
                                </button>
                              </div>
                            </div>
                          {/if}
                        </div>
                      {/each}
                    </div>
                  {:else if !newQuoteFormOpen}
                    <p class="px-3 py-2.5 text-xs text-surface-700-300">
                      No saved quotes yet. Click Add quote to save a memorable passage.
                    </p>
                  {/if}
                  {#if newQuoteFormOpen && newQuoteDraft}
                    <form
                      novalidate
                      data-new-book-quote-form={item.id}
                      class="space-y-2 border-t border-surface-300-700/50 bg-surface-100-900/40 px-3 py-2.5"
                      onsubmit={(event) => {
                        event.preventDefault();
                        void submitNewQuote(item);
                      }}
                    >
                      <FormField
                        id={`new-book-quote-text-${item.id}`}
                        label={`Quote text for ${item.title}`}
                        labelClass="sr-only"
                        error={newQuoteErrors[item.id]}
                        errorRole="alert"
                        errorClass="mt-1 text-xs font-medium leading-4 text-error-700-300"
                      >
                        {#snippet children(field)}
                          <textarea
                            {...field}
                            rows="3"
                            maxlength={MAX_BOOK_QUOTE_TEXT_LENGTH}
                            placeholder="Paste or type a quote from this book…"
                            value={newQuoteDraft.quote_text}
                            readonly={quotePending}
                            aria-busy={quotePending}
                            oninput={(event) => {
                              if (quotePending) return;
                              newQuoteDrafts = {
                                ...newQuoteDrafts,
                                [item.id]: {
                                  ...newQuoteDraft,
                                  quote_text: (event.currentTarget as HTMLTextAreaElement).value,
                                },
                              };
                              clearNewQuoteError(item.id);
                            }}
                            onkeydown={(event) => {
                              if (event.key === "Escape" && !quotePending) {
                                event.preventDefault();
                                void closeNewQuoteForm(item.id, true);
                              }
                            }}
                            class="textarea w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
                          ></textarea>
                        {/snippet}
                      </FormField>
                      <div class="flex flex-wrap items-center gap-2">
                        <select
                          id={`new-book-quote-location-type-${item.id}`}
                          aria-label={`Location type for new quote in ${item.title}`}
                          value={newQuoteDraft.location_type}
                          disabled={quotePending}
                          onchange={(event) => {
                            const nextType = (event.currentTarget as HTMLSelectElement)
                              .value as BookQuoteLocationType | "";
                            newQuoteDrafts = {
                              ...newQuoteDrafts,
                              [item.id]: {
                                ...newQuoteDraft,
                                location_type: nextType,
                                location_value: nextType ? newQuoteDraft.location_value : "",
                              },
                            };
                            clearNewQuoteError(item.id);
                          }}
                          class="select min-h-8 w-28 rounded-lg px-2 py-1 text-xs preset-tonal-surface"
                        >
                          <option value="">No location</option>
                          {#each BOOK_QUOTE_LOCATION_OPTIONS as opt (opt.value)}
                            <option value={opt.value}>{opt.label}</option>
                          {/each}
                        </select>
                        <input
                          id={`new-book-quote-location-value-${item.id}`}
                          type="text"
                          aria-label={`Location value for new quote in ${item.title}`}
                          maxlength={MAX_BOOK_QUOTE_LOCATION_LENGTH}
                          placeholder={BOOK_QUOTE_LOCATION_OPTIONS.find((o) => o.value === newQuoteDraft.location_type)?.placeholder ?? "Location (optional)"}
                          value={newQuoteDraft.location_value}
                          readonly={quotePending}
                          oninput={(event) => {
                            if (quotePending) return;
                            newQuoteDrafts = {
                              ...newQuoteDrafts,
                              [item.id]: {
                                ...newQuoteDraft,
                                location_value: (event.currentTarget as HTMLInputElement).value,
                              },
                            };
                            clearNewQuoteError(item.id);
                          }}
                          class="input min-h-8 min-w-[7rem] flex-1 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                        />
                      </div>
                      <input
                        id={`new-book-quote-note-${item.id}`}
                        type="text"
                        aria-label={`Reflection note for new quote in ${item.title}`}
                        maxlength={MAX_BOOK_QUOTE_NOTE_LENGTH}
                        placeholder="Add a brief reflection note (optional)…"
                        value={newQuoteDraft.note}
                        readonly={quotePending}
                        oninput={(event) => {
                          if (quotePending) return;
                          newQuoteDrafts = {
                            ...newQuoteDrafts,
                            [item.id]: {
                              ...newQuoteDraft,
                              note: (event.currentTarget as HTMLInputElement).value,
                            },
                          };
                          clearNewQuoteError(item.id);
                        }}
                        class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                      <input
                        id={`new-book-quote-tags-${item.id}`}
                        type="text"
                        list="reading-history-quote-theme-suggestions"
                        aria-label={`Theme tags for new quote in ${item.title}`}
                        placeholder="Theme tags, comma-separated (e.g. craft, grief)"
                        value={newQuoteDraft.tagsText}
                        readonly={quotePending}
                        oninput={(event) => {
                          if (quotePending) return;
                          newQuoteDrafts = {
                            ...newQuoteDrafts,
                            [item.id]: {
                              ...newQuoteDraft,
                              tagsText: (event.currentTarget as HTMLInputElement).value,
                            },
                          };
                          clearNewQuoteError(item.id);
                        }}
                        class="input min-h-8 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                      <div class="flex flex-wrap items-center gap-1.5">
                        <button
                          type="submit"
                          data-save-new-book-quote={item.id}
                          disabled={quotePending}
                          aria-busy={quotePending}
                          class="btn btn-xs btn-reflow min-h-8 preset-filled-primary-500"
                        >Save quote</button>
                        <button
                          type="button"
                          data-cancel-new-book-quote={item.id}
                          disabled={quotePending}
                          class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                          onclick={() => void closeNewQuoteForm(item.id, true)}
                        >Cancel</button>
                      </div>
                    </form>
                  {/if}
                  {#if quoteActionErrors[item.id]}
                    <p
                      role="alert"
                      data-book-quotes-error={item.id}
                      class="border-t border-surface-300-700/50 px-3 py-2 text-xs font-medium leading-4 text-error-700-300"
                    >
                      {quoteActionErrors[item.id]}
                    </p>
                  {/if}
                </div>
              {/if}
            </div>
            {#if item.source === "goodreads_rss"}
              <p id={`read-date-rss-warning-${item.id}`} class="text-xs leading-4 text-surface-700-300">
                Synced from Goodreads RSS — future feed syncs may overwrite changes if Goodreads differs.
              </p>
            {/if}
            <div class="flex flex-wrap items-center gap-2 pt-0.5">
                <AssignToPromptControl
                  mode="read"
                  bookId={item.id}
                  bookTitle={item.title}
                  challenges={readingChallenges}
                  {profileId}
                  {activeView}
                  compact
                  onChallengesUpdated={onReadingChallengesUpdated}
                  onSuccess={announceActionSuccess}
                  onError={announceActionError}
                />
                <CopyCitationControl
                  book={item}
                  controlId={`history-${item.id}`}
                  compact
                  onSuccess={announceActionSuccess}
                  onError={announceActionError}
                />
            </div>
            <BookCustomFieldsSection
              bookType="read"
              bookId={item.id}
              bookTitle={item.title}
              definitions={customFieldDefinitions}
              initialValues={customFieldReadValues[String(item.id)]}
              {profileHeaders}
              onSaved={(nextValues) =>
                onReadCustomFieldValuesSaved?.(item.id, nextValues)}
            />
                </div>
              </BookDetailsModal>
            {/if}
          </div>
        </article>
      {/each}
    </div>
    {#if visibleReadingHistory.length < filteredReadingHistory.length}
      <div class="mt-5 flex justify-center"><button type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => { immediate = true; visibleCount += 30; }}><ArrowRight size={14} /> Load more books</button></div>
    {/if}
  {:else}
    <!-- With books to show, challenges live on the Stats tab. -->
    {#if synchronizedReadingHistory.length === 0}
      <div class="card mb-5 min-w-0 bg-surface-50-950/60 p-4 sm:p-5">
        <ReadingChallengesSection
          challenges={readingChallenges}
          shortlistBooks={challengeShortlistBooks}
          readBooks={readingHistory}
          defaultYear={activeGoalYear}
          {profileId}
          {activeView}
          onChallengesUpdated={onReadingChallengesUpdated}
          onSearchPrompt={onSearchChallengePrompt}
          onSuccess={announceActionSuccess}
          onError={announceActionError}
        />
      </div>
    {/if}
    <div class="card flex min-h-64 flex-col items-center justify-center gap-3 border-dashed bg-surface-50-950/60 p-8 text-center">
      <span class="grid size-12 place-items-center rounded-full preset-tonal-primary"><BookOpen size={22} /></span>
      <div>
        <h2 class="font-semibold text-surface-950-50">{hasActiveReadingHistoryFilter ? "No read books match these filters" : "No read books yet"}</h2>
        <p class="mt-1 max-w-md text-sm leading-6 text-surface-700-300">{hasActiveReadingHistoryFilter ? "Change the search, taste, rating, series, source, recommendations, owned, loan, hold, format, shelf, verification, condition, acquisition, recommender, mood, pace, setting, era, missing-metadata, or tag filter to see more books." : "Import a Goodreads, StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, or LibraryThing export in Settings, or add a Goodreads read-shelf feed, to see your reading history here."}</p>
        {#if hasActiveReadingHistoryFilter}
          <button
            type="button"
            data-clear-filters
            class="btn btn-sm btn-reflow mt-3 min-h-10 preset-filled-primary-500"
            onclick={resetAllReadingHistoryFilters}
          >
            Clear filters
          </button>
        {/if}
      </div>
    </div>
  {/if}
  </div>
  <DuplicateReviewModal
    open={duplicateReviewOpen}
    opener={duplicateReviewOpenerEl}
    {profileHeaders}
    onClose={() => {
      duplicateReviewOpen = false;
    }}
    onMerged={handleDuplicatesMerged}
    {announceActionSuccess}
    {announceActionError}
  />
  <SeriesBacklistModal
    open={seriesBacklistTarget !== null}
    seriesName={seriesBacklistTarget?.display_name ?? ""}
    seriesKey={seriesBacklistTarget?.series_key ?? ""}
    author={seriesBacklistTarget?.author ?? ""}
    missingVolumes={seriesBacklistTarget?.missing_volumes ?? []}
    localEntries={seriesBacklistTarget?.entries ?? []}
    opener={seriesBacklistOpenerEl}
    {profileHeaders}
    {announceActionError}
    onShortlistChanged={() => {
      void loadStartedSeries();
    }}
    onClose={() => {
      seriesBacklistTarget = null;
    }}
  />
</section>

<style>
  section :global(input[id^="read-date-"][aria-invalid="true"]),
  section :global(input[id^="new-readthrough-date-"][aria-invalid="true"]),
  section :global(input[id^="edit-completion-date-"][aria-invalid="true"]),
  section :global(textarea[id^="read-review-"][aria-invalid="true"]) {
    --tw-ring-color: var(--color-error-500);
    border-color: var(--color-error-500);
  }
</style>
