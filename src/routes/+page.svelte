<script lang="ts">
  import { fromAction } from "svelte/attachments";
  import { applyAction, deserialize, enhance, type SubmitFunction } from "$app/forms";
  import { fallbackBackupStatus } from "#lib/backup-status.js";
  import { goto, refreshAll } from "$app/navigation";
  import { page } from "$app/state";
  import { flushSync, onDestroy, onMount, tick, untrack } from "svelte";
  import { flip } from "svelte/animate";
  import { SvelteMap } from "svelte/reactivity";
  import { Tween } from "svelte/motion";
  import { cubicOut } from "svelte/easing";
  import { fade, fly, scale } from "svelte/transition";
  import {
    ArrowRight,
    AlarmClock,
    ArrowUpToLine,
    Bell,
    BookOpen,
    BookX,
    Bookmark,
    Check,
    ChevronDown,
    ChevronUp,
    CircleQuestionMark,
    CircleUserRound,
    Clock,
    Compass,
    Copy,
    Download,
    EllipsisVertical,
    ExternalLink,
    KeyRound,
    Library,
    Link2,
    ListOrdered,
    NotebookPen,
    Minus,
    Plus,
    Printer,
    RefreshCw,
    RotateCcwClock,
    Search,
    Settings2,
    Shuffle,
    SlidersHorizontal,
    Sparkles,
    Tag,
    ThumbsDown,
    TriangleAlert,
    Trophy,
    Upload,
    UserCheck,
    UserMinus,
    UserPlus,
    VolumeX,
    X,
  } from "@lucide/svelte";
  import BookCoverTrigger from "#lib/components/BookCoverTrigger.svelte";
  import ChipToggle from "#lib/components/ChipToggle.svelte";
  import DiscoverLoadMoreFooter from "#lib/components/DiscoverLoadMoreFooter.svelte";
  import FormField from "#lib/components/FormField.svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import LabeledSelect from "#lib/components/LabeledSelect.svelte";
  import LogoutMenuForm from "#lib/components/LogoutMenuForm.svelte";
  import PopoverDialog from "#lib/components/PopoverDialog.svelte";
  import ExternalLookupControl from "#lib/components/reader/ExternalLookupControl.svelte";
  import {
    getOpenLibraryAvailabilityBadge,
    isSafePreviewUrl,
    resolveBookCanonicalIsbn,
    shouldShowOpeningLine,
    type OpenLibraryAvailabilityItem,
    type OpenLibraryAvailabilityResponse,
  } from "#lib/openlibrary-availability.js";
  import CopyCitationControl from "#lib/components/reader/CopyCitationControl.svelte";
  import ExportReferencesControl from "#lib/components/reader/ExportReferencesControl.svelte";
  import BookRelationshipsControl from "#lib/components/reader/BookRelationshipsControl.svelte";
  import CustomListPicker from "#lib/components/reader/CustomListPicker.svelte";
  import CustomListsPanel from "#lib/components/reader/CustomListsPanel.svelte";
  import PrintableChecklistSheet from "#lib/components/reader/PrintableChecklistSheet.svelte";
  import {
    canOpenQuickJumpShortcut,
    type LibrarySearchItem,
  } from "#lib/library-search.js";
  import {
    normalizeBookRelationships,
    type BookRelationshipBookRef,
    type BookRelationshipRecord,
    showsBookRelationships,
  } from "#lib/book-relationships.js";
  import FilterSlot from "#lib/components/reader/FilterSlot.svelte";
  import {
    MAX_NEGATIVE_SIMILAR_SEEDS,
    MAX_POSITIVE_SIMILAR_SEEDS,
    formatSimilarSeedsKey,
    hasAnySimilarSeeds,
    resolveNormalizedSimilarSeeds,
    type NormalizedSimilarSeeds,
    type SimilarBookEntityType,
  } from "#lib/similar-seeds.js";
  import {
    SHORTLIST_FILTER_GROUPS,
    SHORTLIST_FILTER_IDS,
    loadShortlistFilters,
    saveShortlistFilters,
    type ShortlistFilterId,
  } from "#lib/shortlist-filters.js";
  import SavedViewsBar from "#lib/components/reader/SavedViewsBar.svelte";
  import {
    buildShortlistChecklistItems,
    copyChecklistMarkdown,
    createChecklistPrintController,
    formatChecklistMarkdown,
    formatShortlistFilterSummary,
  } from "#lib/printable-checklist.js";
  import {
    SHORTLIST_AGE_BUCKET_DEFINITIONS,
    matchesShortlistAgeBucket,
    type ShortlistAgeBucketFilter,
  } from "#lib/shortlist-age.js";
  import {
    SNOOZE_MONTHS_CHOICES,
    addMonthsIso,
    deferReasonSummary,
    deferralPresets,
    isBookDeferred,
    isOnActiveShortlist,
    localDayIso,
    normalizeDeferReason,
    normalizeDeferUntil,
    type DeferReason,
    type SnoozeMonths,
    type DeferReturnStatus,
    normalizeSnoozeMonths,
    snoozeLengthLabel,
  } from "#lib/deferrals.js";
  import { canonicalSeriesKey } from "#lib/muted-series.js";
  import {
    AUDIO_PLAYBACK_SPEED_PRESETS,
    DEFAULT_READING_SPEED_PREFERENCES,
    MAX_PAGES_PER_HOUR,
    MIN_PAGES_PER_HOUR,
    SHORTLIST_TIME_BUDGET_DEFINITIONS,
    formatPlaybackSpeed,
    loadReadingSpeedPreferences,
    matchesTimeBudgetBucket,
    saveReadingSpeedPreferences,
    type ReadingSpeedPreferences,
    type ShortlistTimeBudgetFilter,
  } from "#lib/reading-time.js";
  import {
    normalizeCustomLists,
    type CustomListSummary,
  } from "#lib/custom-lists.js";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import ThemePicker from "#lib/components/ThemePicker.svelte";
  import ToggleButtonGroup from "#lib/components/ToggleButtonGroup.svelte";
  import type { ApiTokenCopyStatus } from "#lib/api-token-clipboard.js";
  import {
    formatAudioDuration,
    normalizeAudioMinutes,
    parseAudioDurationInput,
  } from "#lib/audio-duration.js";
  import {
    BOOK_FORMAT_OPTIONS,
    formatBookFormatLabel,
    normalizeBookFormat,
    normalizeBookFormatFilter,
    type BookFormat,
    type BookFormatFilter,
  } from "#lib/book-format.js";
  import {
    MAX_BULK_CURATION_IDS,
    parseBulkTagInput,
    pruneBulkSelectionToVisible,
    type BulkCandidateEditResponse,
    type BulkCandidateRestoreItem,
  } from "#lib/bulk-curation.js";
  import {
    MAX_CONTRIBUTOR_CREDIT_LENGTH,
    normalizeContributorCredit,
  } from "#lib/reading-history-metadata.js";
  import {
    isBorrowedOrLentLoan,
    isLibraryHold,
    normalizeBookLoan,
    type BookHoldCheckoutInput,
    type BookLoan,
    type BookLoanInput,
  } from "#lib/book-loans.js";
  import BookLoanControls from "#lib/components/reader/BookLoanControls.svelte";
  import BookAwardControls from "#lib/components/reader/BookAwardControls.svelte";
  import BookCompanionLinksControl from "#lib/components/reader/BookCompanionLinksControl.svelte";
  import type { BookCompanionLink } from "#lib/book-companion-links.js";
  import BookComponentsControl from "#lib/components/reader/BookComponentsControl.svelte";
  import BookCoverPicker from "#lib/components/reader/BookCoverPicker.svelte";
  import { normalizeCoverUrl } from "#lib/cover-url.js";
  import BookShelfAcquisitionControls from "#lib/components/reader/BookShelfAcquisitionControls.svelte";
  import BookMoodPaceControls from "#lib/components/reader/BookMoodPaceControls.svelte";
  import {
    normalizeBookCopies,
    type BookCopy,
    type BookCopyInput,
    type BookCopySyncSummary,
  } from "#lib/book-copies.js";
  import {
    formatAwardBadgeText,
    HONOR_LEVEL_OPTIONS,
    matchesBookAwardFilter,
    MAX_AWARD_NAME_LENGTH,
    normalizeBookAward,
    normalizeBookAwards,
    normalizeHonorLevelFilter,
    type BookAward,
    type BookAwardInput,
    type HonorLevelFilter,
  } from "#lib/book-awards.js";
  import {
    normalizeBookComponents,
    type BookComponent,
    type BookComponentInput,
  } from "#lib/book-components.js";
  import {
    DEFAULT_MOOD_STRICTNESS,
    MOOD_OPTIONS,
    MOOD_STRICTNESS_OPTIONS,
    PACE_OPTIONS,
    formatMoodLabel,
    formatPaceLabel,
    matchesMoodsAndPaceFilter,
    moodStrictnessToSliderValue,
    normalizeMoodStrictness,
    normalizeMoods,
    normalizePace,
    normalizePaceFilter,
    scoreMoodPaceLength,
    sliderValueToMoodStrictness,
    type BookMood,
    type BookMoodPaceMetadata,
    type BookPace,
    type BookPaceFilter,
    type MoodStrictness,
  } from "#lib/mood-pace.js";
  import {
    COPY_CONDITION_LABELS,
    COPY_CONDITION_VALUES,
    MAX_RECOMMENDED_BY_LENGTH,
    MAX_SHELF_LOCATION_LENGTH,
    SHELF_FILTER_UNASSIGNED,
    collectDistinctMetadataValues,
    computeShelfAuditSummary,
    matchesCopyConditionFilter,
    matchesInventoryStatusFilter,
    matchesMetadataFilter,
    matchesShelfLocationFilter,
    normalizeAcquiredAt,
    normalizeAcquisitionSource,
    normalizeCopyCondition,
    normalizeInventoryStatus,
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
  import ShelfPathBrowser, {
    type ShelfRenameResult,
  } from "#lib/components/reader/ShelfPathBrowser.svelte";
  import {
    splitContributorCredit,
    buildFollowedAuthorKeySet,
    buildMutedAuthorKeySet,
    extractPrimaryFollowedAuthor,
    extractPrimaryMutedAuthor,
    findMatchedFollowedAuthor,
    isAuthorFollowed,
    isAuthorMuted,
  } from "#lib/muted-authors.js";
  import { formatReadingSourceProvider } from "#lib/reading-sources.js";
  import { actionResultMessage } from "#lib/action-result-message.js";
  import {
    compareBooksByReleaseAsc,
    formatSavedWaitTime,
    groupBooksByReleaseMonth,
    normalizeDiscoverSort,
    normalizeShortlistPosition,
    normalizeShortlistSort,
    parseReleaseDateParts,
    pickRandomShortlistBook,
    sortShortlistBooks,
    type DiscoverSort,
    type ShortlistSort,
  } from "#lib/shortlist-picker.js";
  import { librarrProblemLabel, librarrProblemsFirst } from "#lib/librarr.js";
  import {
    normalizeSavedFilterPresets,
    type SavedFilterPreset,
    type SavedFilterPresetFilters,
  } from "#lib/filter-presets.js";
  import {
    EMPTY_CATALOG_QUALITY,
    type CatalogQuality,
  } from "#lib/catalog-quality.js";
  import {
    createLogoutSubmit,
    createPendingActionSubmit,
    createUndoDecisionSubmit,
    type ActionResultLike,
  } from "#lib/reader-form-actions.js";
  import {
    createDiscoverSessionController,
    overlayDigestRunIds,
    reconcileDiscoverContentWarnings,
    reconcileDiscoverMutedAuthors,
    reconcileDiscoverMutedGenres,
    reconcileDiscoverMutedSeries,
    reconcileDiscoverWorkspaceReload,
    resolveLibrarrDownloadReconciliation,
    type DiscoverRunRetryMode,
  } from "#lib/discover-reconciliation.js";
  import {
    buildMutedGenreKeySet,
    canonicalGenreKey,
    extractMutedGenreEntry,
    isBookGenreMuted,
    isGenreMuted,
  } from "#lib/muted-genres.js";
  import { bookGenreValues, genreLabel } from "#lib/genres.js";
  import {
    CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE,
    MAX_CONTENT_WARNINGS_NOTE_LENGTH,
    extractContentWarningEntry,
    matchedContentWarnings,
    normalizeContentWarningMode,
    normalizeContentWarningsNote,
    type ContentWarningMode,
  } from "#lib/content-warnings.js";
  import {
    buildMutedSeriesMap,
    extractMutedSeriesEntry,
    isBookSeriesMuted,
  } from "#lib/muted-series.js";
  import {
    formatLocalIsoDate,
    compareRecentReadsOrder,
    resolveBrowserTimeZone,
    type DateOverridePatch,
  } from "#lib/reading-history-dates.js";
  import {
    CANDIDATE_NOTE_LENGTH_VALIDATION_MESSAGE,
    MAX_CANDIDATE_NOTE_LENGTH,
    normalizeCandidateNote,
  } from "#lib/reading-history-reviews.js";
  import {
    MAX_PERSONAL_TAGS,
    MAX_PERSONAL_TAG_LENGTH,
    addExcludedTagFilter,
    addIncludedTagFilter,
    addPersonalTag,
    arePersonalTagListsEqual,
    collectUniqueTags,
    matchesPersonalTagFilters,
    normalizePersonalTagFilterLists,
    normalizePersonalTags,
    removePersonalTag,
    replacePersonalTagInList,
    type TagDeleteResult,
    type TagRenameResult,
  } from "#lib/personal-tags.js";
  import { tokenForView } from "#lib/api-token-ui.js";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import {
    COMMON_COUNTRY_OPTIONS,
    COMMON_LANGUAGE_OPTIONS,
    MAX_COUNTRY_LENGTH,
    MAX_ORIGINAL_LANGUAGE_LENGTH,
    matchesWorldCoverageFilter,
    normalizeCountry,
    normalizeOriginalLanguage,
  } from "#lib/world-coverage.js";
  import {
    MISSING_METADATA_FIELD_OPTIONS,
    computeMetadataCompletenessSummary,
    matchesMissingMetadataFilter,
    type MissingMetadataFilter,
  } from "#lib/metadata-completeness.js";
  import {
    collectSettingFacetOptions,
    matchesSettingPeriodFilter,
    matchesSettingPlaceFilter,
    normalizeSettingFacets,
  } from "#lib/setting-facets.js";
  import {
    createNotificationChannels,
    type TransientNotice,
    type UndoBanner,
  } from "#lib/notification-channels.js";
  import {
    canDismissNotificationsOnEscape,
    resetStickyShellScrollTop,
    scrollIntoStickyShellView,
    stickyShell,
    stickyShellToast,
    syncStickyShell,
  } from "#lib/sticky-shell.js";
  import {
    isFocusableTarget,
    resolveFocusTarget,
    type FocusTarget,
  } from "#lib/actions/modal-focus.js";
  import {
    createActionJobCoordinator,
    createEmptyJobTrackerSnapshot,
    createJobTracker,
    extractQueuedJobIds,
    isUuidJobId,
    normalizeOverviewJobs,
    type JobTrackerSnapshot,
    type ScoreMutationFence,
  } from "#lib/job-tracker.js";
  import {
    captureRetryFocusContext,
    isDocumentFocusLost,
    reconcilePendingFocusAfterUpdate,
    reconcileRetryFocusAfterUpdate,
    resolvePendingActionFallback,
    type RetryFocusContext,
  } from "#lib/pending-focus.js";
  import {
    formatRecommendationStatus,
    formatUndoBannerStatus,
    type EmptyDiscoverState,
  } from "#lib/live-status.js";
  import {
    DNF_REASON_OPTIONS,
    MAX_DNF_STOPPED_AT_LENGTH,
    defaultDnfAffectsTaste,
    formatDnfReasonLabel,
    isRevisitLaterDnfBook,
    normalizeDnfAffectsTaste,
    normalizeDnfReason,
    normalizeDnfStoppedAt,
    type DnfReason,
  } from "#lib/dnf-reasons.js";
  import {
    motionDelay,
    motionDuration,
    motionScrollBehavior,
  } from "#lib/motion.js";
  import {
    createTelemetryClient,
    observeRecommendationVisibility,
  } from "#lib/telemetry.js";
  import {
    appendPagedBooks,
    applyBookStatusDeltas,
    applyCandidateEligibilityPatchToBook,
    buildDiscoverExcludeKey,
    buildDiscoverFilterKey,
    applyCandidateEligibilityToBookSlices,
    applyMergedReadHistory,
    applyReadHistoryDelta,
    applySourceEnabledToBookSlices,
    buildActiveWorkspaceReloadUrl,
    buildViewUrl,
    collectShortlistBookIds,
    computeShortlistTotalCount,
    countDistinctStatusBooks,
    createUrlNavigationController,
    isBookUpcomingRelease,
    isOneTimeSourceCompleted,
    isSeriesStarter,
    isShortlistBookStatus,
    matchesBookLength,
    matchesBookReleaseStatus,
    MAX_EXCLUDE_GENRES,
    MAX_INCLUDE_GENRES,
    MAX_PUBLICATION_YEAR,
    MIN_PUBLICATION_YEAR,
    normalizeBookLength,
    normalizeExcludeGenres,
    normalizeIncludeGenres,
    normalizeHydratedSlices,
    parseBookPublicationYear,
    readAuthorFamiliarity,
    readCountryFamiliarity,
    readPublicationYear,
    readReleaseStatus,
    readSearchMode,
    readSeriesMode,
    readUrlViewState,
    reconcilePagedBooks,
    reconcileUnknownBookDeltas,
    resolveNeededHydrationTarget,
    retainActiveUndoDetachedBooks,
    runPagedRecommendationsRequest,
    shouldNavigateForWorkspaceReload,
    shouldRefillDrainedSlice,
    shouldReloadForSourceToggle,
    shouldResetReadingHistoryAfterAction,
    splitOverviewBooks,
    type AuthorFamiliarity,
    type BookLengthBucket,
    type BookStatusDelta,
    type CountryFamiliarity,
    type DecisionFilter,
    type HydratedOverviewSlices,
    type HydrationTarget,
    type PagedRecommendationsQuery,
    type ReadHistoryDelta,
    type RecommendationsStatus,
    type ReleaseStatus,
    type SearchMode,
    type SemanticSearchMeta,
    type SeriesMode,
    type SimilarAnchor,
    type SliceRecommendationRunIds,
    type View,
  } from "#lib/page-state.js";
  import type { MappedOverviewSlicePayload } from "#lib/server/overview.js";
  import type { DigestDeliverySummary } from "#lib/digest-ui.js";
  import bookwardMark from "#lib/assets/bookward-mark.svg";
  import type {
    ReadingHistoryDeleteTarget,
    RestoredCandidateSummary,
  } from "#lib/reading-history-delete.js";
  import type { MergeReadResponse } from "#lib/reading-history-duplicates.js";
  import {
    getSharedRatingSession,
    removeCachedReadingHistoryItem,
    transformCachedReadingHistoryTags,
  } from "#lib/components/reader/shared-rating-session.js";
  import type {
    ActionDeltaPayload,
    ActionResponseData,
    FormState,
    MediaType,
    OptimisticChange,
    OptimisticContext,
    OptimisticFactory,
    PageBackupStatus,
    PageHistoryItem,
    PageProfile,
    PageSource,
    RemoveReadBookItem,
  } from "#lib/components/reader/types.js";
  import type AuthorBacklistModalType from "#lib/components/reader/AuthorBacklistModal.svelte";
  import type { ProfileRole } from "./api/authors/summary/+server.js";
  import type LibrarrModalType from "#lib/components/reader/LibrarrModal.svelte";
  import type LibrarySearchModalType from "#lib/components/reader/LibrarySearchModal.svelte";
  import type MarkReadModalType from "#lib/components/reader/MarkReadModal.svelte";
  import type ReadingHistoryPanelType from "#lib/components/reader/ReadingHistoryPanel.svelte";
  import AssignToPromptControl from "#lib/components/reader/AssignToPromptControl.svelte";
  import {
    matchesShortlistChallengeFilter,
    normalizeShortlistChallengeFilter,
    type CandidateChallengePrompt,
    type ChallengeShortlistOption,
    type ReadingChallenge,
    type ShortlistChallengeFilter,
  } from "#lib/reading-challenges.js";
  import type RemoveReadModalType from "#lib/components/reader/RemoveReadModal.svelte";
  import { SETTINGS_SECTION_TABS, type SettingsSectionId, type SettingsTab } from "#lib/settings-tabs.js";
  import type SettingsViewType from "#lib/components/reader/SettingsView.svelte";
  import type SourcesViewType from "#lib/components/reader/SourcesView.svelte";

  type FilterableView = "discover" | "saved" | "decisions";
  type NavItem = {
    id: View;
    label: string;
    icon: typeof Compass;
    shortLabel: string;
  };


  let { data, form } = $props();
  type PageBook = (typeof data.books)[number];
  const restoreFenced = $derived(Boolean(data.restoreFenced));
  const restoreFenceDetail = $derived(
    typeof data.restoreFenceDetail === "string" ? data.restoreFenceDetail : "",
  );
  function resolveServerDigestBooks(source: typeof data): PageBook[] | undefined {
    if (source.digestReview.requested) return source.digestReview.books;
    if (source.digestPreview?.requested) return source.digestPreview.books;
    return source.digestReview.books;
  }
  const initialSplitBooks = untrack(() => splitOverviewBooks(data.books));
  let workspaceDiscoverBooks = $state<PageBook[]>(initialSplitBooks.discoverBooks);
  let workspaceShortlistBooks = $state<PageBook[]>(initialSplitBooks.shortlistBooks);
  let workspaceDecisions = $state<PageBook[]>(untrack(() => data.decisions));
  let workspaceDigestBooks = $state<PageBook[] | undefined>(
    untrack(() => resolveServerDigestBooks(data)),
  );
  let detachedBooks = $state(new Map<number, PageBook>());
  let workspaceRecommendationGenres = $state<string[]>(
    untrack(() => data.recommendation_genres ?? []),
  );
  let workspaceDecisionGenres = $state<string[]>(
    untrack(() => data.decision_genres ?? []),
  );
  let workspacePreparation = $state(
    untrack(
      () =>
        data.preparation ?? {
          active: false,
          scanning: false,
          scoring: false,
        },
    ),
  );
  let workspacePriorDecisionCount = $state<number>(
    untrack(() => data.priorDecisionCount ?? 0),
  );
  const initialHydrated = untrack(() => normalizeHydratedSlices(data.hydrated));
  let hydratedSlices = $state<HydratedOverviewSlices>(initialHydrated);
  let workspaceShortlistCount = $state<number>(
    untrack(() =>
      typeof data.shortlistCount === "number"
        ? data.shortlistCount
        : initialSplitBooks.shortlistBooks.length,
    ),
  );
  let baselineShortlistIds = $state<ReadonlySet<number>>(
    untrack(() =>
      collectShortlistBookIds([
        initialSplitBooks.shortlistBooks,
        initialSplitBooks.discoverBooks,
        data.decisions,
        resolveServerDigestBooks(data) ?? [],
      ]),
    ),
  );
  let sliceHydrationErrors = $state<Record<HydrationTarget, string>>({
    discover: "",
    saved: "",
    decisions: "",
    settings: "",
  });
  let sliceHydrationRetrySeq = $state(0);
  let pendingSliceRetryFocus: {
    target: HydrationTarget;
    context: RetryFocusContext;
  } | null = null;
  let sliceHydrationAbortController: AbortController | null = null;
  let sliceHydrationGeneration = 0;
  let workspaceHistory = $state<PageHistoryItem[]>(untrack(() => data.history));
  let workspaceReadCount = $state<number>(untrack(() => data.readCount));
  let workspaceSources = $state<PageSource[]>(untrack(() => data.sources));
  let workspaceProfile = $state<PageProfile>(untrack(() => data.profile));
  let workspaceReadingChallenges = $state<ReadingChallenge[]>(
    untrack(() => data.readingChallenges ?? []),
  );
  let workspaceChallengeShortlistBooks = $state<ChallengeShortlistOption[]>(
    untrack(() => data.challengeShortlistBooks ?? []),
  );
  let readingChallengesHydrated = $state<boolean>(
    untrack(() => Boolean(data.readingChallengesLoaded)),
  );
  let readingChallengesLoading = false;
  let readingChallengesGeneration = 0;
  let readingChallengesAbortController: AbortController | null = null;
  let previousDataReadingChallenges = untrack(() => data.readingChallenges);
  let previousDataChallengeShortlistBooks = untrack(
    () => data.challengeShortlistBooks,
  );

  function handleReadingChallengesUpdated(payload: {
    challenges: ReadingChallenge[];
    shortlistBooks?: ChallengeShortlistOption[];
  }) {
    workspaceReadingChallenges = payload.challenges;
    readingChallengesHydrated = true;
    if (Array.isArray(payload.shortlistBooks)) {
      workspaceChallengeShortlistBooks = payload.shortlistBooks;
    }
  }
  const activeReadingChallenges = $derived(
    workspaceReadingChallenges.filter((challenge) => !challenge.archived),
  );
  const activeChallengePromptsByCandidateId = $derived.by(() => {
    const map = new Map<number, CandidateChallengePrompt[]>();
    for (const challenge of activeReadingChallenges) {
      for (const prompt of challenge.prompts) {
        if (prompt.candidate_id === null || prompt.candidate_id <= 0) continue;
        const list = map.get(prompt.candidate_id) ?? [];
        list.push({
          challenge_id: challenge.id,
          challenge_title: challenge.title,
          prompt_id: prompt.id,
          prompt_title: prompt.title,
        });
        map.set(prompt.candidate_id, list);
      }
    }
    return map;
  });
  function activeChallengePromptsForShortlistBook(
    book: PageBook,
  ): CandidateChallengePrompt[] {
    if (readingChallengesHydrated) {
      return activeChallengePromptsByCandidateId.get(book.id) ?? [];
    }
    return book.challenge_prompts ?? [];
  }

  async function hydrateReadingChallengesIfNeeded(options?: { force?: boolean }) {
    const force = Boolean(options?.force);
    if (!force && (readingChallengesHydrated || readingChallengesLoading)) return;
    if (force) {
      readingChallengesGeneration += 1;
      readingChallengesAbortController?.abort();
      readingChallengesAbortController = null;
    }
    readingChallengesLoading = true;
    const generation = readingChallengesGeneration;
    const controller = new AbortController();
    readingChallengesAbortController = controller;
    try {
      const response = await fetch("/api/challenges", {
        headers: profileHeaders,
        signal: controller.signal,
      });
      if (generation !== readingChallengesGeneration) return;
      if (!response.ok) return;
      const payload = (await response.json().catch(() => null)) as {
        challenges?: ReadingChallenge[];
        shortlist_books?: ChallengeShortlistOption[];
      } | null;
      if (generation !== readingChallengesGeneration) return;
      if (payload && Array.isArray(payload.challenges)) {
        workspaceReadingChallenges = payload.challenges;
        if (Array.isArray(payload.shortlist_books)) {
          workspaceChallengeShortlistBooks = payload.shortlist_books;
        }
        readingChallengesHydrated = true;
      }
    } catch {
      // Non-fatal: challenges will retry on next view switch or action.
    } finally {
      if (readingChallengesAbortController === controller) {
        readingChallengesAbortController = null;
        readingChallengesLoading = false;
      }
    }
  }
  let committedMutedAuthorKeys = new Set<string>(
    (untrack(() => data.profile.muted_authors) ?? []).map((entry) => entry.key),
  );
  let committedMutedSeriesKeys = new Set<string>(
    (untrack(() => data.profile.muted_series) ?? []).map((entry) => entry.key),
  );
  let committedMutedGenreKeys = new Set<string>(
    (untrack(() => data.profile.muted_genres) ?? []).map((entry) => entry.key),
  );
  let committedContentWarningTermKeys = new Set<string>(
    (untrack(() => data.profile.content_warning_terms) ?? []).map(
      (entry) => entry.key,
    ),
  );
  let committedContentWarningMode: ContentWarningMode =
    normalizeContentWarningMode(
      untrack(() => data.profile.content_warning_mode),
    );
  let workspaceBackupStatus = $state<PageBackupStatus | null>(
    untrack(() => data.backupStatus),
  );
  let hasLoadedCatalogQuality = $state<boolean>(
    untrack(() => Boolean(data.catalogQuality)),
  );
  let workspaceCatalogQuality = $state<CatalogQuality>(
    untrack(() => data.catalogQuality ?? EMPTY_CATALOG_QUALITY),
  );
  let workspaceDigestDeliveries = $state<DigestDeliverySummary[] | null>(
    untrack(() => data.digestDeliveries ?? null),
  );
  let localScanningQueued = $state(false);
  const initialUrlState = untrack(() =>
    readUrlViewState(
      page.shallow?.url ?? page.url,
      data.digestReview.requested,
    ),
  );
  let activeView = $state<View>(
    untrack(() => (data.restoreFenced ? "settings" : initialUrlState.view)),
  );
  let settingsTab = $state<SettingsTab>("library");
  let backupRecoverySection = $state<HTMLElement | null>(null);
  let wasRestoreFenced = untrack(() => Boolean(data.restoreFenced));
  let catalogPollerControls: {
    reset: () => void;
    abortInFlight: () => void;
  } | null = null;
  let SourcesViewComponent = $state<typeof SourcesViewType | null>(
    untrack(() => data.initialSourcesView ?? null),
  );
  let SettingsViewComponent = $state<typeof SettingsViewType | null>(
    untrack(() => data.initialSettingsView ?? null),
  );
  let ReadingHistoryPanelComponent = $state<
    typeof ReadingHistoryPanelType | null
  >(null);
  let MarkReadModalComponent = $state<typeof MarkReadModalType | null>(null);
  let AuthorBacklistModalComponent = $state<typeof AuthorBacklistModalType | null>(null);
  let LibrarrModalComponent = $state<typeof LibrarrModalType | null>(null);
  let LibrarySearchModalComponent = $state<typeof LibrarySearchModalType | null>(null);
  let RemoveReadModalComponent = $state<typeof RemoveReadModalType | null>(null);
  type AuthorModalTarget = { author: string; key?: string | null; role: ProfileRole };
  let authorModalTarget = $state<AuthorModalTarget | null>(null);
  let authorModalOpener = $state<Element | null>(null);
  let authorModalChunkError = $state("");
  let authorModalChunkErrorTarget = $state<AuthorModalTarget | null>(null);
  let authorModalChunkErrorOpener = $state<Element | null>(null);
  let authorModalOpenRequestId = 0;

  let sourcesViewPromise: Promise<typeof SourcesViewType> | null = null;
  let settingsViewPromise: Promise<typeof SettingsViewType> | null = null;
  let readingHistoryPanelPromise: Promise<typeof ReadingHistoryPanelType> | null =
    null;
  let markReadModalPromise: Promise<typeof MarkReadModalType> | null = null;
  let authorBacklistModalPromise: Promise<typeof AuthorBacklistModalType> | null = null;
  let librarrModalPromise: Promise<typeof LibrarrModalType> | null = null;
  let librarySearchModalPromise: Promise<typeof LibrarySearchModalType> | null = null;

  function loadSourcesView() {
    if (SourcesViewComponent) return Promise.resolve(SourcesViewComponent);
    sourcesViewPromise ??= import("#lib/components/reader/SourcesView.svelte")
      .then((mod) => {
        const hadFocus = typeof document !== "undefined" && !isFocusLost();
        SourcesViewComponent = mod.default;
        if (hadFocus) {
          void tick().then(() => {
            if (activeView === "sources" && isFocusLost()) {
              resolveFocusTarget(["[data-view-heading]"])?.focus({
                preventScroll: true,
              });
            }
          });
        }
        return mod.default;
      })
      .catch((error) => {
        sourcesViewPromise = null;
        throw error;
      });
    return sourcesViewPromise;
  }

  function loadSettingsView() {
    if (SettingsViewComponent) return Promise.resolve(SettingsViewComponent);
    settingsViewPromise ??= import("#lib/components/reader/SettingsView.svelte")
      .then((mod) => {
        const hadFocus = typeof document !== "undefined" && !isFocusLost();
        SettingsViewComponent = mod.default;
        if (hadFocus) {
          void tick().then(() => {
            if (
              activeView === "settings" &&
              !pendingSettingsSectionId &&
              !restoreFenced &&
              isFocusLost()
            ) {
              resolveFocusTarget(["[data-view-heading]"])?.focus({
                preventScroll: true,
              });
            }
          });
        }
        return mod.default;
      })
      .catch((error) => {
        settingsViewPromise = null;
        throw error;
      });
    return settingsViewPromise;
  }

  function loadReadingHistoryPanel() {
    if (ReadingHistoryPanelComponent) {
      return Promise.resolve(ReadingHistoryPanelComponent);
    }
    readingHistoryPanelPromise ??= import(
      "#lib/components/reader/ReadingHistoryPanel.svelte"
    )
      .then((mod) => {
        ReadingHistoryPanelComponent = mod.default;
        return mod.default;
      })
      .catch((error) => {
        readingHistoryPanelPromise = null;
        throw error;
      });
    return readingHistoryPanelPromise;
  }

  function loadMarkReadModal() {
    if (MarkReadModalComponent) return Promise.resolve(MarkReadModalComponent);
    markReadModalPromise ??= import(
      "#lib/components/reader/MarkReadModal.svelte"
    )
      .then((mod) => {
        MarkReadModalComponent = mod.default;
        return mod.default;
      })
      .catch((error) => {
        markReadModalPromise = null;
        throw error;
      });
    return markReadModalPromise;
  }

  function loadAuthorBacklistModal() {
    if (AuthorBacklistModalComponent) {
      return Promise.resolve(AuthorBacklistModalComponent);
    }
    authorBacklistModalPromise ??= import(
      "#lib/components/reader/AuthorBacklistModal.svelte"
    )
      .then((mod) => {
        AuthorBacklistModalComponent = mod.default;
        return mod.default;
      })
      .catch((error) => {
        authorBacklistModalPromise = null;
        throw error;
      });
    return authorBacklistModalPromise;
  }

  function openAuthorBacklistModal(
    authorName: string,
    opener?: Element | null,
    key?: string | null,
    role: ProfileRole = "author",
  ) {
    const cleanedAuthor = authorName.trim();
    const cleanedKey = key?.trim() ?? "";
    if (!cleanedAuthor && !cleanedKey) return;
    const target: AuthorModalTarget = {
      author: cleanedAuthor,
      key: cleanedKey || null,
      role,
    };
    const resolvedOpener =
      opener ?? (typeof document !== "undefined" ? document.activeElement : null);
    authorModalChunkError = "";
    authorModalChunkErrorTarget = null;
    authorModalChunkErrorOpener = null;
    const requestId = ++authorModalOpenRequestId;
    if (AuthorBacklistModalComponent) {
      authorModalOpener = resolvedOpener;
      authorModalTarget = target;
      return;
    }
    authorModalTarget = null;
    authorModalOpener = null;
    void loadAuthorBacklistModal()
      .then(() => {
        if (requestId !== authorModalOpenRequestId) return;
        authorModalChunkError = "";
        authorModalChunkErrorTarget = null;
        authorModalChunkErrorOpener = null;
        authorModalOpener = resolvedOpener;
        authorModalTarget = target;
      })
      .catch(async () => {
        if (requestId !== authorModalOpenRequestId) return;
        authorModalTarget = null;
        authorModalOpener = null;
        authorModalChunkErrorTarget = target;
        authorModalChunkErrorOpener = resolvedOpener;
        authorModalChunkError =
          target.role === "author"
            ? "Author backlist could not be loaded."
            : "Contributor profile could not be loaded.";
        announceActionError(authorModalChunkError);
        await tick();
        if (requestId !== authorModalOpenRequestId) return;
        restoreAuthorModalTriggerFocus(resolvedOpener);
      });
  }

  function retryAuthorBacklistModal() {
    if (!authorModalChunkErrorTarget) return;
    const target = authorModalChunkErrorTarget;
    const savedOpener = isFocusableTarget(authorModalChunkErrorOpener)
      ? authorModalChunkErrorOpener
      : null;
    openAuthorBacklistModal(target.author, savedOpener, target.key, target.role);
  }

  function closeAuthorBacklistModal() {
    authorModalOpenRequestId += 1;
    authorModalTarget = null;
    authorModalOpener = null;
  }

  function openContributorProfile(
    role: ProfileRole,
    name: string,
    opener?: Element | null,
  ) {
    openAuthorBacklistModal(name, opener, null, role);
  }

  // Close the profile before Book Details, so focus steps back through both
  // openers instead of being lost with the chip that opened the profile.
  function leaveProfile(next: () => void) {
    flushSync(closeAuthorBacklistModal);
    leaveBookDetails(next);
  }

  function filterAuthorInView(
    target: "discover" | "saved" | "decisions" | "history",
    authorName: string,
  ) {
    const cleaned = authorName.trim();
    if (!cleaned) return;
    if (target === "history") {
      go("decisions", "read");
      setSearchForView("decisions", cleaned);
      return;
    }
    if (target === "decisions") {
      clearFiltersForView("decisions");
      go("decisions", "all");
      setSearchForView("decisions", cleaned);
      return;
    }
    clearFiltersForView(target);
    go(target);
    setSearchForView(target, cleaned);
  }

  function loadLibrarrModal() {
    if (LibrarrModalComponent) return Promise.resolve(LibrarrModalComponent);
    librarrModalPromise ??= import("#lib/components/reader/LibrarrModal.svelte")
      .then((mod) => {
        LibrarrModalComponent = mod.default;
        return mod.default;
      })
      .catch((error) => {
        librarrModalPromise = null;
        throw error;
      });
    return librarrModalPromise;
  }

  const ResolvedSourcesView = $derived(
    SourcesViewComponent ?? data.initialSourcesView ?? null,
  );
  const ResolvedSettingsView = $derived(
    SettingsViewComponent ?? data.initialSettingsView ?? null,
  );

  let sourcesChunkLoading = $state(false);
  let sourcesChunkError = $state("");
  let settingsChunkLoading = $state(false);
  let settingsChunkError = $state("");
  let pendingSettingsSectionId = $state<SettingsSectionId | null>(null);
  let readingHistoryChunkLoading = $state(false);
  let readingHistoryChunkError = $state("");

  let librarrChunkLoadingBookId = $state<number | null>(null);
  let librarrChunkError = $state("");
  let librarrChunkErrorBook = $state<{
    id: number;
    title: string;
    author: string;
  } | null>(null);
  let librarrOpenRequestId = 0;

  let markReadChunkLoadingBookId = $state<number | null>(null);
  let markReadChunkError = $state("");
  let markReadChunkErrorRequest = $state<{
    book: PageBook;
    historical: boolean;
  } | null>(null);
  let markReadOpenRequestId = 0;

  let markReadBook = $state<PageBook | null>(null);
  let markReadInitialHistorical = $state(false);
  let markReadError = $state("");
  let markReadFieldErrors = $state<Record<string, string>>({});
  let markReadOpener = $state<Element | null>(null);
  let removeReadItem = $state<RemoveReadBookItem | null>(null);
  let removeReadSurface = $state<"history" | "recent">("history");
  let removeReadTargetStatus = $state<ReadingHistoryDeleteTarget>("discover");
  let removeReadNextFocusId = $state<number | null>(null);
  let removeReadOpener = $state<Element | null>(null);
  let removeReadPending = $state(false);
  let removeReadError = $state("");
  let removeReadRestoreFocus = $state(true);
  let todayIsoDate = $state(formatLocalIsoDate());
  let browserTimeZone = $state(resolveBrowserTimeZone());
  const discoverPanel = new Tween(0, { easing: cubicOut });
  const discoverPanelOpen = $derived(discoverPanel.target === 1);

  let discoverSearch = $state(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? (initialUrlState.searchQuery ?? "")
        : "",
    ),
  );
  let discoverSearchMode = $state<SearchMode>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? readSearchMode(initialUrlState.searchMode)
        : "literal",
    ),
  );
  let savedSearch = $state(
    untrack(() =>
      initialUrlState.view === "saved"
        ? (initialUrlState.searchQuery ?? "")
        : "",
    ),
  );
  let savedSearchMode = $state<SearchMode>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? readSearchMode(initialUrlState.searchMode)
        : "literal",
    ),
  );
  let decisionsSearch = $state("");
  let discoverGenres = $state<string[]>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? normalizeIncludeGenres(
            initialUrlState.genres ??
              (initialUrlState.genre ? [initialUrlState.genre] : []),
          )
        : [],
    ),
  );
  let discoverLength = $state<BookLengthBucket>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? normalizeBookLength(initialUrlState.length)
        : "",
    ),
  );
  let discoverExcludedGenres = $state<string[]>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? [...(initialUrlState.excludeGenres ?? [])]
        : [],
    ),
  );
  let discoverPublishedAfterInput = $state<string>(
    untrack(() =>
      initialUrlState.view === "discover" &&
      !initialUrlState.digestMode &&
      initialUrlState.publishedAfter != null
        ? String(initialUrlState.publishedAfter)
        : "",
    ),
  );
  let discoverPublishedBeforeInput = $state<string>(
    untrack(() =>
      initialUrlState.view === "discover" &&
      !initialUrlState.digestMode &&
      initialUrlState.publishedBefore != null
        ? String(initialUrlState.publishedBefore)
        : "",
    ),
  );
  let discoverSeriesMode = $state<SeriesMode>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? readSeriesMode(initialUrlState.seriesMode)
        : "all",
    ),
  );
  let discoverAuthorFamiliarity = $state<AuthorFamiliarity>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? readAuthorFamiliarity(initialUrlState.authorFamiliarity)
        : "all",
    ),
  );
  let discoverReleaseStatus = $state<ReleaseStatus>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? readReleaseStatus(initialUrlState.releaseStatus)
        : "all",
    ),
  );
  let discoverAward = $state(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? (initialUrlState.award ?? "")
        : "",
    ),
  );
  let discoverHonorLevel = $state<HonorLevelFilter>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? normalizeHonorLevelFilter(initialUrlState.honorLevel)
        : "",
    ),
  );
  let discoverSort = $state<DiscoverSort>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? normalizeDiscoverSort(initialUrlState.discoverSort)
        : "score",
    ),
  );
  let discoverSourceId = $state<number | null>(
    untrack(() => initialUrlState.discoverSourceId),
  );
  const initialResolvedSimilarSeeds = untrack(() =>
    resolveNormalizedSimilarSeeds({
      similarToRead: initialUrlState.similarToRead,
      similarToCandidate: initialUrlState.similarToCandidate,
      similarToList: initialUrlState.similarToList,
      similarToReads: initialUrlState.similarToReads,
      similarToCandidates: initialUrlState.similarToCandidates,
      notSimilarToReads: initialUrlState.notSimilarToReads,
      notSimilarToCandidates: initialUrlState.notSimilarToCandidates,
    }),
  );
  let similarToRead = $state<number | null>(
    initialResolvedSimilarSeeds.similarToReads[0] ?? null,
  );
  let similarToCandidate = $state<number | null>(
    initialResolvedSimilarSeeds.similarToCandidates[0] ?? null,
  );
  let similarToList = $state<number | null>(
    initialResolvedSimilarSeeds.similarToList,
  );
  let similarToReads = $state<number[]>([
    ...initialResolvedSimilarSeeds.similarToReads,
  ]);
  let similarToCandidates = $state<number[]>([
    ...initialResolvedSimilarSeeds.similarToCandidates,
  ]);
  let notSimilarToReads = $state<number[]>([
    ...initialResolvedSimilarSeeds.notSimilarToReads,
  ]);
  let notSimilarToCandidates = $state<number[]>([
    ...initialResolvedSimilarSeeds.notSimilarToCandidates,
  ]);
  const similarSeedLabels = new SvelteMap<
    string,
    { title: string; author: string }
  >();
  let similarAddPickerOpen = $state(false);
  let similarAddMode = $state<"positive" | "negative">("positive");
  let similarAddQuery = $state("");
  let similarAddRemoteResults = $state<
    Array<{
      entityType: SimilarBookEntityType;
      entityId: number;
      title: string;
      author: string;
    }>
  >([]);
  let similarAddRemoteLoading = $state(false);
  let similarAddRemoteError = $state("");
  let similarAddHistory = $state.raw<
    Array<{ id: number; title: string; author: string }>
  >([]);
  let similarAddHistoryLoading = $state(false);
  let similarAddHistoryError = $state("");
  let similarAddHistoryAbortController: AbortController | null = null;
  let similarAddAbortController: AbortController | null = null;
  let similarAddDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let savedGenres = $state<string[]>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeIncludeGenres(
            initialUrlState.genres ??
              (initialUrlState.genre ? [initialUrlState.genre] : []),
          )
        : [],
    ),
  );
  const initialSavedTagFilters = untrack(() =>
    initialUrlState.view === "saved"
      ? normalizePersonalTagFilterLists(
          initialUrlState.tags ??
            initialUrlState.savedTags ??
            (initialUrlState.tag ?? initialUrlState.savedTag
              ? [initialUrlState.tag ?? initialUrlState.savedTag ?? ""]
              : []),
          initialUrlState.excludeTags ?? initialUrlState.savedExcludeTags,
        )
      : { tags: [], excludeTags: [] },
  );
  let savedSelectedTags = $state<string[]>(initialSavedTagFilters.tags);
  let savedExcludedTags = $state<string[]>(initialSavedTagFilters.excludeTags);
  let savedOwnedOnly = $state(
    untrack(() =>
      initialUrlState.view === "saved"
        ? Boolean(initialUrlState.ownedOnly ?? initialUrlState.savedOwnedOnly)
        : false,
    ),
  );
  let savedBookFormat = $state<BookFormatFilter>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeBookFormatFilter(
            initialUrlState.bookFormat ?? initialUrlState.savedBookFormat,
          )
        : "",
    ),
  );
  let savedChallengeFilter = $state<ShortlistChallengeFilter>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeShortlistChallengeFilter(
            initialUrlState.challengeFilter ?? initialUrlState.savedChallengeFilter,
          )
        : "",
    ),
  );
  const savedChallengeFilterMissingId = $derived(
    savedChallengeFilter !== "" &&
      savedChallengeFilter !== "any" &&
      savedChallengeFilter !== "none" &&
      !activeReadingChallenges.some(
        (challenge) => String(challenge.id) === savedChallengeFilter,
      ),
  );
  let savedOnLoanOnly = $state(
    untrack(() =>
      initialUrlState.view === "saved"
        ? Boolean(initialUrlState.onLoanOnly ?? initialUrlState.savedOnLoanOnly)
        : false,
    ),
  );
  let savedOnHoldOnly = $state(
    untrack(() =>
      initialUrlState.view === "saved"
        ? Boolean(initialUrlState.onHoldOnly ?? initialUrlState.savedOnHoldOnly)
        : false,
    ),
  );
  let savedMoods = $state<BookMood[]>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeMoods(initialUrlState.moods ?? initialUrlState.savedMoods)
        : [],
    ),
  );
  const initialWorldFilters = (view: "discover" | "saved") =>
    untrack(() =>
      initialUrlState.view === view && !initialUrlState.digestMode
        ? initialUrlState
        : null,
    );
  let discoverTranslatedOnly = $state(
    Boolean(initialWorldFilters("discover")?.translatedOnly),
  );
  let discoverOriginalLanguage = $state(
    initialWorldFilters("discover")?.originalLanguage ?? "",
  );
  let discoverCountry = $state(initialWorldFilters("discover")?.country ?? "");
  let discoverCountryFamiliarity = $state<CountryFamiliarity>(
    readCountryFamiliarity(initialWorldFilters("discover")?.countryFamiliarity),
  );
  let discoverSettingPlace = $state(
    initialWorldFilters("discover")?.settingPlace ?? "",
  );
  let discoverSettingPeriod = $state(
    initialWorldFilters("discover")?.settingPeriod ?? "",
  );
  let savedTranslatedOnly = $state(
    Boolean(initialWorldFilters("saved")?.translatedOnly),
  );
  let savedOriginalLanguage = $state(
    initialWorldFilters("saved")?.originalLanguage ?? "",
  );
  let savedCountry = $state(initialWorldFilters("saved")?.country ?? "");
  let savedCountryFamiliarity = $state<CountryFamiliarity>(
    readCountryFamiliarity(initialWorldFilters("saved")?.countryFamiliarity),
  );
  const readCountriesForFilter = $derived.by(() => {
    const countries = new Set<string>();
    for (const rawCountry of data.read_countries ?? []) {
      const normalized = normalizeCountry(rawCountry);
      if (normalized) {
        countries.add(normalized.toLowerCase());
      }
    }
    for (const item of workspaceHistory) {
      const normalized = normalizeCountry(item.country);
      if (normalized) {
        countries.add(normalized.toLowerCase());
      }
    }
    return countries;
  });
  let savedSettingPlace = $state(
    initialWorldFilters("saved")?.settingPlace ?? "",
  );
  let savedSettingPeriod = $state(
    initialWorldFilters("saved")?.settingPeriod ?? "",
  );
  let savedPace = $state<BookPaceFilter>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizePaceFilter(initialUrlState.pace ?? initialUrlState.savedPace)
        : "",
    ),
  );
  let savedMoodStrictness = $state<MoodStrictness>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeMoodStrictness(
            initialUrlState.moodStrictness ?? initialUrlState.savedMoodStrictness,
          )
        : DEFAULT_MOOD_STRICTNESS,
    ),
  );
  let discoverMoods = $state<BookMood[]>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? normalizeMoods(initialUrlState.moods ?? initialUrlState.discoverMoods)
        : [],
    ),
  );
  let discoverPace = $state<BookPaceFilter>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? normalizePaceFilter(
            initialUrlState.pace ?? initialUrlState.discoverPace,
          )
        : "",
    ),
  );
  let discoverMoodStrictness = $state<MoodStrictness>(
    untrack(() =>
      initialUrlState.view === "discover" && !initialUrlState.digestMode
        ? normalizeMoodStrictness(
            initialUrlState.moodStrictness ??
              initialUrlState.discoverMoodStrictness,
          )
        : DEFAULT_MOOD_STRICTNESS,
    ),
  );
  const discoverMoodsKey = $derived(discoverMoods.join(","));
  const discoverEffectiveMoodStrictness = $derived<MoodStrictness | undefined>(
    discoverMoods.length > 0 ||
      discoverPace !== "" ||
      discoverMoodStrictness !== DEFAULT_MOOD_STRICTNESS
      ? discoverMoodStrictness
      : undefined,
  );
  let savedShelfLocationFilter = $state("");
  let savedShelfLocationFilterMode = $state<"substring" | "branch">(
    "substring",
  );
  let shortlistShelfBrowserOpen = $state(false);
  let savedInventoryStatusFilter = $state<InventoryStatusFilter>("all");
  let savedCopyConditionFilter = $state("");
  let savedAcquisitionSourceFilter = $state("");
  let savedRecommendedByFilter = $state("");
  let savedAgeBucket = $state<ShortlistAgeBucketFilter>("");
  let savedTimeBudget = $state<ShortlistTimeBudgetFilter>("");
  let savedMissingMetadata = $state<MissingMetadataFilter>("");
  let detailsBookId = $state<number | null>(null);
  let detailsBookIndex = 0;
  // Lists, saved views and export share one spot below the header, so only
  // one of them is open at a time.
  type ShortlistPanel = "lists" | "views" | "export";
  let shortlistPanel = $state<ShortlistPanel | null>(null);
  let shortlistFilterMenuOpen = $state(false);
  // Filters the reader chose to keep visible, remembered per profile.
  let pinnedShortlistFilters = $state<ShortlistFilterId[]>([]);
  // Filters switched on by a link or saved view stay visible until
  // cleared, so an input never disappears while someone is editing it.
  let usedShortlistFilters = $state<ShortlistFilterId[]>([]);
  const activeShortlistFilters = $derived.by(() => {
    const active: Record<ShortlistFilterId, boolean> = {
      exclude_genre: savedExcludedGenres.length > 0,
      tags: savedSelectedTags.length > 0 || savedExcludedTags.length > 0,
      year: Boolean(savedPublishedAfterInput || savedPublishedBeforeInput),
      series: savedSeriesMode !== "all",
      author: savedAuthorFamiliarity !== "all",
      release: savedReleaseStatus !== "all",
      awards: savedAward !== "" || savedHonorLevel !== "",
      origin:
        savedTranslatedOnly ||
        savedOriginalLanguage !== "" ||
        savedCountry !== "" ||
        savedCountryFamiliarity !== "all",
      setting: savedSettingPlace !== "" || savedSettingPeriod !== "",
      pace: savedPace !== "",
      moods: savedMoods.length > 0,
      waiting: savedAgeBucket !== "",
      finish: savedTimeBudget !== "",
      format: savedBookFormat !== "",
      availability: savedOwnedOnly || savedOnLoanOnly || savedOnHoldOnly,
      challenge: savedChallengeFilter !== "",
      shelf:
        savedShelfLocationFilter !== "" ||
        savedInventoryStatusFilter !== "all" ||
        savedCopyConditionFilter !== "",
      acquired: savedAcquisitionSourceFilter !== "",
      recommended: savedRecommendedByFilter !== "",
      missing: savedMissingMetadata !== "",
    };
    return SHORTLIST_FILTER_IDS.filter((id) => active[id]);
  });
  $effect(() => {
    const added = activeShortlistFilters.filter(
      (id) => !usedShortlistFilters.includes(id),
    );
    if (added.length > 0) usedShortlistFilters = [...usedShortlistFilters, ...added];
  });
  let readingSpeedPreferences = $state<ReadingSpeedPreferences>({
    ...DEFAULT_READING_SPEED_PREFERENCES,
  });
  const audioSpeedOptions = $derived(
    [
      ...new Set<number>([
        ...AUDIO_PLAYBACK_SPEED_PRESETS,
        readingSpeedPreferences.audioPlaybackSpeed,
      ]),
    ].sort((a, b) => a - b),
  );
  const readingSpeedProfileId = $derived(data.user?.profile_id);
  $effect(() => {
    readingSpeedPreferences = loadReadingSpeedPreferences(readingSpeedProfileId);
    pinnedShortlistFilters = loadShortlistFilters(readingSpeedProfileId);
  });
  let savedLength = $state<BookLengthBucket>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeBookLength(initialUrlState.length)
        : "",
    ),
  );
  let savedExcludedGenres = $state<string[]>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? [...(initialUrlState.excludeGenres ?? [])]
        : [],
    ),
  );
  let savedPublishedAfterInput = $state<string>(
    untrack(() =>
      initialUrlState.view === "saved" && initialUrlState.publishedAfter != null
        ? String(initialUrlState.publishedAfter)
        : "",
    ),
  );
  let savedPublishedBeforeInput = $state<string>(
    untrack(() =>
      initialUrlState.view === "saved" && initialUrlState.publishedBefore != null
        ? String(initialUrlState.publishedBefore)
        : "",
    ),
  );
  let savedSeriesMode = $state<SeriesMode>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? readSeriesMode(initialUrlState.seriesMode)
        : "all",
    ),
  );
  let savedAuthorFamiliarity = $state<AuthorFamiliarity>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? readAuthorFamiliarity(initialUrlState.authorFamiliarity)
        : "all",
    ),
  );
  let savedReleaseStatus = $state<ReleaseStatus>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? readReleaseStatus(initialUrlState.releaseStatus)
        : "all",
    ),
  );
  let savedAward = $state(
    untrack(() =>
      initialUrlState.view === "saved" ? (initialUrlState.award ?? "") : "",
    ),
  );
  let savedHonorLevel = $state<HonorLevelFilter>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeHonorLevelFilter(initialUrlState.honorLevel)
        : "",
    ),
  );
  let decisionsGenre = $state("");
  let shortlistSort = $state<ShortlistSort>(
    untrack(() =>
      initialUrlState.view === "saved"
        ? normalizeShortlistSort(initialUrlState.shortlistSort)
        : "score",
    ),
  );
  let spotlightBookId = $state<number | null>(null);
  let spotlightSeenIds = new Set<number>();
  let spotlightPickAnnouncement = $state("");
  let spotlightPickAnnouncementSeq = $state(0);
  let highlightedShortlistCardId = $state<number | null>(null);
  let highlightedShortlistCardTimer: ReturnType<typeof setTimeout> | null = null;
  let pickOneButtonEl = $state<HTMLButtonElement | null>(null);
  let spotlightHeadingEl = $state<HTMLHeadingElement | null>(null);
  let profileMenuOpen = $state(false);
  let expandedRecommendationDetails = $state(new Set<number>());
  let openReadMenuId = $state<number | null>(null);
  let pendingSettingsAnchorId = $state<SettingsSectionId | null>(null);
  const DISCOVER_PAGE_SIZE = 8;
  const DECISION_PAGE_SIZE = 24;
  const FILTER_DEBOUNCE_MS = 180;
  let discoverVisibleCount = $state(DISCOVER_PAGE_SIZE);
  let activeRunIdOverride = $state<string | null>(null);
  const activeRunId = $derived(
    activeRunIdOverride ?? (data.recommendation_run_id ?? ""),
  );
  type DiscoverSourceNotice = {
    reason: "paused" | "missing";
    source_id: number;
    label: string | null;
  };
  const initialDiscoverSourceId = initialUrlState.discoverSourceId;
  const initialSimilarToRead = initialResolvedSimilarSeeds.similarToReads[0] ?? null;
  const initialSimilarToCandidate =
    initialResolvedSimilarSeeds.similarToCandidates[0] ?? null;
  const initialSimilarToList = initialResolvedSimilarSeeds.similarToList;
  const initialSimilarToReads = initialResolvedSimilarSeeds.similarToReads;
  const initialSimilarToCandidates =
    initialResolvedSimilarSeeds.similarToCandidates;
  const initialNotSimilarToReads =
    initialResolvedSimilarSeeds.notSimilarToReads;
  const initialNotSimilarToCandidates =
    initialResolvedSimilarSeeds.notSimilarToCandidates;
  const initialSimilarFilterKey = formatSimilarSeedsKey(
    initialResolvedSimilarSeeds,
  );
  const initialDiscoverExcludeGenres =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? (initialUrlState.excludeGenres ?? [])
      : [];
  const initialDiscoverExcludeKey = buildDiscoverExcludeKey(
    initialDiscoverExcludeGenres,
  );
  const initialDiscoverPublishedAfter =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? (initialUrlState.publishedAfter ?? null)
      : null;
  const initialDiscoverPublishedBefore =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? (initialUrlState.publishedBefore ?? null)
      : null;
  const initialDiscoverYearKey = `${initialDiscoverPublishedAfter ?? ""}:${initialDiscoverPublishedBefore ?? ""}`;
  const initialDiscoverLength: BookLengthBucket =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizeBookLength(initialUrlState.length)
      : "";
  const initialDiscoverSearch =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? (initialUrlState.searchQuery ?? "")
      : "";
  const initialDiscoverGenres =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizeIncludeGenres(
          initialUrlState.genres ??
            (initialUrlState.genre ? [initialUrlState.genre] : []),
        )
      : [];
  const initialDiscoverGenre = initialDiscoverGenres[0] ?? "";
  const initialDiscoverSeriesMode: SeriesMode =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readSeriesMode(initialUrlState.seriesMode)
      : "all";
  const initialDiscoverSeriesKey =
    initialDiscoverSeriesMode !== "all" ? initialDiscoverSeriesMode : "";
  const initialDiscoverAuthorFamiliarity: AuthorFamiliarity =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readAuthorFamiliarity(initialUrlState.authorFamiliarity)
      : "all";
  const initialDiscoverAuthorFamiliarityKey =
    initialDiscoverAuthorFamiliarity !== "all"
      ? initialDiscoverAuthorFamiliarity
      : "";
  const initialDiscoverCountryFamiliarity: CountryFamiliarity =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readCountryFamiliarity(initialUrlState.countryFamiliarity)
      : "all";
  const initialDiscoverCountryFamiliarityKey =
    initialDiscoverCountryFamiliarity !== "all"
      ? initialDiscoverCountryFamiliarity
      : "";
  const initialDiscoverReleaseStatus: ReleaseStatus =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readReleaseStatus(initialUrlState.releaseStatus)
      : "all";
  const initialDiscoverReleaseStatusKey =
    initialDiscoverReleaseStatus !== "all" ? initialDiscoverReleaseStatus : "";
  const initialDiscoverSort: DiscoverSort =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizeDiscoverSort(initialUrlState.discoverSort)
      : "score";
  const initialDiscoverSortKey =
    initialDiscoverSort !== "score" ? initialDiscoverSort : "";
  const initialDiscoverMoods: BookMood[] =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizeMoods(initialUrlState.moods ?? initialUrlState.discoverMoods)
      : [];
  const initialDiscoverPace: BookPaceFilter =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizePaceFilter(
          initialUrlState.pace ?? initialUrlState.discoverPace,
        )
      : "";
  const initialDiscoverMoodStrictness: MoodStrictness =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizeMoodStrictness(
          initialUrlState.moodStrictness ??
            initialUrlState.discoverMoodStrictness,
        )
      : DEFAULT_MOOD_STRICTNESS;
  const initialDiscoverEffectiveMoodStrictness: MoodStrictness | undefined =
    initialDiscoverMoods.length > 0 ||
    initialDiscoverPace !== "" ||
    initialDiscoverMoodStrictness !== DEFAULT_MOOD_STRICTNESS
      ? initialDiscoverMoodStrictness
      : undefined;
  const initialHasDiscoverUrlFilter =
    initialDiscoverSearch !== "" ||
    initialDiscoverGenre !== "" ||
    initialDiscoverSourceId !== null ||
    initialSimilarFilterKey !== "" ||
    initialDiscoverExcludeKey !== "" ||
    initialDiscoverYearKey !== ":" ||
    initialDiscoverLength !== "" ||
    initialDiscoverSeriesKey !== "" ||
    initialDiscoverAuthorFamiliarityKey !== "" ||
    initialDiscoverCountryFamiliarityKey !== "" ||
    initialDiscoverReleaseStatusKey !== "" ||
    Boolean(initialUrlState.award || initialUrlState.honorLevel) ||
    initialDiscoverMoods.length > 0 ||
    initialDiscoverPace !== "" ||
    initialDiscoverMoodStrictness !== DEFAULT_MOOD_STRICTNESS ||
    initialDiscoverSortKey !== "";
  type DiscoverSliceFilterFields = {
    q?: string | null;
    search_mode?: SearchMode | null;
    genre?: string | null;
    genres?: readonly string[] | null;
    source_id?: number | null;
    similar_to_read?: number | null;
    similar_to_candidate?: number | null;
    similar_to_list?: number | null;
    similar_to_reads?: readonly number[] | null;
    similar_to_candidates?: readonly number[] | null;
    not_similar_to_reads?: readonly number[] | null;
    not_similar_to_candidates?: readonly number[] | null;
    exclude_genres?: readonly string[] | null;
    published_after?: number | null;
    published_before?: number | null;
    length?: BookLengthBucket | null;
    series_mode?: SeriesMode | null;
    author_familiarity?: AuthorFamiliarity | null;
    release_status?: ReleaseStatus | null;
    award?: string | null;
    honor_level?: HonorLevelFilter | null;
    translated_only?: boolean | null;
    original_language?: string | null;
    country?: string | null;
    country_familiarity?: CountryFamiliarity | null;
    moods?: readonly BookMood[] | null;
    pace?: BookPaceFilter | null;
    mood_strictness?: MoodStrictness | null;
    sort?: DiscoverSort | null;
  };
  function buildDiscoverSliceFilterKey(slice: DiscoverSliceFilterFields): string {
    const seriesMode = readSeriesMode(slice.series_mode ?? undefined);
    const authorFamiliarity = readAuthorFamiliarity(
      slice.author_familiarity ?? undefined,
    );
    const countryFamiliarity = readCountryFamiliarity(
      slice.country_familiarity ?? undefined,
    );
    const releaseStatus = readReleaseStatus(slice.release_status ?? undefined);
    const sort = normalizeDiscoverSort(slice.sort ?? undefined);
    return buildDiscoverFilterKey({
      search: slice.q ?? "",
      searchMode: readSearchMode(slice.search_mode ?? undefined),
      genre: slice.genre ?? "",
      genres: slice.genres ?? undefined,
      sourceId: slice.source_id ?? null,
      similarToRead: slice.similar_to_read ?? null,
      similarToCandidate: slice.similar_to_candidate ?? null,
      similarToList: slice.similar_to_list ?? null,
      similarToReads: slice.similar_to_reads ?? undefined,
      similarToCandidates: slice.similar_to_candidates ?? undefined,
      notSimilarToReads: slice.not_similar_to_reads ?? undefined,
      notSimilarToCandidates: slice.not_similar_to_candidates ?? undefined,
      excludeGenres: slice.exclude_genres ?? [],
      yearKey: `${slice.published_after ?? ""}:${slice.published_before ?? ""}`,
      lengthKey: normalizeBookLength(slice.length ?? ""),
      seriesKey: seriesMode !== "all" ? seriesMode : "",
      authorFamiliarityKey:
        authorFamiliarity !== "all" ? authorFamiliarity : "",
      releaseStatusKey: releaseStatus !== "all" ? releaseStatus : "",
      awardKey: slice.award ?? "",
      honorLevelKey: slice.honor_level ?? "",
      translatedOnly: slice.translated_only ?? false,
      originalLanguage: slice.original_language ?? "",
      country: slice.country ?? "",
      countryFamiliarity:
        countryFamiliarity !== "all" ? countryFamiliarity : "",
      moods: slice.moods ?? [],
      pace: slice.pace ?? "",
      moodStrictness: slice.mood_strictness ?? undefined,
      sortKey: sort !== "score" ? sort : "",
    });
  }
  const initialDiscoverFilterKey = initialHasDiscoverUrlFilter
    ? buildDiscoverFilterKey({
        search: initialDiscoverSearch,
        searchMode: readSearchMode(initialUrlState.searchMode),
        genres: initialDiscoverGenres,
        sourceId: initialDiscoverSourceId,
        similarToRead: initialSimilarToRead,
        similarToCandidate: initialSimilarToCandidate,
        similarToList: initialSimilarToList,
        similarToReads: initialSimilarToReads,
        similarToCandidates: initialSimilarToCandidates,
        notSimilarToReads: initialNotSimilarToReads,
        notSimilarToCandidates: initialNotSimilarToCandidates,
        excludeGenres: initialDiscoverExcludeGenres,
        yearKey: initialDiscoverYearKey,
        lengthKey: initialDiscoverLength,
        seriesKey: initialDiscoverSeriesKey,
        authorFamiliarityKey: initialDiscoverAuthorFamiliarityKey,
        releaseStatusKey: initialDiscoverReleaseStatusKey,
        awardKey: initialUrlState.award ?? "",
        honorLevelKey: initialUrlState.honorLevel ?? "",
        translatedOnly: initialUrlState.translatedOnly ?? false,
        originalLanguage: initialUrlState.originalLanguage ?? "",
        country: initialUrlState.country ?? "",
        countryFamiliarity: initialDiscoverCountryFamiliarityKey,
        moods: initialDiscoverMoods,
        pace: initialDiscoverPace,
        moodStrictness: initialDiscoverEffectiveMoodStrictness,
        sortKey: initialDiscoverSortKey,
      })
    : "";
  const initialHydratedDiscoverSimilarSlice = untrack(() => {
    const slice = data.discover_similar_slice;
    if (!slice || initialSimilarFilterKey === "") return null;
    const expectedKey = buildDiscoverFilterKey({
      search: initialDiscoverSearch,
      genres: initialDiscoverGenres,
      sourceId:
        data.discover_source_notice !== null ? null : initialDiscoverSourceId,
      similarToRead: initialSimilarToRead,
      similarToCandidate: initialSimilarToCandidate,
      similarToList: initialSimilarToList,
      similarToReads: initialSimilarToReads,
      similarToCandidates: initialSimilarToCandidates,
      notSimilarToReads: initialNotSimilarToReads,
      notSimilarToCandidates: initialNotSimilarToCandidates,
      excludeGenres: initialDiscoverExcludeGenres,
      yearKey: initialDiscoverYearKey,
      lengthKey: initialDiscoverLength,
      seriesKey: initialDiscoverSeriesKey,
      authorFamiliarityKey: initialDiscoverAuthorFamiliarityKey,
      releaseStatusKey: initialDiscoverReleaseStatusKey,
      awardKey: initialUrlState.award ?? "",
      honorLevelKey: initialUrlState.honorLevel ?? "",
      translatedOnly: initialUrlState.translatedOnly ?? false,
      originalLanguage: initialUrlState.originalLanguage ?? "",
      country: initialUrlState.country ?? "",
      countryFamiliarity: initialDiscoverCountryFamiliarityKey,
      moods: initialDiscoverMoods,
      pace: initialDiscoverPace,
      moodStrictness: initialDiscoverEffectiveMoodStrictness,
      sortKey: initialDiscoverSortKey,
    });
    return buildDiscoverSliceFilterKey(slice) === expectedKey ? slice : null;
  });
  const initialHydratedDiscoverSourceSlice = untrack(() =>
    !initialHydratedDiscoverSimilarSlice &&
    initialDiscoverSourceId !== null &&
    data.discover_source_slice &&
    buildDiscoverSliceFilterKey(data.discover_source_slice) ===
      initialDiscoverFilterKey
      ? data.discover_source_slice
      : null,
  );
  const initialHydratedDiscoverFilteredSliceCandidate = untrack(() =>
    !initialHydratedDiscoverSimilarSlice &&
    !initialHydratedDiscoverSourceSlice &&
    initialDiscoverSourceId === null &&
    initialSimilarFilterKey === "" &&
    initialHasDiscoverUrlFilter &&
    data.discover_filtered_slice &&
    buildDiscoverSliceFilterKey(data.discover_filtered_slice) ===
      initialDiscoverFilterKey
      ? data.discover_filtered_slice
      : null,
  );
  const initialHydratedDiscoverExcludeSlice = untrack(() =>
    !initialHydratedDiscoverSimilarSlice &&
    !initialHydratedDiscoverSourceSlice &&
    !initialHydratedDiscoverFilteredSliceCandidate &&
    initialDiscoverSourceId === null &&
    initialSimilarFilterKey === "" &&
    initialHasDiscoverUrlFilter &&
    data.discover_exclude_slice &&
    buildDiscoverSliceFilterKey(data.discover_exclude_slice) ===
      initialDiscoverFilterKey
      ? data.discover_exclude_slice
      : null,
  );
  const initialHydratedDiscoverFilteredSlice =
    initialHydratedDiscoverSimilarSlice ??
    initialHydratedDiscoverSourceSlice ??
    initialHydratedDiscoverFilteredSliceCandidate ??
    initialHydratedDiscoverExcludeSlice;
  let discoverSimilarAnchor = $state<SimilarAnchor | null>(
    initialHydratedDiscoverSimilarSlice?.similar_anchor ?? null,
  );
  let discoverSemanticSearch = $state<SemanticSearchMeta | null>(
    initialHydratedDiscoverFilteredSliceCandidate?.semantic_search ?? null,
  );
  const SAVED_SEMANTIC_PAGE_SIZE = 24;
  let savedSemanticBooks = $state<PageBook[]>([]);
  let savedSemanticMeta = $state<SemanticSearchMeta | null>(null);

  let savedSemanticLoadedKey = $state("");
  let savedSemanticOffset = $state(0);
  let savedSemanticHasMore = $state(false);
  let savedSemanticPending = $state(false);
  let savedSemanticLoading = $state(false);
  let savedSemanticError = $state("");
  let savedSemanticAbortController: AbortController | null = null;
  let savedSemanticDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let discoverSourceNotice = $state<DiscoverSourceNotice | null>(
    untrack(() => data.discover_source_notice ?? null),
  );
  let discoverSessionInitializedOverride = $state(
    untrack(
      () =>
        (Boolean(data.recommendation_run_id) &&
          !initialHydratedDiscoverExcludeSlice &&
          !initialHydratedDiscoverFilteredSliceCandidate) ||
        (initialHydrated.discover &&
          !initialHasDiscoverUrlFilter &&
          !initialHydratedDiscoverFilteredSlice &&
          !data.discover_source_notice &&
          !initialSplitBooks.discoverBooks.some(
            (book) => book.status === "recommended",
          ) &&
          !data.recommendations_has_more &&
          !(
            typeof data.recommendedCandidateCount === "number" &&
            data.recommendedCandidateCount > 0
          )),
    ),
  );
  const discoverSessionInitialized = $derived(
    discoverSessionInitializedOverride || Boolean(data.recommendation_run_id),
  );
  let discoverSessionStarting = $state(false);
  let pendingExplicitDiscoverRefreshCount = $state(0);
  let discoverRunRetryMode = $state<DiscoverRunRetryMode>("none");
  let activeReloadSeq: number | null = null;
  let additionalDiscoverBooks = $state<PageBook[]>([]);
  let unfilteredDiscoverOffset = $state(
    untrack(
      () =>
        workspaceDiscoverBooks.filter((book) => book.status === "recommended")
          .length,
    ),
  );
  let unfilteredDiscoverHasMore = $state(
    untrack(() => Boolean(data.recommendations_has_more)),
  );
  let discoverSeedRunId = $state(
    untrack(() => (data.recommendation_run_id ?? "").trim()),
  );
  let filteredDiscoverBooks = $state<PageBook[]>(
    initialHydratedDiscoverFilteredSlice
      ? initialHydratedDiscoverFilteredSlice.items
      : [],
  );
  let filteredDiscoverOffset = $state(
    initialHydratedDiscoverFilteredSlice
      ? initialHydratedDiscoverFilteredSlice.items.length
      : 0,
  );
  let filteredDiscoverHasMore = $state(
    Boolean(initialHydratedDiscoverFilteredSlice?.has_more),
  );
  let filteredDiscoverLoadedKey = $state(
    initialHydratedDiscoverFilteredSlice
      ? buildDiscoverSliceFilterKey(initialHydratedDiscoverFilteredSlice)
      : "",
  );
  let filteredDiscoverCommitted = $state(
    Boolean(initialHydratedDiscoverFilteredSlice),
  );
  let filteredDiscoverPending = $state(false);
  let discoverFilterDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let previousDiscoverFilterSourceId: number | null = initialDiscoverSourceId;
  let previousDiscoverFilterSimilarKey: string = initialSimilarFilterKey;
  let previousDiscoverFilterExcludeKey: string = initialDiscoverExcludeKey;
  let previousDiscoverFilterYearKey: string =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? `${initialUrlState.publishedAfter ?? ""}:${initialUrlState.publishedBefore ?? ""}`
      : ":";
  let previousDiscoverFilterLength: BookLengthBucket =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizeBookLength(initialUrlState.length)
      : "";
  let previousDiscoverFilterSeriesMode: SeriesMode =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readSeriesMode(initialUrlState.seriesMode)
      : "all";
  let previousDiscoverFilterAuthorFamiliarity: AuthorFamiliarity =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readAuthorFamiliarity(initialUrlState.authorFamiliarity)
      : "all";
  let previousDiscoverFilterReleaseStatus: ReleaseStatus =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readReleaseStatus(initialUrlState.releaseStatus)
      : "all";
  let previousDiscoverFilterSearchMode: SearchMode =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? readSearchMode(initialUrlState.searchMode)
      : "literal";
  let previousDiscoverFilterSort: DiscoverSort =
    initialUrlState.view === "discover" && !initialUrlState.digestMode
      ? normalizeDiscoverSort(initialUrlState.discoverSort)
      : "score";
  let previousDiscoverFilterTranslatedOnly = untrack(
    () => discoverTranslatedOnly,
  );
  let previousDiscoverFilterOriginalLanguage = untrack(() =>
    discoverOriginalLanguage.trim(),
  );
  let previousDiscoverFilterCountry = untrack(() => discoverCountry.trim());
  let previousDiscoverFilterCountryFamiliarity: CountryFamiliarity = untrack(
    () => discoverCountryFamiliarity,
  );
  let previousDiscoverFilterSettingPlace = untrack(() =>
    discoverSettingPlace.trim(),
  );
  let previousDiscoverFilterSettingPeriod = untrack(() =>
    discoverSettingPeriod.trim(),
  );
  let previousDiscoverFilterMoodsKey = untrack(() => discoverMoodsKey);
  let previousDiscoverFilterPace = untrack(() => discoverPace);
  let previousDiscoverFilterMoodStrictness = untrack(
    () => discoverMoodStrictness,
  );
  let additionalDecisionBooks = $state<PageBook[]>([]);
  let unfilteredDecisionOffset = $state(untrack(() => workspaceDecisions.length));
  const initialDecisionApiStatus =
    initialUrlState.decisionFilter === "waiting" ||
    initialUrlState.decisionFilter === "rejected" ||
    initialUrlState.decisionFilter === "dnf"
      ? initialUrlState.decisionFilter
      : "decisions";
  const initialHydratedDecisionSlice = untrack(() =>
    data.decision_slice?.status === initialDecisionApiStatus
      ? data.decision_slice
      : null,
  );
  let queriedDecisionBooks = $state<PageBook[]>(
    initialHydratedDecisionSlice ? initialHydratedDecisionSlice.items : [],
  );
  let queriedDecisionOffset = $state(
    initialHydratedDecisionSlice ? initialHydratedDecisionSlice.items.length : 0,
  );
  let queriedDecisionsHasMore = $state(
    Boolean(initialHydratedDecisionSlice?.has_more),
  );
  let queriedDecisionLoadedKey = $state(
    initialHydratedDecisionSlice
      ? `${initialHydratedDecisionSlice.status}\u0000\u0000`
      : "",
  );
  let queriedDecisionPending = $state(
    untrack(
      () =>
        normalizeHydratedSlices(data.hydrated).decisions &&
        initialDecisionApiStatus !== "decisions" &&
        !initialHydratedDecisionSlice,
    ),
  );
  let decisionQueryAbortController: AbortController | null = null;
  let decisionQueryDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let previousQueriedDecisionStatus = initialDecisionApiStatus;
  let discoverLoading = $state(false);
  let discoverLoadError = $state("");
  let recommendationsImmediate = $state(false);
  let decisionsHasMoreOverride = $state<boolean | null>(null);
  let decisionsLoading = $state(false);
  let decisionsLoadError = $state("");
  let decisionFilter = $state<DecisionFilter>(initialUrlState.decisionFilter);
  const sessionKey = {};
  let readingHistoryCacheKey = $state.raw<{}>({});
  let readingHistoryImmediate = $state(false);
  let readingHistoryVisibleCount = $state(30);
  let readingHistoryStatusMessage = $state("");
  let readingHistoryScoreRefreshVersion = $state(0);
  type ImportedDnfItem = {
    id: number;
    shelf: string;
    source: string;
    source_label?: string;
    title: string;
    author: string;
    additional_authors?: string;
    added_at?: string | null;
    updated_at?: string | null;
  };
  let importedDnfItems = $state<ImportedDnfItem[]>([]);
  let importedDnfLoadedProfile = $state<string | null>(null);
  let importedDnfLoading = $state(false);
  let importedDnfError = $state("");
  let importedDnfAbortController: AbortController | null = null;

  async function loadImportedDnfItems(force = false) {
    const profileKey = data.user?.profile_id ?? "legacy";
    if (!force && importedDnfLoadedProfile === profileKey && !importedDnfError) {
      return;
    }
    importedDnfAbortController?.abort();
    const controller = new AbortController();
    importedDnfAbortController = controller;
    importedDnfLoading = true;
    importedDnfError = "";
    try {
      const response = await fetch("/api/shelves?shelf=did-not-finish", {
        headers: profileHeaders,
        signal: controller.signal,
      });
      const payload = (await response.json().catch(() => ({}))) as {
        items?: ImportedDnfItem[];
        message?: string;
      };
      if (!response.ok) {
        throw new Error(
          payload.message || "Imported did not finish books could not be loaded.",
        );
      }
      if (importedDnfAbortController === controller) {
        importedDnfItems = Array.isArray(payload.items) ? payload.items : [];
        importedDnfLoadedProfile = profileKey;
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      importedDnfError =
        error instanceof Error
          ? error.message
          : "Imported did not finish books could not be loaded.";
    } finally {
      if (importedDnfAbortController === controller) {
        importedDnfLoading = false;
      }
    }
  }

  function invalidateImportedDnfItems() {
    importedDnfAbortController?.abort();
    importedDnfAbortController = null;
    importedDnfLoading = false;
    importedDnfLoadedProfile = null;
    importedDnfError = "";
    if (
      typeof window !== "undefined" &&
      activeView === "decisions" &&
      decisionFilter === "dnf"
    ) {
      void loadImportedDnfItems(true);
    }
  }

  $effect(() => {
    const profileKey = data.user?.profile_id ?? "legacy";
    if (importedDnfLoadedProfile !== null && importedDnfLoadedProfile !== profileKey) {
      importedDnfItems = [];
      importedDnfLoadedProfile = null;
      importedDnfError = "";
    }
    if (activeView === "decisions" && decisionFilter === "dnf") {
      void loadImportedDnfItems();
    }
  });

  const filteredImportedDnfItems = $derived.by(() => {
    if (decisionsGenre.trim() || dnfRevisitLaterOnly) return [];
    const query = decisionsSearch.trim().toLowerCase();
    if (!query) return importedDnfItems;
    return importedDnfItems.filter((item) => {
      const sourceLabel = item.source_label || formatReadingSourceProvider(item.source);
      return (
        item.title.toLowerCase().includes(query) ||
        item.author.toLowerCase().includes(query) ||
        (item.additional_authors ?? "").toLowerCase().includes(query) ||
        sourceLabel.toLowerCase().includes(query)
      );
    });
  });
  // Keep identity sentinels outside `$state` to avoid proxying server arrays
  // and retriggering synchronization effects unnecessarily.
  let previousServerData: typeof data | null = untrack(() => data);
  let previousDataBooks: PageBook[] | null = untrack(() => data.books);
  let activeRunBooksSnapshot: PageBook[] = untrack(
    () => splitOverviewBooks(data.books).discoverBooks,
  );
  let previousDataRunId = untrack(() => data.recommendation_run_id ?? "");
  let previousDataRecommendationsHasMore: boolean | null = untrack(() =>
    Boolean(data.recommendations_has_more),
  );
  let previousDataDecisions: PageBook[] | null = untrack(() => data.decisions);
  let previousDataDecisionsHasMore: boolean | null = untrack(() =>
    Boolean(data.decisions_has_more),
  );
  let previousDataRecommendationRunId = untrack(() =>
    (data.recommendation_run_id ?? "").trim(),
  );
  let previousDataDecisionSlice: (typeof data.decision_slice) | null = untrack(
    () => data.decision_slice ?? null,
  );
  let previousDataDiscoverSourceSlice: (typeof data.discover_source_slice) | null = untrack(
    () => data.discover_source_slice ?? null,
  );
  let previousDataDiscoverSimilarSlice: (typeof data.discover_similar_slice) | null = untrack(
    () => data.discover_similar_slice ?? null,
  );
  let previousDataDiscoverFilteredSlice: (typeof data.discover_filtered_slice) | null = untrack(
    () => data.discover_filtered_slice ?? null,
  );
  let previousDataDiscoverExcludeSlice: (typeof data.discover_exclude_slice) | null = untrack(
    () => data.discover_exclude_slice ?? null,
  );
  let previousDataDiscoverSourceNotice: (typeof data.discover_source_notice) | null = untrack(
    () => data.discover_source_notice ?? null,
  );
  let previousDataDigestBooks: PageBook[] | undefined = untrack(
    () => resolveServerDigestBooks(data),
  );
  let previousDataDigestDeliveries: DigestDeliverySummary[] | null = untrack(
    () => data.digestDeliveries ?? null,
  );
  let previousDataHistory: PageHistoryItem[] | null = untrack(
    () => data.history,
  );
  let previousDataReadCount: number | null = untrack(() => data.readCount);
  let previousDataSources: PageSource[] | null = untrack(() => data.sources);
  let previousDataProfile: PageProfile | null = untrack(() => data.profile);
  let previousDataBackupStatus: PageBackupStatus | null = untrack(
    () => data.backupStatus,
  );
  let previousDataCatalogQuality: CatalogQuality | null | undefined = untrack(
    () => data.catalogQuality,
  );
  let previousDataPreparation = untrack(() => data.preparation);
  let previousProfileId: string | undefined = untrack(
    () => data.user?.profile_id,
  );
  type UndoBookSnapshot = {
    book: PageBook;
    previousStatus: string;
    sliceRunIds: SliceRecommendationRunIds;
    discoverIndex: number;
    discoverViewIndex: number;
    filteredDiscoverIndex: number;
    filteredDiscoverKey: string;
    decisionIndex: number;
    decisionViewIndex: number;
    queriedDecisionIndex: number;
    queriedDecisionKey: string;
  };
  const undoBookSnapshots = new SvelteMap<number, UndoBookSnapshot>();
  let pendingActions = $state(new Set<string>());
  let librarrSearchOpen = $state(false);
  let librarrSearchBook = $state<{
    id: number;
    title: string;
    author: string;
    status?: string;
  } | null>(null);
  let librarrSearchTrigger = $state(0);
  let librarrOpener = $state<Element | null>(null);
  let librarrNeedsInvalidate = false;
  let digestMode = $state(initialUrlState.digestMode);
  let selectedDigestIds = $state<Set<number>>(new Set());
  let shortlistSelectMode = $state(false);
  let selectedShortlistIds = $state<Set<number>>(new Set());
  let shortlistBulkTagInput = $state("");
  let shortlistBulkRemoveTag = $state("");
  let shortlistBulkFormatValue = $state<"" | BookFormat | "__clear__">("");
  let shortlistBulkShelfLocation = $state("");
  let shortlistBulkListId = $state("");
  let shortlistBulkSnoozeMonths = $state<SnoozeMonths>(
    untrack(() => normalizeSnoozeMonths(data.profile?.snooze_months)),
  );
  let shortlistBulkSnoozeTouched = $state(false);
  let shortlistBulkPending = $state(false);
  let shortlistBulkError = $state("");
  let shortlistBulkUndoPending = $state(false);
  type ShortlistBulkUndoBanner =
    | {
        kind: "edit";
        message: string;
        restoreItems: BulkCandidateRestoreItem[];
      }
    | {
        kind: "feedback";
        message: string;
        decisions: Array<{ id: number; decision_id: number }>;
        fallbackSnapshots: Map<number, PageBook>;
      };
  let shortlistBulkUndoBanner = $state<ShortlistBulkUndoBanner | null>(null);
  let shortlistSelectToggleButtonEl = $state<HTMLButtonElement | null>(null);
  let shortlistBulkBarEl = $state<HTMLElement | null>(null);
  let shortlistBulkSelectAllButtonEl = $state<HTMLButtonElement | null>(null);
  let shortlistBulkClearButtonEl = $state<HTMLButtonElement | null>(null);
  let shortlistBulkDoneButtonEl = $state<HTMLButtonElement | null>(null);
  let shortlistBulkRequestSeq = 0;
  let apiTokenCopyStatus = $state<ApiTokenCopyStatus | null>(null);
  let revealedApiToken = $state<string | null>(null);
  let feedTokenCopyStatus = $state<ApiTokenCopyStatus | null>(null);
  let revealedFeedToken = $state<string | null>(null);
  let transientNotice = $state<TransientNotice | null>(null);
  let undoBanners = $state<UndoBanner[]>([]);
  let undoBanner = $state<UndoBanner | null>(null);
  const notifications = createNotificationChannels(
    (snapshot) => {
      transientNotice = snapshot.transientNotice;
      undoBanners = snapshot.undoBanners;
      undoBanner = snapshot.announcedUndo;
    },
    {
      autoDismiss: typeof window !== "undefined",
      profileId: untrack(() => data.user?.profile_id),
    },
  );
  if (typeof window === "undefined") {
    notifications.applyForm(untrack(() => form as FormState));
  }
  let jobTrackerState = $state<JobTrackerSnapshot>(
    createEmptyJobTrackerSnapshot(),
  );
  let workspaceRefreshDepth = 0;
  let bufferedRefreshDeltas: ActionDeltaPayload[] = [];
  let lastTrackedFormRef: unknown = null;
  let defaultSourceEnabledOverride = $state<boolean | null>(null);
  let sourceEnabledOverrides = $state<Record<number, boolean>>({});
  let librarrUrlOverride = $state<string | null>(null);
  let librarrConnectedOverride = $state<boolean | null>(null);
  let checkedBookStatusOverrides = $state<Record<number, string>>({});
  let librarrMediaTypeOverride = $state<MediaType | null>(null);
  let bookStatusOverrides = $state<Record<number, string>>({});
  let bookNoteOverrides = $state<Record<number, string>>({});
  let openBookNoteIds = $state<Set<number>>(new Set());
  let bookNoteDrafts = $state<Record<number, string>>({});
  let bookNoteErrors = $state<Record<number, string>>({});
  let pendingBookNoteIds = $state<Set<number>>(new Set());
  let bookNoteEpoch = 0;
  let bookContentWarningsOverrides = $state<Record<number, string | null>>({});
  let openBookContentWarningsIds = $state<Set<number>>(new Set());
  let bookContentWarningsDrafts = $state<Record<number, string>>({});
  let bookContentWarningsErrors = $state<Record<number, string>>({});
  let pendingBookContentWarningsIds = $state<Set<number>>(new Set());
  let bookTagsOverrides = $state<Record<number, string[]>>({});
  let openBookTagsIds = $state<Set<number>>(new Set());
  let bookTagInputs = $state<Record<number, string>>({});
  let bookTagErrors = $state<Record<number, string>>({});
  let pendingBookTagsIds = $state<Set<number>>(new Set());
  let bookTagsEpoch = 0;
  let bookSavedAtOverrides = $state<Record<number, string | null>>({});
  let bookShortlistPositionOverrides = $state<Record<number, number | null>>({});
  let bookOwnedOverrides = $state<Record<number, boolean>>({});
  let bookFormatOverrides = $state<Record<number, BookFormat | null>>({});
  let bookNarratorOverrides = $state<Record<number, string | null>>({});
  let bookTranslatorOverrides = $state<Record<number, string | null>>({});
  let bookOriginalLanguageOverrides = $state<Record<number, string | null>>({});
  let bookCountryOverrides = $state<Record<number, string | null>>({});
  let bookAudioMinutesOverrides = $state<Record<number, number | null>>({});
  let bookRecommendedByOverrides = $state<Record<number, string | null>>({});
  let bookShelfAcquisitionOverrides = $state<
    Record<number, Partial<ShelfAcquisitionMetadata>>
  >({});
  let bookMoodsOverrides = $state<Record<number, BookMood[]>>({});
  let bookPaceOverrides = $state<Record<number, BookPace | null>>({});
  let bookCoverUrlOverrides = $state<Record<number, string>>({});
  let openCoverPickerBookId = $state<number | null>(null);
  let bookDnfOverrides = $state<
    Record<
      number,
      {
        dnf_reason: DnfReason | null;
        affects_taste: boolean | null;
        dnf_stopped_at?: string | null;
        defer_until?: string | null;
        defer_reason?: DeferReason | null;
        defer_return_status?: DeferReturnStatus | null;
      }
    >
  >({});
  let pendingClearDnfStoppedAtIds = $state<Set<number>>(new Set());
  let openDnfSelectorBookId = $state<number | null>(null);
  let openDeferBookId = $state<number | null>(null);
  let deferDraftDate = $state<string>("");
  let deferDraftReason = $state<DeferReason>("date");
  let dnfDraftReason = $state<DnfReason | null>(null);
  let dnfDraftAffectsTaste = $state<boolean>(true);
  let dnfDraftDeferUntil = $state<string>("");
  let dnfDraftStoppedAt = $state<string>("");
  let dnfRevisitLaterOnly = $state(false);
  let bookLoanOverrides = $state<Record<number, BookLoan | null>>({});
  let bookAwardOverrides = $state<Record<number, BookAward[]>>({});
  let bookComponentOverrides = $state<Record<number, BookComponent[]>>({});
  let bookCompanionLinkOverrides = $state<Record<number, BookCompanionLink[]>>({});
  let bookCopyOverrides = $state<Record<number, BookCopy[]>>({});
  let pendingBookMetadataIds = $state<Set<number>>(new Set());
  let bookMetadataErrors = $state<Record<number, string>>({});
  let pendingBookLoanIds = $state<Set<number>>(new Set());
  let bookLoanErrors = $state<Record<number, string>>({});
  let pendingBookAwardIds = $state<Set<number>>(new Set());
  let bookAwardErrors = $state<Record<number, string>>({});
  let pendingBookComponentIds = $state<Set<number>>(new Set());
  let bookComponentErrors = $state<Record<number, string>>({});
  let pendingBookCopyIds = $state<Set<number>>(new Set());
  let bookCopyErrors = $state<Record<number, string>>({});
  let bookMetadataEpoch = 0;
  let shortlistPositionDrafts = $state<Record<number, string>>({});
  let shortlistPositionErrors = $state<Record<number, string>>({});
  let pendingShortlistPosition = $state(false);
  let shortlistPositionEpoch = 0;
  let shortlistPositionAnnouncement = $state("");
  let shortlistPositionAnnouncementSeq = $state(0);
  let customLists = $state<CustomListSummary[]>([]);
  let customListsLoaded = $state(false);
  let customListsLoading = $state(false);
  let customListsError = $state("");
  let selectedCustomListId = $state<number | null>(null);
  let customListsPanelRef = $state<{
    reloadDetail: (id?: number | null) => Promise<void>;
  } | null>(null);
  let customListsFetchSeq = 0;
  let bookRelationships = $state<BookRelationshipRecord[]>([]);
  let bookRelationshipsFetchSeq = 0;

  async function loadBookRelationships() {
    const seq = ++bookRelationshipsFetchSeq;
    try {
      const response = await fetch("/api/relationships", {
        headers: { ...profileHeaders },
      });
      if (!response.ok) return;
      const payload = (await response.json().catch(() => ({}))) as {
        relationships?: unknown;
      };
      if (seq !== bookRelationshipsFetchSeq) return;
      bookRelationships = normalizeBookRelationships(payload.relationships);
    } catch {
      // Non-fatal: relationship controls surface their own inline errors.
    }
  }

  let focusReadId = $state<number | null>(null);
  let pendingShortlistFocus = $state<{
    candidateId: number;
    fallbackTitle: string;
  } | null>(null);

  function navigateToLinkedBook(book: BookRelationshipBookRef) {
    if (book.book_type === "candidate" && book.candidate_id) {
      clearFiltersForView("saved");
      pendingShortlistFocus = {
        candidateId: book.candidate_id,
        fallbackTitle: book.title.trim(),
      };
      go("saved");
      return;
    }
    if (book.book_type === "read" && book.read_id) {
      focusReadId = book.read_id;
      go("decisions", "read");
    }
  }

  $effect(() => {
    const pending = pendingShortlistFocus;
    if (!pending) return;
    if (activeView !== "saved" || Boolean(sliceHydrationErrors.saved)) {
      pendingShortlistFocus = null;
      return;
    }
    if (!hydratedSlices.saved) return;
    const capturedProfileId = data.user?.profile_id ?? "";
    untrack(() => {
      pendingShortlistFocus = null;
      void tick().then(() => {
        if (
          typeof document === "undefined" ||
          activeView !== "saved" ||
          (data.user?.profile_id ?? "") !== capturedProfileId
        ) {
          return;
        }
        const card = document.querySelector<HTMLElement>(
          `article[data-book-card="${pending.candidateId}"]`,
        );
        if (card) {
          jumpToSpotlightCard(pending.candidateId);
        } else if (pending.fallbackTitle) {
          setSearchForView("saved", pending.fallbackTitle);
        }
      });
    });
  });

  async function loadCustomLists(force = false) {
    if (!force && customListsLoaded) return;
    const seq = ++customListsFetchSeq;
    customListsLoading = true;
    customListsError = "";
    try {
      const response = await fetch("/api/lists", {
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as Record<
        string,
        unknown
      >;
      if (seq !== customListsFetchSeq) return;
      if (!response.ok) {
        customListsError = payloadErrorMessage(
          payload,
          "Custom lists could not be loaded.",
        );
        return;
      }
      const nextLists = normalizeCustomLists(payload.lists);
      customLists = nextLists;
      customListsLoaded = true;
      customListsError = "";
      if (
        selectedCustomListId !== null &&
        !nextLists.some((entry) => entry.id === selectedCustomListId)
      ) {
        selectedCustomListId = nextLists[0]?.id ?? null;
      }
      if (shortlistPanel === "lists" && customListsPanelRef) {
        await customListsPanelRef.reloadDetail();
      }
    } catch (error) {
      if (seq !== customListsFetchSeq) return;
      customListsError = clientFetchErrorMessage(
        error,
        "Custom lists could not be loaded.",
      );
    } finally {
      if (seq === customListsFetchSeq) {
        customListsLoading = false;
      }
    }
  }

  function toggleShortlistPanel(panel: ShortlistPanel) {
    shortlistPanel = shortlistPanel === panel ? null : panel;
    if (shortlistPanel === "lists") void loadCustomLists(true);
  }

  function openCustomListDetail(listId: number) {
    selectedCustomListId = listId;
    shortlistPanel = "lists";
    void loadCustomLists(true);
  }

  let librarySearchOpen = $state(false);
  let librarySearchOpener = $state.raw<Element | null>(null);
  let librarySearchOpenRequestId = 0;
  let pendingQuickJumpCandidate = $state.raw<{
    candidateId: number;
    targetView: "discover" | "saved" | "decisions";
    fallbackTitle: string;
    opener?: Element | null;
  } | null>(null);

  function loadLibrarySearchModal() {
    if (LibrarySearchModalComponent) {
      return Promise.resolve(LibrarySearchModalComponent);
    }
    librarySearchModalPromise ??= import(
      "#lib/components/reader/LibrarySearchModal.svelte"
    )
      .then((mod) => {
        LibrarySearchModalComponent = mod.default;
        return mod.default;
      })
      .catch((error) => {
        librarySearchModalPromise = null;
        throw error;
      });
    return librarySearchModalPromise;
  }

  function openLibrarySearch(opener?: Element | null) {
    if (restoreFenced) return;
    const resolvedOpener =
      opener ?? (typeof document !== "undefined" ? document.activeElement : null);
    const requestId = ++librarySearchOpenRequestId;
    if (LibrarySearchModalComponent) {
      librarySearchOpener = resolvedOpener;
      librarySearchOpen = true;
      return;
    }
    void loadLibrarySearchModal()
      .then(() => {
        if (requestId !== librarySearchOpenRequestId || restoreFenced) return;
        librarySearchOpener = resolvedOpener;
        librarySearchOpen = true;
      })
      .catch(() => {
        if (requestId !== librarySearchOpenRequestId) return;
        librarySearchOpen = false;
        librarySearchOpener = null;
        announceActionError("Library search could not be loaded.");
      });
  }

  function closeLibrarySearch() {
    librarySearchOpenRequestId += 1;
    librarySearchOpen = false;
  }

  function focusLibrarySearchDestination(
    targets: readonly FocusTarget[],
    opener: Element | null | undefined,
  ) {
    void tick().then(() => {
      if (typeof document === "undefined") return;
      if (!isFocusLost() && document.activeElement !== opener) return;
      resolveFocusTarget([...targets, opener])?.focus({ preventScroll: true });
    });
  }

  function handleLibrarySearchSelect(item: LibrarySearchItem) {
    const opener = librarySearchOpener;
    flushSync(() => {
      librarySearchOpen = false;
    });

    const target = item.target;
    if (
      (item.kind === "custom_list" || item.kind === "custom_list_item") &&
      typeof target.list_id === "number"
    ) {
      go("saved");
      openCustomListDetail(target.list_id);
      focusLibrarySearchDestination(
        [
          `[data-custom-list-tab="${target.list_id}"]`,
          "[data-custom-lists-panel] [data-custom-lists-close]",
          "[data-view-heading]",
          "#main-content",
        ],
        opener,
      );
      return;
    }

    if (item.kind === "entity_note") {
      const entityName = (target.entity_name || item.title || "").trim();
      const entityKey = (target.entity_key || "").trim();
      const entityType = target.entity_type || "author";
      if (
        entityType === "author" ||
        entityType === "narrator" ||
        entityType === "translator"
      ) {
        openAuthorBacklistModal(
          entityName,
          opener,
          entityKey || null,
          entityType,
        );
        return;
      }
      if (entityName) {
        setSearchForView("decisions", entityName);
      }
      go("decisions", "read");
      focusLibrarySearchDestination(
        [
          "#main-content input[type='search']",
          "[data-view-heading]",
          "#main-content",
        ],
        opener,
      );
      return;
    }

    if (
      (item.kind === "candidate" ||
        (item.kind === "copy_note" && typeof target.candidate_id === "number")) &&
      typeof target.candidate_id === "number"
    ) {
      const candidateId = target.candidate_id;
      const targetView = target.view;
      clearFiltersForView(targetView);
      if (targetView === "decisions") {
        go("decisions", target.decision_filter ?? "all");
      } else {
        go(targetView);
      }
      if (detailsBooks.some((book) => book.id === candidateId)) {
        void openBookDetails(candidateId, opener);
      } else {
        pendingQuickJumpCandidate = {
          candidateId,
          targetView,
          fallbackTitle: item.title.trim(),
          opener,
        };
      }
      return;
    }

    if (typeof target.read_id === "number") {
      focusReadId = target.read_id;
      go("decisions", "read");
      focusLibrarySearchDestination(
        ["[data-view-heading]", "#main-content"],
        opener,
      );
      return;
    }

    if (target.view === "decisions") {
      go("decisions", target.decision_filter ?? "read");
    } else {
      go(target.view);
    }
    focusLibrarySearchDestination(
      [
        "#main-content input[type='search']",
        "[data-view-heading]",
        "#main-content",
      ],
      opener,
    );
  }

  $effect(() => {
    const pending = pendingQuickJumpCandidate;
    if (!pending) return;
    if (activeView !== pending.targetView) {
      pendingQuickJumpCandidate = null;
      return;
    }
    const hydrated =
      pending.targetView === "saved"
        ? hydratedSlices.saved
        : pending.targetView === "discover"
          ? hydratedSlices.discover
          : hydratedSlices.decisions;
    if (!hydrated) return;
    untrack(() => {
      pendingQuickJumpCandidate = null;
      void tick().then(() => {
        if (activeView !== pending.targetView) return;
        if (detailsBooks.some((book) => book.id === pending.candidateId)) {
          void openBookDetails(pending.candidateId, pending.opener);
        } else {
          if (pending.fallbackTitle) {
            setSearchForView(pending.targetView, pending.fallbackTitle);
          }
          focusLibrarySearchDestination(
            [
              "#main-content input[type='search']",
              "[data-view-heading]",
              "#main-content",
            ],
            pending.opener,
          );
        }
      });
    });
  });

  $effect(() => {
    const profileKey = data.user?.profile_id ?? "";
    void profileKey;
    customLists = [];
    customListsLoaded = false;
    customListsLoading = false;
    customListsError = "";
    customListsFetchSeq += 1;
    shortlistPanel = null;
    selectedCustomListId = null;
    shortlistChecklistAnnouncement = "";
    bookRelationships = [];
    bookRelationshipsFetchSeq += 1;
    pendingShortlistFocus = null;
  });

  $effect(() => {
    if (
      activeView === "saved" ||
      (activeView === "decisions" && decisionFilter === "read") ||
      shortlistPanel === "lists"
    ) {
      void loadCustomLists(false);
    }
  });

  // Reload on every visit: reads and shortlist books change from other views.
  $effect(() => {
    void data.user?.profile_id;
    if (showsBookRelationships(activeView, decisionFilter)) {
      untrack(() => void loadBookRelationships());
    }
  });
  const hasUncommittedBookStatusOverrides = $derived(
    Object.keys(bookStatusOverrides).length > 0,
  );
  const hasPendingMuteAuthor = $derived(
    Array.from(pendingActions).some((key) => key.startsWith("mute-author-")),
  );
  let profileHeaders = $derived({ "x-bookward-profile": data.user?.profile_id ?? "" });
  const telemetry = createTelemetryClient();
  $effect(() => telemetry.setProfileId(data.user?.profile_id));

  const navItems: NavItem[] = [
    {
      id: "discover",
      label: "Discover",
      shortLabel: "Discover",
      icon: Compass,
    },
    { id: "saved", label: "Shortlist", shortLabel: "Saved", icon: Bookmark },
    {
      id: "decisions",
      label: "History",
      shortLabel: "History",
      icon: RotateCcwClock,
    },
    { id: "sources", label: "Sources", shortLabel: "Sources", icon: Link2 },
    {
      id: "settings",
      label: "Settings",
      shortLabel: "Settings",
      icon: Settings2,
    },
  ];
  function searchForView(view: FilterableView) {
    if (view === "saved") return savedSearch;
    if (view === "decisions") return decisionsSearch;
    return discoverSearch;
  }
  function searchModeForView(view: FilterableView): SearchMode {
    if (view === "saved") return savedSearchMode;
    if (view === "discover") return discoverSearchMode;
    return "literal";
  }
  function setSearchModeForView(view: FilterableView, mode: SearchMode) {
    const nextMode = readSearchMode(mode);
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedSearchMode === nextMode) return;
      savedSearchMode = nextMode;
      if (nextMode === "literal") {
        savedSemanticMeta = null;
        savedSemanticHasMore = false;
        savedSemanticOffset = 0;
        savedSemanticPending = false;
        savedSemanticError = "";
      }
      syncViewFilterUrl("saved", { searchMode: nextMode });
      return;
    }
    if (view === "discover") {
      if (discoverSearchMode === nextMode) return;
      discoverSearchMode = nextMode;
      if (nextMode === "semantic") {
        if (hasAnySimilarSeeds(activeSimilarSeeds)) {
          discoverSimilarAnchor = null;
          similarAddPickerOpen = false;
          urlNavigation.selectDiscoverSimilar(null);
        }
      } else {
        discoverSemanticSearch = null;
      }
      syncViewFilterUrl("discover", { searchMode: nextMode });
    }
  }
  function toggleSearchModeForView(view: FilterableView) {
    setSearchModeForView(
      view,
      searchModeForView(view) === "semantic" ? "literal" : "semantic",
    );
  }
  function setSearchForView(view: FilterableView, value: string) {
    if (view === "decisions" && decisionFilter === "read") {
      readingHistoryImmediate = false;
    } else {
      recommendationsImmediate = false;
    }
    if (view === "saved") {
      savedSearch = value;
      syncViewFilterUrl("saved", { searchQuery: value });
    } else if (view === "decisions") {
      if (decisionFilter !== "read") decisionsLoadError = "";
      decisionsSearch = value;
    } else {
      discoverSearch = value;
      syncViewFilterUrl("discover", { searchQuery: value });
    }
  }
  function setShortlistSort(value: string) {
    const nextSort = normalizeShortlistSort(value);
    if (shortlistSort === nextSort) return;
    shortlistSort = nextSort;
    syncViewFilterUrl("saved", { shortlistSort: nextSort });
  }
  function setSavedChallengeFilter(value: string) {
    const next = normalizeShortlistChallengeFilter(value);
    if (savedChallengeFilter === next) return;
    recommendationsImmediate = false;
    savedChallengeFilter = next;
    syncViewFilterUrl("saved", { challengeFilter: next });
  }
  const CONTRAST_REASON_PREFIXES = [
    "Unexplored genre:",
    "Rare genre for you:",
    "Distinct genre in catalog:",
    "New region for you:",
    "New country for you:",
    "Different language:",
    "Earlier era:",
    "Newer era:",
    "Different era:",
    "Distinct era:",
    "Different mood:",
    "Different pace:",
    "New author outside your usual reads",
    "Broadens your Discover variety",
  ] as const;

  function extractContrastChips(explanation: readonly string[] | undefined): string[] {
    if (!explanation || explanation.length === 0) return [];
    const matched = explanation.filter((line) =>
      CONTRAST_REASON_PREFIXES.some((prefix) => line.startsWith(prefix)),
    );
    return (matched.length > 0 ? matched : explanation).slice(0, 3);
  }

  function setDiscoverSort(value: string) {
    const nextSort = normalizeDiscoverSort(value);
    recommendationsImmediate = false;
    if (discoverSort === nextSort) return;
    discoverSort = nextSort;
    if (
      nextSort === "contrast" &&
      hasAnySimilarSeeds(activeSimilarSeeds)
    ) {
      similarToRead = null;
      similarToCandidate = null;
      similarToList = null;
      similarToReads = [];
      similarToCandidates = [];
      notSimilarToReads = [];
      notSimilarToCandidates = [];
      discoverSimilarAnchor = null;
      similarAddPickerOpen = false;
    }
    syncViewFilterUrl("discover", { discoverSort: nextSort });
  }
  function genreForView(view: FilterableView) {
    if (view === "saved") return savedGenres[0] ?? "";
    if (view === "decisions") return decisionsGenre;
    return discoverGenres[0] ?? "";
  }
  function includedGenresForView(view: FilterableView): string[] {
    if (view === "saved") return savedGenres;
    if (view === "decisions") return decisionsGenre.trim() ? [decisionsGenre.trim()] : [];
    return discoverGenres;
  }
  function includeGenreSelectValue(view: FilterableView): string {
    // Track reactive inclusions so Svelte resets the select back to its placeholder after each pick.
    void includedGenresForView(view).length;
    return "";
  }
  function lengthForView(view: FilterableView): BookLengthBucket {
    if (view === "saved") return savedLength;
    if (view === "discover") return discoverLength;
    return "";
  }
  function setLengthForView(view: FilterableView, value: string) {
    recommendationsImmediate = false;
    const normalized = normalizeBookLength(value);
    if (view === "saved") {
      if (savedLength === normalized) return;
      savedLength = normalized;
      syncViewFilterUrl("saved", { length: normalized });
    } else if (view === "discover") {
      if (discoverLength === normalized) return;
      discoverLength = normalized;
      syncViewFilterUrl("discover", { length: normalized });
    }
  }
  function excludedGenresForView(view: FilterableView): string[] {
    if (view === "saved") return savedExcludedGenres;
    if (view === "discover") return discoverExcludedGenres;
    return [];
  }
  function seriesModeForView(view: FilterableView): SeriesMode {
    if (view === "saved") return savedSeriesMode;
    if (view === "discover") return discoverSeriesMode;
    return "all";
  }
  function authorFamiliarityForView(view: FilterableView): AuthorFamiliarity {
    if (view === "saved") return savedAuthorFamiliarity;
    if (view === "discover") return discoverAuthorFamiliarity;
    return "all";
  }
  function countryFamiliarityForView(view: FilterableView): CountryFamiliarity {
    if (view === "saved") return savedCountryFamiliarity;
    if (view === "discover") return discoverCountryFamiliarity;
    return "all";
  }
  function releaseStatusForView(view: FilterableView): ReleaseStatus {
    if (view === "saved") return savedReleaseStatus;
    if (view === "discover") return discoverReleaseStatus;
    return "all";
  }
  function awardForView(view: FilterableView): string {
    if (view === "saved") return savedAward;
    if (view === "discover") return discoverAward;
    return "";
  }
  function honorLevelForView(view: FilterableView): HonorLevelFilter {
    if (view === "saved") return savedHonorLevel;
    if (view === "discover") return discoverHonorLevel;
    return "";
  }
  function excludeGenreSelectValue(view: FilterableView): string {
    // Track reactive exclusions so Svelte resets the select back to its placeholder after each pick.
    void excludedGenresForView(view).length;
    return "";
  }
  function resolvePublicationYearRange(
    afterInput: string,
    beforeInput: string,
  ): {
    publishedAfter: number | null;
    publishedBefore: number | null;
    error: string;
  } {
    const trimmedAfter = afterInput.trim();
    const trimmedBefore = beforeInput.trim();
    const parsedAfter = readPublicationYear(trimmedAfter);
    const parsedBefore = readPublicationYear(trimmedBefore);
    if (trimmedAfter.length >= 4 && parsedAfter === null) {
      return {
        publishedAfter: null,
        publishedBefore: null,
        error: `Enter a four-digit year between ${MIN_PUBLICATION_YEAR} and ${MAX_PUBLICATION_YEAR}.`,
      };
    }
    if (trimmedBefore.length >= 4 && parsedBefore === null) {
      return {
        publishedAfter: null,
        publishedBefore: null,
        error: `Enter a four-digit year between ${MIN_PUBLICATION_YEAR} and ${MAX_PUBLICATION_YEAR}.`,
      };
    }
    if (
      parsedAfter !== null &&
      parsedBefore !== null &&
      parsedAfter > parsedBefore
    ) {
      return {
        publishedAfter: null,
        publishedBefore: null,
        error: "From year must be earlier than or equal to To year.",
      };
    }
    return {
      publishedAfter: parsedAfter,
      publishedBefore: parsedBefore,
      error: "",
    };
  }
  function formatPublicationYearRangeSummary(
    publishedAfter: number | null,
    publishedBefore: number | null,
  ): string {
    if (publishedAfter !== null && publishedBefore !== null) {
      return `Showing books published ${publishedAfter}–${publishedBefore} · Undated books hidden`;
    }
    if (publishedAfter !== null) {
      return `Showing books published ${publishedAfter} or later · Undated books hidden`;
    }
    if (publishedBefore !== null) {
      return `Showing books published ${publishedBefore} or earlier · Undated books hidden`;
    }
    return "";
  }
  function syncViewFilterUrl(
    targetView: "discover" | "saved",
    overrides?: {
      searchQuery?: string;
      searchMode?: SearchMode;
      genre?: string;
      genres?: readonly string[];
      discoverSort?: DiscoverSort;
      shortlistSort?: ShortlistSort;
      discoverSourceId?: number | null;
      excludeGenres?: readonly string[];
      publishedAfter?: number | null;
      publishedBefore?: number | null;
      releaseStatus?: ReleaseStatus;
      award?: string;
      honorLevel?: HonorLevelFilter;
      seriesMode?: SeriesMode;
      authorFamiliarity?: AuthorFamiliarity;
      length?: BookLengthBucket;
      tag?: string;
      tags?: readonly string[];
      excludeTags?: readonly string[];
      ownedOnly?: boolean;
      bookFormat?: BookFormatFilter;
      challengeFilter?: ShortlistChallengeFilter;
      onLoanOnly?: boolean;
      onHoldOnly?: boolean;
      moods?: readonly BookMood[];
      pace?: BookPaceFilter;
      moodStrictness?: MoodStrictness;
      country?: string;
      countryFamiliarity?: CountryFamiliarity;
    },
  ) {
    if (typeof window === "undefined") return;
    if (activeView !== targetView) return;
    if (targetView === "discover" && digestMode) return;
    const activeRange =
      targetView === "saved" ? savedPublicationYearRange : discoverPublicationYearRange;
    const nextSearchQuery =
      overrides && "searchQuery" in overrides && overrides.searchQuery !== undefined
        ? overrides.searchQuery
        : targetView === "saved"
          ? savedSearch
          : discoverSearch;
    const nextSearchMode =
      overrides && "searchMode" in overrides && overrides.searchMode !== undefined
        ? readSearchMode(overrides.searchMode)
        : targetView === "saved"
          ? savedSearchMode
          : discoverSearchMode;
    const nextGenres =
      overrides && "genres" in overrides && overrides.genres !== undefined
        ? normalizeIncludeGenres(overrides.genres)
        : overrides && "genre" in overrides && overrides.genre !== undefined
          ? normalizeIncludeGenres(overrides.genre ? [overrides.genre] : [])
          : targetView === "saved"
            ? savedGenres
            : discoverGenres;
    const nextDiscoverSort =
      overrides &&
      "discoverSort" in overrides &&
      overrides.discoverSort !== undefined
        ? normalizeDiscoverSort(overrides.discoverSort)
        : discoverSort;
    const nextShortlistSort =
      overrides &&
      "shortlistSort" in overrides &&
      overrides.shortlistSort !== undefined
        ? normalizeShortlistSort(overrides.shortlistSort)
        : shortlistSort;
    const nextDiscoverSourceId =
      overrides && "discoverSourceId" in overrides
        ? overrides.discoverSourceId
        : effectiveDiscoverSourceId;
    const nextExcludedGenres =
      overrides?.excludeGenres ??
      (targetView === "saved" ? savedExcludedGenres : discoverExcludedGenres);
    const nextPublishedAfter =
      overrides && "publishedAfter" in overrides
        ? overrides.publishedAfter
        : activeRange.publishedAfter;
    const nextPublishedBefore =
      overrides && "publishedBefore" in overrides
        ? overrides.publishedBefore
        : activeRange.publishedBefore;
    const nextReleaseStatus =
      overrides &&
      "releaseStatus" in overrides &&
      overrides.releaseStatus !== undefined
        ? readReleaseStatus(overrides.releaseStatus)
        : targetView === "saved"
          ? savedReleaseStatus
          : discoverReleaseStatus;
    const nextAward =
      overrides && "award" in overrides && overrides.award !== undefined
        ? overrides.award.trim().slice(0, MAX_AWARD_NAME_LENGTH)
        : targetView === "saved"
          ? savedAward
          : discoverAward;
    const nextHonorLevel =
      overrides &&
      "honorLevel" in overrides &&
      overrides.honorLevel !== undefined
        ? normalizeHonorLevelFilter(overrides.honorLevel)
        : targetView === "saved"
          ? savedHonorLevel
          : discoverHonorLevel;
    const nextSeriesMode =
      overrides && "seriesMode" in overrides && overrides.seriesMode !== undefined
        ? readSeriesMode(overrides.seriesMode)
        : targetView === "saved"
          ? savedSeriesMode
          : discoverSeriesMode;
    const nextAuthorFamiliarity =
      overrides &&
      "authorFamiliarity" in overrides &&
      overrides.authorFamiliarity !== undefined
        ? readAuthorFamiliarity(overrides.authorFamiliarity)
        : targetView === "saved"
          ? savedAuthorFamiliarity
          : discoverAuthorFamiliarity;
    const nextLength =
      overrides && "length" in overrides && overrides.length !== undefined
        ? normalizeBookLength(overrides.length)
        : targetView === "saved"
          ? savedLength
          : discoverLength;
    const nextTagFilters =
      targetView === "saved"
        ? normalizePersonalTagFilterLists(
            overrides && "tags" in overrides && overrides.tags !== undefined
              ? overrides.tags
              : overrides && "tag" in overrides && overrides.tag !== undefined
                ? overrides.tag
                  ? [overrides.tag]
                  : []
                : savedSelectedTags,
            overrides &&
              "excludeTags" in overrides &&
              overrides.excludeTags !== undefined
              ? overrides.excludeTags
              : savedExcludedTags,
          )
        : { tags: [], excludeTags: [] };
    const nextTag = nextTagFilters.tags[0] ?? "";
    const nextTags = nextTagFilters.tags;
    const nextExcludeTags = nextTagFilters.excludeTags;
    const nextOwnedOnly =
      overrides && "ownedOnly" in overrides && overrides.ownedOnly !== undefined
        ? Boolean(overrides.ownedOnly)
        : targetView === "saved"
          ? savedOwnedOnly
          : false;
    const nextBookFormat =
      overrides && "bookFormat" in overrides && overrides.bookFormat !== undefined
        ? normalizeBookFormatFilter(overrides.bookFormat)
        : targetView === "saved"
          ? savedBookFormat
          : "";
    const nextChallengeFilter =
      overrides &&
      "challengeFilter" in overrides &&
      overrides.challengeFilter !== undefined
        ? normalizeShortlistChallengeFilter(overrides.challengeFilter)
        : targetView === "saved"
          ? savedChallengeFilter
          : "";
    const nextOnLoanOnly =
      overrides && "onLoanOnly" in overrides && overrides.onLoanOnly !== undefined
        ? Boolean(overrides.onLoanOnly)
        : targetView === "saved"
          ? savedOnLoanOnly
          : false;
    const nextOnHoldOnly =
      overrides && "onHoldOnly" in overrides && overrides.onHoldOnly !== undefined
        ? Boolean(overrides.onHoldOnly)
        : targetView === "saved"
          ? savedOnHoldOnly
          : false;
    const nextMoods =
      overrides && "moods" in overrides && overrides.moods !== undefined
        ? normalizeMoods(overrides.moods)
        : targetView === "saved"
          ? savedMoods
          : discoverMoods;
    const nextPace =
      overrides && "pace" in overrides && overrides.pace !== undefined
        ? normalizePaceFilter(overrides.pace)
        : targetView === "saved"
          ? savedPace
          : discoverPace;
    const nextMoodStrictness =
      overrides &&
      "moodStrictness" in overrides &&
      overrides.moodStrictness !== undefined
        ? normalizeMoodStrictness(overrides.moodStrictness)
        : targetView === "saved"
          ? savedMoodStrictness
          : discoverMoodStrictness;
    const currentLocation = new URL(window.location.href);
    const nextUrl = buildViewUrl(currentLocation, {
      view: targetView,
      decisionFilter,
      digestMode: targetView === "discover" ? false : digestMode,
      discoverSourceId: targetView === "discover" ? nextDiscoverSourceId : null,
      similarToRead: targetView === "discover" ? similarToRead : null,
      similarToCandidate: targetView === "discover" ? similarToCandidate : null,
      similarToList: targetView === "discover" ? similarToList : null,
      similarToReads: targetView === "discover" ? similarToReads : [],
      similarToCandidates: targetView === "discover" ? similarToCandidates : [],
      notSimilarToReads: targetView === "discover" ? notSimilarToReads : [],
      notSimilarToCandidates:
        targetView === "discover" ? notSimilarToCandidates : [],
      searchQuery: nextSearchQuery,
      searchMode: nextSearchMode,
      genres: nextGenres,
      discoverSort: targetView === "discover" ? nextDiscoverSort : "score",
      shortlistSort: targetView === "saved" ? nextShortlistSort : "score",
      excludeGenres: nextExcludedGenres,
      publishedAfter: nextPublishedAfter,
      publishedBefore: nextPublishedBefore,
      releaseStatus: nextReleaseStatus,
      award: nextAward,
      honorLevel: nextHonorLevel,
      seriesMode: nextSeriesMode,
      authorFamiliarity: nextAuthorFamiliarity,
      length: nextLength,
      tag: targetView === "saved" ? nextTag : "",
      tags: targetView === "saved" ? nextTags : [],
      excludeTags: targetView === "saved" ? nextExcludeTags : [],
      ownedOnly: targetView === "saved" ? nextOwnedOnly : false,
      bookFormat: targetView === "saved" ? nextBookFormat : "",
      challengeFilter: targetView === "saved" ? nextChallengeFilter : "",
      onLoanOnly: targetView === "saved" ? nextOnLoanOnly : false,
      onHoldOnly: targetView === "saved" ? nextOnHoldOnly : false,
      moods: nextMoods,
      pace: nextPace,
      moodStrictness: nextMoodStrictness,
      translatedOnly:
        targetView === "saved" ? savedTranslatedOnly : discoverTranslatedOnly,
      originalLanguage:
        targetView === "saved" ? savedOriginalLanguage : discoverOriginalLanguage,
      country:
        overrides && "country" in overrides && overrides.country !== undefined
          ? overrides.country
          : targetView === "saved"
            ? savedCountry
            : discoverCountry,
      countryFamiliarity:
        overrides &&
        "countryFamiliarity" in overrides &&
        overrides.countryFamiliarity !== undefined
          ? readCountryFamiliarity(overrides.countryFamiliarity)
          : targetView === "saved"
            ? savedCountryFamiliarity
            : discoverCountryFamiliarity,
      settingPlace:
        targetView === "saved" ? savedSettingPlace : discoverSettingPlace,
      settingPeriod:
        targetView === "saved" ? savedSettingPeriod : discoverSettingPeriod,
      clearDigestPeriod: !digestMode,
    });
    if (nextUrl.href !== currentLocation.href) {
      void goto(nextUrl, { replaceState: true, shallow: true });
    }
  }
  function syncExcludedGenresUrl(
    targetView: "discover" | "saved",
    nextExcludedGenres: readonly string[],
  ) {
    syncViewFilterUrl(targetView, { excludeGenres: nextExcludedGenres });
  }
  function setPublicationYearForView(
    view: FilterableView,
    bound: "after" | "before",
    value: string,
  ) {
    if (view !== "discover" && view !== "saved") return;
    recommendationsImmediate = false;
    if (view === "saved") {
      if (bound === "after") savedPublishedAfterInput = value;
      else savedPublishedBeforeInput = value;
      const nextRange = resolvePublicationYearRange(
        bound === "after" ? value : savedPublishedAfterInput,
        bound === "before" ? value : savedPublishedBeforeInput,
      );
      if (!nextRange.error) {
        syncViewFilterUrl("saved", {
          publishedAfter: nextRange.publishedAfter,
          publishedBefore: nextRange.publishedBefore,
        });
      }
      return;
    }
    if (bound === "after") discoverPublishedAfterInput = value;
    else discoverPublishedBeforeInput = value;
    const nextRange = resolvePublicationYearRange(
      bound === "after" ? value : discoverPublishedAfterInput,
      bound === "before" ? value : discoverPublishedBeforeInput,
    );
    if (!nextRange.error) {
      syncViewFilterUrl("discover", {
        publishedAfter: nextRange.publishedAfter,
        publishedBefore: nextRange.publishedBefore,
      });
    }
  }
  function clearPublicationYearsForView(view: FilterableView) {
    if (view !== "discover" && view !== "saved") return;
    recommendationsImmediate = false;
    if (view === "saved") {
      if (!savedPublishedAfterInput && !savedPublishedBeforeInput) return;
      savedPublishedAfterInput = "";
      savedPublishedBeforeInput = "";
      syncViewFilterUrl("saved", { publishedAfter: null, publishedBefore: null });
      return;
    }
    if (!discoverPublishedAfterInput && !discoverPublishedBeforeInput) return;
    discoverPublishedAfterInput = "";
    discoverPublishedBeforeInput = "";
    syncViewFilterUrl("discover", { publishedAfter: null, publishedBefore: null });
  }
  function setSeriesModeForView(view: FilterableView, value: string) {
    if (view !== "discover" && view !== "saved") return;
    const nextMode = readSeriesMode(value);
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedSeriesMode === nextMode) return;
      savedSeriesMode = nextMode;
      syncViewFilterUrl("saved", { seriesMode: nextMode });
      return;
    }
    if (discoverSeriesMode === nextMode) return;
    discoverSeriesMode = nextMode;
    syncViewFilterUrl("discover", { seriesMode: nextMode });
  }
  function setAuthorFamiliarityForView(view: FilterableView, value: string) {
    if (view !== "discover" && view !== "saved") return;
    const nextFamiliarity = readAuthorFamiliarity(value);
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedAuthorFamiliarity === nextFamiliarity) return;
      savedAuthorFamiliarity = nextFamiliarity;
      syncViewFilterUrl("saved", { authorFamiliarity: nextFamiliarity });
      return;
    }
    if (discoverAuthorFamiliarity === nextFamiliarity) return;
    discoverAuthorFamiliarity = nextFamiliarity;
    syncViewFilterUrl("discover", { authorFamiliarity: nextFamiliarity });
  }
  function setCountryFamiliarityForView(view: FilterableView, value: string) {
    if (view !== "discover" && view !== "saved") return;
    const nextFamiliarity = readCountryFamiliarity(value);
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedCountryFamiliarity === nextFamiliarity) return;
      savedCountryFamiliarity = nextFamiliarity;
      syncViewFilterUrl("saved", { countryFamiliarity: nextFamiliarity });
      return;
    }
    if (discoverCountryFamiliarity === nextFamiliarity) return;
    discoverCountryFamiliarity = nextFamiliarity;
    syncViewFilterUrl("discover", { countryFamiliarity: nextFamiliarity });
  }
  let upcomingCalendarExporting = $state(false);
  let upcomingCalendarExportError = $state("");

  async function downloadUpcomingCalendar(
    scope: "shortlist" | "discover",
    authorFamiliarity: string,
  ) {
    if (typeof window === "undefined" || upcomingCalendarExporting) return;
    upcomingCalendarExporting = true;
    upcomingCalendarExportError = "";
    const params = new URLSearchParams({ scope });
    if (authorFamiliarity && authorFamiliarity !== "all") {
      params.set("author_familiarity", authorFamiliarity);
    }
    const fallbackErrorMessage =
      "Could not export upcoming releases as an iCalendar (.ics) file. Please try again in a moment.";
    try {
      const response = await fetch(`/api/export/upcoming-releases?${params.toString()}`, {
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
      const filename =
        filenameMatch?.[1]?.trim() ||
        `bookward-upcoming-${scope}-${fallbackDate}.ics`;
      if (typeof URL !== "undefined" && typeof URL.createObjectURL === "function") {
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
    } catch (error) {
      upcomingCalendarExportError = clientFetchErrorMessage(
        error,
        fallbackErrorMessage,
      );
    } finally {
      upcomingCalendarExporting = false;
    }
  }

  function setReleaseStatusForView(view: FilterableView, value: string) {
    if (view !== "discover" && view !== "saved") return;
    const nextStatus = readReleaseStatus(value);
    upcomingCalendarExportError = "";
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedReleaseStatus === nextStatus) return;
      savedReleaseStatus = nextStatus;
      syncViewFilterUrl("saved", { releaseStatus: nextStatus });
      return;
    }
    if (discoverReleaseStatus === nextStatus) return;
    discoverReleaseStatus = nextStatus;
    syncViewFilterUrl("discover", { releaseStatus: nextStatus });
  }
  function setAwardForView(view: FilterableView, value: string) {
    if (view !== "discover" && view !== "saved") return;
    const nextAward = value.slice(0, MAX_AWARD_NAME_LENGTH);
    recommendationsImmediate = false;
    if (view === "saved") {
      savedAward = nextAward;
      syncViewFilterUrl("saved", { award: nextAward });
      return;
    }
    discoverAward = nextAward;
    syncViewFilterUrl("discover", { award: nextAward });
  }
  function setHonorLevelForView(view: FilterableView, value: string) {
    if (view !== "discover" && view !== "saved") return;
    const nextHonor = normalizeHonorLevelFilter(value);
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedHonorLevel === nextHonor) return;
      savedHonorLevel = nextHonor;
      syncViewFilterUrl("saved", { honorLevel: nextHonor });
      return;
    }
    if (discoverHonorLevel === nextHonor) return;
    discoverHonorLevel = nextHonor;
    syncViewFilterUrl("discover", { honorLevel: nextHonor });
  }
  function savedIncludeTagSelectValue(): string {
    // Track reactive selections so Svelte resets the select back to its placeholder after each pick.
    void savedSelectedTags.length;
    return "";
  }
  function savedExcludeTagSelectValue(): string {
    void savedExcludedTags.length;
    return "";
  }
  function addSavedIncludedTag(value: string) {
    if (!value) return;
    const next = addIncludedTagFilter(
      savedSelectedTags,
      savedExcludedTags,
      value,
    );
    savedSelectedTags = next.tags;
    savedExcludedTags = next.excludeTags;
    syncViewFilterUrl("saved", {
      tags: savedSelectedTags,
      excludeTags: savedExcludedTags,
    });
  }
  function addSavedExcludedTag(value: string) {
    if (!value) return;
    const next = addExcludedTagFilter(
      savedSelectedTags,
      savedExcludedTags,
      value,
    );
    savedSelectedTags = next.tags;
    savedExcludedTags = next.excludeTags;
    syncViewFilterUrl("saved", {
      tags: savedSelectedTags,
      excludeTags: savedExcludedTags,
    });
  }
  function removeSavedIncludedTag(targetTag: string) {
    savedSelectedTags = removePersonalTag(savedSelectedTags, targetTag);
    syncViewFilterUrl("saved", {
      tags: savedSelectedTags,
      excludeTags: savedExcludedTags,
    });
  }
  function removeSavedExcludedTag(targetTag: string) {
    savedExcludedTags = removePersonalTag(savedExcludedTags, targetTag);
    syncViewFilterUrl("saved", {
      tags: savedSelectedTags,
      excludeTags: savedExcludedTags,
    });
  }
  function clearSavedTagFilters() {
    if (savedSelectedTags.length === 0 && savedExcludedTags.length === 0) return;
    savedSelectedTags = [];
    savedExcludedTags = [];
    syncViewFilterUrl("saved", { tags: [], excludeTags: [] });
  }
  function setSavedOwnedOnly(value: boolean) {
    savedOwnedOnly = value;
    syncViewFilterUrl("saved", { ownedOnly: value });
  }
  function setSavedBookFormat(value: string) {
    const normalized = normalizeBookFormatFilter(value);
    savedBookFormat = normalized;
    syncViewFilterUrl("saved", { bookFormat: normalized });
  }
  function setSavedOnLoanOnly(value: boolean) {
    savedOnLoanOnly = value;
    syncViewFilterUrl("saved", { onLoanOnly: value });
  }
  function setSavedOnHoldOnly(value: boolean) {
    savedOnHoldOnly = value;
    syncViewFilterUrl("saved", { onHoldOnly: value });
  }
  function setSavedPace(value: BookPaceFilter) {
    const normalized = normalizePaceFilter(value);
    savedPace = normalized;
    syncViewFilterUrl("saved", { pace: normalized });
  }
  function toggleSavedPace(pace: BookPace) {
    setSavedPace(savedPace === pace ? "" : pace);
  }
  function toggleSavedMood(mood: BookMood) {
    const nextMoods = savedMoods.includes(mood)
      ? savedMoods.filter((entry) => entry !== mood)
      : normalizeMoods([...savedMoods, mood]);
    savedMoods = nextMoods;
    syncViewFilterUrl("saved", { moods: nextMoods });
  }
  function setSavedMoodStrictness(value: MoodStrictness) {
    const normalized = normalizeMoodStrictness(value);
    savedMoodStrictness = normalized;
    syncViewFilterUrl("saved", { moodStrictness: normalized });
  }
  function setDiscoverPace(value: BookPaceFilter) {
    const normalized = normalizePaceFilter(value);
    discoverPace = normalized;
    syncViewFilterUrl("discover", { pace: normalized });
  }
  function toggleDiscoverPace(pace: BookPace) {
    setDiscoverPace(discoverPace === pace ? "" : pace);
  }
  function toggleDiscoverMood(mood: BookMood) {
    const nextMoods = discoverMoods.includes(mood)
      ? discoverMoods.filter((entry) => entry !== mood)
      : normalizeMoods([...discoverMoods, mood]);
    discoverMoods = nextMoods;
    syncViewFilterUrl("discover", { moods: nextMoods });
  }
  function setDiscoverMoodStrictness(value: MoodStrictness) {
    const normalized = normalizeMoodStrictness(value);
    discoverMoodStrictness = normalized;
    syncViewFilterUrl("discover", { moodStrictness: normalized });
  }
  function updateReadingSpeedPreferences(patch: Partial<ReadingSpeedPreferences>) {
    readingSpeedPreferences = saveReadingSpeedPreferences(
      { ...readingSpeedPreferences, ...patch },
      readingSpeedProfileId,
    );
  }
  function setGenreForView(view: FilterableView, value: string) {
    recommendationsImmediate = false;
    const cleaned = value.trim();
    const targetNorm = cleaned.toLowerCase();
    if (view === "saved") {
      savedGenres = cleaned ? normalizeIncludeGenres([cleaned]) : [];
      let nextExcluded = savedExcludedGenres;
      if (
        targetNorm &&
        savedExcludedGenres.some((item) => item.trim().toLowerCase() === targetNorm)
      ) {
        nextExcluded = savedExcludedGenres.filter(
          (item) => item.trim().toLowerCase() !== targetNorm,
        );
        savedExcludedGenres = nextExcluded;
      }
      syncViewFilterUrl("saved", { genres: savedGenres, excludeGenres: nextExcluded });
    } else if (view === "decisions") {
      decisionsLoadError = "";
      decisionsGenre = value;
    } else {
      discoverGenres = cleaned ? normalizeIncludeGenres([cleaned]) : [];
      let nextExcluded = discoverExcludedGenres;
      if (
        targetNorm &&
        discoverExcludedGenres.some((item) => item.trim().toLowerCase() === targetNorm)
      ) {
        nextExcluded = discoverExcludedGenres.filter(
          (item) => item.trim().toLowerCase() !== targetNorm,
        );
        discoverExcludedGenres = nextExcluded;
      }
      syncViewFilterUrl("discover", { genres: discoverGenres, excludeGenres: nextExcluded });
    }
  }
  function addGenreForView(view: FilterableView, rawGenre: string) {
    if (view === "decisions") {
      setGenreForView(view, rawGenre);
      return;
    }
    const cleaned = canonicalGenreForView(view, rawGenre).trim();
    if (!cleaned) return;
    const targetNorm = cleaned.toLowerCase();
    recommendationsImmediate = false;
    if (view === "saved") {
      if (
        savedGenres.length >= MAX_INCLUDE_GENRES ||
        savedGenres.some((item) => item.trim().toLowerCase() === targetNorm)
      ) {
        return;
      }
      savedGenres = normalizeIncludeGenres([...savedGenres, cleaned]);
      let nextExcluded = savedExcludedGenres;
      if (
        savedExcludedGenres.some((item) => item.trim().toLowerCase() === targetNorm)
      ) {
        nextExcluded = savedExcludedGenres.filter(
          (item) => item.trim().toLowerCase() !== targetNorm,
        );
        savedExcludedGenres = nextExcluded;
      }
      syncViewFilterUrl("saved", { genres: savedGenres, excludeGenres: nextExcluded });
      return;
    }
    if (
      discoverGenres.length >= MAX_INCLUDE_GENRES ||
      discoverGenres.some((item) => item.trim().toLowerCase() === targetNorm)
    ) {
      return;
    }
    discoverGenres = normalizeIncludeGenres([...discoverGenres, cleaned]);
    let nextExcluded = discoverExcludedGenres;
    if (
      discoverExcludedGenres.some((item) => item.trim().toLowerCase() === targetNorm)
    ) {
      nextExcluded = discoverExcludedGenres.filter(
        (item) => item.trim().toLowerCase() !== targetNorm,
      );
      discoverExcludedGenres = nextExcluded;
    }
    syncViewFilterUrl("discover", { genres: discoverGenres, excludeGenres: nextExcluded });
  }
  function removeGenreForView(view: FilterableView, targetGenre: string) {
    if (view === "decisions") {
      setGenreForView(view, "");
      return;
    }
    const targetNorm = targetGenre.trim().toLowerCase();
    if (!targetNorm) return;
    recommendationsImmediate = false;
    if (view === "saved") {
      savedGenres = savedGenres.filter(
        (item) => item.trim().toLowerCase() !== targetNorm,
      );
      syncViewFilterUrl("saved", { genres: savedGenres });
      return;
    }
    discoverGenres = discoverGenres.filter(
      (item) => item.trim().toLowerCase() !== targetNorm,
    );
    syncViewFilterUrl("discover", { genres: discoverGenres });
  }
  function clearGenresForView(view: FilterableView) {
    if (view !== "discover" && view !== "saved") return;
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedGenres.length === 0) return;
      savedGenres = [];
      syncViewFilterUrl("saved", { genres: savedGenres });
      return;
    }
    if (discoverGenres.length === 0) return;
    discoverGenres = [];
    syncViewFilterUrl("discover", { genres: discoverGenres });
  }
  function addExcludedGenreForView(view: FilterableView, rawGenre: string) {
    if (view !== "discover" && view !== "saved") return;
    const cleaned = canonicalGenreForView(view, rawGenre).trim();
    if (!cleaned) return;
    const targetNorm = cleaned.toLowerCase();
    recommendationsImmediate = false;
    if (view === "saved") {
      if (
        savedExcludedGenres.length >= MAX_EXCLUDE_GENRES ||
        savedExcludedGenres.some((item) => item.trim().toLowerCase() === targetNorm)
      ) {
        return;
      }
      savedExcludedGenres = normalizeExcludeGenres([...savedExcludedGenres, cleaned]);
      if (savedGenres.some((item) => item.trim().toLowerCase() === targetNorm)) {
        savedGenres = savedGenres.filter(
          (item) => item.trim().toLowerCase() !== targetNorm,
        );
      }
      syncViewFilterUrl("saved", {
        genres: savedGenres,
        excludeGenres: savedExcludedGenres,
      });
      return;
    }
    if (
      discoverExcludedGenres.length >= MAX_EXCLUDE_GENRES ||
      discoverExcludedGenres.some((item) => item.trim().toLowerCase() === targetNorm)
    ) {
      return;
    }
    discoverExcludedGenres = normalizeExcludeGenres([
      ...discoverExcludedGenres,
      cleaned,
    ]);
    if (discoverGenres.some((item) => item.trim().toLowerCase() === targetNorm)) {
      discoverGenres = discoverGenres.filter(
        (item) => item.trim().toLowerCase() !== targetNorm,
      );
    }
    syncViewFilterUrl("discover", {
      genres: discoverGenres,
      excludeGenres: discoverExcludedGenres,
    });
  }
  function removeExcludedGenreForView(view: FilterableView, targetGenre: string) {
    if (view !== "discover" && view !== "saved") return;
    const targetNorm = targetGenre.trim().toLowerCase();
    if (!targetNorm) return;
    recommendationsImmediate = false;
    if (view === "saved") {
      savedExcludedGenres = savedExcludedGenres.filter(
        (item) => item.trim().toLowerCase() !== targetNorm,
      );
      syncExcludedGenresUrl("saved", savedExcludedGenres);
      return;
    }
    discoverExcludedGenres = discoverExcludedGenres.filter(
      (item) => item.trim().toLowerCase() !== targetNorm,
    );
    syncExcludedGenresUrl("discover", discoverExcludedGenres);
  }
  function clearExcludedGenresForView(view: FilterableView) {
    if (view !== "discover" && view !== "saved") return;
    recommendationsImmediate = false;
    if (view === "saved") {
      if (savedExcludedGenres.length === 0) return;
      savedExcludedGenres = [];
      syncExcludedGenresUrl("saved", savedExcludedGenres);
      return;
    }
    if (discoverExcludedGenres.length === 0) return;
    discoverExcludedGenres = [];
    syncExcludedGenresUrl("discover", discoverExcludedGenres);
  }
  function mergeGenres(...lists: ReadonlyArray<ReadonlyArray<string>>) {
    const seen = new Map<string, string>();
    for (const list of lists) {
      for (const raw of list) {
        const cleaned = raw.trim();
        if (cleaned && !seen.has(cleaned.toLowerCase())) {
          seen.set(cleaned.toLowerCase(), cleaned);
        }
      }
    }
    return [...seen.values()].sort((left, right) => left.localeCompare(right));
  }
  function matchesLoanFilters(
    loan: PageBook["active_loan"],
    onLoanOnly: boolean,
    onHoldOnly: boolean,
  ) {
    if (onLoanOnly && onHoldOnly) return Boolean(loan);
    if (onHoldOnly) return isLibraryHold(loan);
    return !onLoanOnly || isBorrowedOrLentLoan(loan);
  }

  function matchesBookFilter(
    book: PageBook,
    searchQuery: string,
    selectedGenres: readonly string[] | string,
    selectedSourceId: number | null = null,
    excludedGenres: readonly string[] = [],
    publishedAfter: number | null = null,
    publishedBefore: number | null = null,
    selectedLength: BookLengthBucket = "",
    selectedSeriesMode: SeriesMode = "all",
    selectedAuthorFamiliarity: AuthorFamiliarity = "all",
    selectedReleaseStatus: ReleaseStatus = "all",
    selectedTags: readonly string[] | string = [],
    ownedOnly = false,
    selectedBookFormat: BookFormatFilter = "",
    onLoanOnly = false,
    selectedTimeBudget: ShortlistTimeBudgetFilter = "",
    speedPreferences: ReadingSpeedPreferences = DEFAULT_READING_SPEED_PREFERENCES,
    onHoldOnly = false,
    selectedAward = "",
    selectedHonorLevel: HonorLevelFilter = "",
    excludedTags: readonly string[] = [],
  ) {
    const query = searchQuery.trim().toLowerCase();
    const includedGenres = (
      Array.isArray(selectedGenres)
        ? selectedGenres
        : typeof selectedGenres === "string" && selectedGenres.trim()
          ? [selectedGenres]
          : []
    )
      .map((item) => item.trim().toLowerCase())
      .filter(Boolean);
    const bookGenres = bookGenreValues(book).map((item) =>
      item.trim().toLowerCase(),
    );
    const excluded =
      excludedGenres.length > 0
        ? new Set(
            excludedGenres
              .map((item) => item.trim().toLowerCase())
              .filter(Boolean),
          )
        : null;
    if (publishedAfter !== null || publishedBefore !== null) {
      const releaseYear = parseBookPublicationYear(
        book.published_on,
        book.published_kind,
        book.first_publication_year,
      );
      if (releaseYear === null) return false;
      if (publishedAfter !== null && releaseYear < publishedAfter) return false;
      if (publishedBefore !== null && releaseYear > publishedBefore) return false;
    }
    if (
      !matchesBookReleaseStatus(
        book.published_on,
        book.published_kind,
        selectedReleaseStatus,
        undefined,
        book.first_publication_year,
      )
    ) {
      return false;
    }
    const isStandalone =
      typeof book.is_standalone === "boolean"
        ? book.is_standalone
        : !book.series_label && !book.series_name && !book.series_volume;
    const matchesSeriesMode =
      selectedSeriesMode === "standalone"
        ? isStandalone
        : selectedSeriesMode === "started_series"
          ? book.series_continuation === true
          : selectedSeriesMode === "series_starter"
            ? isSeriesStarter(book)
            : true;
    const matchesAuthorFamiliarity =
      selectedAuthorFamiliarity === "read_authors"
        ? book.known_author === true
        : selectedAuthorFamiliarity === "new_authors"
          ? book.known_author !== true
          : selectedAuthorFamiliarity === "followed_authors"
            ? isAuthorFollowed(book.author, followedAuthorKeys)
            : true;
    const tags = book.tags ?? [];
    return (
      matchesSeriesMode &&
      matchesAuthorFamiliarity &&
      (!query ||
        `${book.title} ${book.author} ${book.narrator ?? ""} ${book.translator ?? ""} ${book.original_language ?? ""} ${book.country ?? ""} ${(book.setting_places ?? []).join(" ")} ${(book.setting_periods ?? []).join(" ")} ${book.recommended_by ?? ""} ${book.series_label ?? ""} ${book.series_name ?? ""} ${book.genres.join(" ")} ${tags.join(" ")} ${book.synopsis} ${book.note ?? ""} ${book.shelf_location ?? ""} ${book.acquisition_source ?? ""}`
          .toLowerCase()
          .includes(query)) &&
      (includedGenres.length === 0 ||
        includedGenres.every((genre) => bookGenres.includes(genre))) &&
      matchesPersonalTagFilters(tags, {
        tags: selectedTags,
        excludeTags: excludedTags,
      }) &&
      (!ownedOnly || book.owned === true) &&
      (!selectedBookFormat ||
        normalizeBookFormat(book.book_format) === selectedBookFormat) &&
      matchesLoanFilters(book.active_loan, onLoanOnly, onHoldOnly) &&
      matchesBookAwardFilter(book.awards, {
        award: selectedAward,
        honorLevel: selectedHonorLevel,
      }) &&
      (!excluded ||
        excluded.size === 0 ||
        !bookGenres.some((item) => excluded.has(item))) &&
      (selectedSourceId === null || book.source_id === selectedSourceId) &&
      matchesBookLength(book.page_count, selectedLength) &&
      matchesTimeBudgetBucket(book, selectedTimeBudget, speedPreferences)
    );
  }
  function normalizeBookProvenance(book: PageBook): PageBook {
    return book.status === "recommended" || !book.recommendation_run_id
      ? book
      : { ...book, recommendation_run_id: "" };
  }
  function withStatusOverride(book: PageBook): PageBook {
    const status = bookStatusOverrides[book.id];
    const note = bookNoteOverrides[book.id];
    const tags = bookTagsOverrides[book.id];
    const savedAtOverride = bookSavedAtOverrides[book.id];
    const shortlistPosOverride = bookShortlistPositionOverrides[book.id];
    const ownedOverride = bookOwnedOverrides[book.id];
    const formatOverride =
      book.id in bookFormatOverrides ? bookFormatOverrides[book.id] : undefined;
    const narratorOverride =
      book.id in bookNarratorOverrides
        ? bookNarratorOverrides[book.id]
        : undefined;
    const translatorOverride =
      book.id in bookTranslatorOverrides
        ? bookTranslatorOverrides[book.id]
        : undefined;
    const originalLanguageOverride =
      book.id in bookOriginalLanguageOverrides
        ? bookOriginalLanguageOverrides[book.id]
        : undefined;
    const countryOverride =
      book.id in bookCountryOverrides
        ? bookCountryOverrides[book.id]
        : undefined;
    const audioMinutesOverride =
      book.id in bookAudioMinutesOverrides
        ? bookAudioMinutesOverrides[book.id]
        : undefined;
    const recommendedByOverride =
      book.id in bookRecommendedByOverrides
        ? bookRecommendedByOverrides[book.id]
        : undefined;
    const shelfAcquisitionOverride =
      book.id in bookShelfAcquisitionOverrides
        ? bookShelfAcquisitionOverrides[book.id]
        : undefined;
    const moodsOverride =
      book.id in bookMoodsOverrides ? bookMoodsOverrides[book.id] : undefined;
    const paceOverride =
      book.id in bookPaceOverrides ? bookPaceOverrides[book.id] : undefined;
    const dnfOverride =
      book.id in bookDnfOverrides ? bookDnfOverrides[book.id] : undefined;
    const loanOverride =
      book.id in bookLoanOverrides ? bookLoanOverrides[book.id] : undefined;
    const awardOverride =
      book.id in bookAwardOverrides ? bookAwardOverrides[book.id] : undefined;
    const copyOverride =
      book.id in bookCopyOverrides ? bookCopyOverrides[book.id] : undefined;
    const componentOverride =
      book.id in bookComponentOverrides
        ? bookComponentOverrides[book.id]
        : undefined;
    const companionLinkOverride =
      book.id in bookCompanionLinkOverrides
        ? bookCompanionLinkOverrides[book.id]
        : undefined;
    const contentWarningsOverride =
      book.id in bookContentWarningsOverrides
        ? bookContentWarningsOverrides[book.id]
        : undefined;
    const coverUrlOverride =
      book.id in bookCoverUrlOverrides
        ? bookCoverUrlOverrides[book.id]
        : undefined;
    const patched =
      status === undefined &&
      note === undefined &&
      tags === undefined &&
      savedAtOverride === undefined &&
      shortlistPosOverride === undefined &&
      ownedOverride === undefined &&
      formatOverride === undefined &&
      narratorOverride === undefined &&
      translatorOverride === undefined &&
      originalLanguageOverride === undefined &&
      countryOverride === undefined &&
      audioMinutesOverride === undefined &&
      recommendedByOverride === undefined &&
      shelfAcquisitionOverride === undefined &&
      moodsOverride === undefined &&
      paceOverride === undefined &&
      dnfOverride === undefined &&
      loanOverride === undefined &&
      awardOverride === undefined &&
      copyOverride === undefined &&
      componentOverride === undefined &&
      companionLinkOverride === undefined &&
      contentWarningsOverride === undefined &&
      coverUrlOverride === undefined
        ? book
        : {
            ...book,
            ...(status !== undefined ? { status } : {}),
            ...(note !== undefined ? { note } : {}),
            ...(tags !== undefined ? { tags } : {}),
            ...(savedAtOverride !== undefined ? { saved_at: savedAtOverride } : {}),
            ...(shortlistPosOverride !== undefined
              ? { shortlist_position: shortlistPosOverride }
              : {}),
            ...(ownedOverride !== undefined ? { owned: ownedOverride } : {}),
            ...(formatOverride !== undefined
              ? { book_format: formatOverride }
              : {}),
            ...(narratorOverride !== undefined
              ? { narrator: narratorOverride }
              : {}),
            ...(translatorOverride !== undefined
              ? { translator: translatorOverride }
              : {}),
            ...(originalLanguageOverride !== undefined
              ? { original_language: originalLanguageOverride }
              : {}),
            ...(countryOverride !== undefined
              ? { country: countryOverride }
              : {}),
            ...(audioMinutesOverride !== undefined
              ? { audio_minutes: audioMinutesOverride }
              : {}),
            ...(recommendedByOverride !== undefined
              ? { recommended_by: recommendedByOverride }
              : {}),
            ...(shelfAcquisitionOverride !== undefined
              ? shelfAcquisitionOverride
              : {}),
            ...(moodsOverride !== undefined ? { moods: moodsOverride } : {}),
            ...(paceOverride !== undefined ? { pace: paceOverride } : {}),
            ...(coverUrlOverride !== undefined
              ? { cover_url: coverUrlOverride }
              : {}),
            ...(dnfOverride !== undefined
              ? {
                  dnf_reason: dnfOverride.dnf_reason,
                  affects_taste: dnfOverride.affects_taste,
                  ...(dnfOverride.dnf_stopped_at !== undefined
                    ? { dnf_stopped_at: dnfOverride.dnf_stopped_at }
                    : {}),
                  ...(dnfOverride.defer_until !== undefined
                    ? { defer_until: dnfOverride.defer_until }
                    : {}),
                  ...(dnfOverride.defer_reason !== undefined
                    ? { defer_reason: dnfOverride.defer_reason }
                    : {}),
                  ...(dnfOverride.defer_return_status !== undefined
                    ? { defer_return_status: dnfOverride.defer_return_status }
                    : {}),
                }
              : {}),
            ...(loanOverride !== undefined ? { active_loan: loanOverride } : {}),
            ...(awardOverride !== undefined ? { awards: awardOverride } : {}),
            ...(copyOverride !== undefined
              ? { copies: copyOverride, copy_count: copyOverride.length }
              : {}),
            ...(componentOverride !== undefined
              ? { components: componentOverride }
              : {}),
            ...(companionLinkOverride !== undefined
              ? { companion_links: companionLinkOverride }
              : {}),
            ...(contentWarningsOverride !== undefined
              ? { content_warnings: contentWarningsOverride }
              : {}),
          };
    return normalizeBookProvenance(patched);
  }
  function withSliceStatusOverride(
    book: PageBook,
    sliceKind: "unfiltered" | "filtered" | "digest",
    filterKey = "",
    fromFallback = false,
  ): PageBook {
    const status = bookStatusOverrides[book.id];
    const note = bookNoteOverrides[book.id];
    const tags = bookTagsOverrides[book.id];
    const savedAtOverride = bookSavedAtOverrides[book.id];
    const shortlistPosOverride = bookShortlistPositionOverrides[book.id];
    const ownedOverride = bookOwnedOverrides[book.id];
    const formatOverride =
      book.id in bookFormatOverrides ? bookFormatOverrides[book.id] : undefined;
    const narratorOverride =
      book.id in bookNarratorOverrides
        ? bookNarratorOverrides[book.id]
        : undefined;
    const sliceTranslatorOverride =
      book.id in bookTranslatorOverrides
        ? bookTranslatorOverrides[book.id]
        : undefined;
    const sliceOriginalLanguageOverride =
      book.id in bookOriginalLanguageOverrides
        ? bookOriginalLanguageOverrides[book.id]
        : undefined;
    const sliceCountryOverride =
      book.id in bookCountryOverrides
        ? bookCountryOverrides[book.id]
        : undefined;
    const audioMinutesOverride =
      book.id in bookAudioMinutesOverrides
        ? bookAudioMinutesOverrides[book.id]
        : undefined;
    const recommendedByOverride =
      book.id in bookRecommendedByOverrides
        ? bookRecommendedByOverrides[book.id]
        : undefined;
    const shelfAcquisitionOverride =
      book.id in bookShelfAcquisitionOverrides
        ? bookShelfAcquisitionOverrides[book.id]
        : undefined;
    const moodsOverride =
      book.id in bookMoodsOverrides ? bookMoodsOverrides[book.id] : undefined;
    const paceOverride =
      book.id in bookPaceOverrides ? bookPaceOverrides[book.id] : undefined;
    const dnfOverride =
      book.id in bookDnfOverrides ? bookDnfOverrides[book.id] : undefined;
    const loanOverride =
      book.id in bookLoanOverrides ? bookLoanOverrides[book.id] : undefined;
    const awardOverride =
      book.id in bookAwardOverrides ? bookAwardOverrides[book.id] : undefined;
    const copyOverride =
      book.id in bookCopyOverrides ? bookCopyOverrides[book.id] : undefined;
    const componentOverride =
      book.id in bookComponentOverrides
        ? bookComponentOverrides[book.id]
        : undefined;
    const companionLinkOverride =
      book.id in bookCompanionLinkOverrides
        ? bookCompanionLinkOverrides[book.id]
        : undefined;
    const contentWarningsOverride =
      book.id in bookContentWarningsOverrides
        ? bookContentWarningsOverrides[book.id]
        : undefined;
    const coverUrlOverride =
      book.id in bookCoverUrlOverrides
        ? bookCoverUrlOverrides[book.id]
        : undefined;
    const nextBook =
      status === undefined &&
      note === undefined &&
      tags === undefined &&
      savedAtOverride === undefined &&
      shortlistPosOverride === undefined &&
      ownedOverride === undefined &&
      formatOverride === undefined &&
      narratorOverride === undefined &&
      sliceTranslatorOverride === undefined &&
      sliceOriginalLanguageOverride === undefined &&
      sliceCountryOverride === undefined &&
      audioMinutesOverride === undefined &&
      recommendedByOverride === undefined &&
      shelfAcquisitionOverride === undefined &&
      moodsOverride === undefined &&
      paceOverride === undefined &&
      dnfOverride === undefined &&
      loanOverride === undefined &&
      awardOverride === undefined &&
      copyOverride === undefined &&
      componentOverride === undefined &&
      companionLinkOverride === undefined &&
      contentWarningsOverride === undefined &&
      coverUrlOverride === undefined
        ? book
        : {
            ...book,
            ...(status !== undefined ? { status } : {}),
            ...(note !== undefined ? { note } : {}),
            ...(tags !== undefined ? { tags } : {}),
            ...(savedAtOverride !== undefined ? { saved_at: savedAtOverride } : {}),
            ...(shortlistPosOverride !== undefined
              ? { shortlist_position: shortlistPosOverride }
              : {}),
            ...(ownedOverride !== undefined ? { owned: ownedOverride } : {}),
            ...(formatOverride !== undefined
              ? { book_format: formatOverride }
              : {}),
            ...(narratorOverride !== undefined
              ? { narrator: narratorOverride }
              : {}),
            ...(sliceTranslatorOverride !== undefined
              ? { translator: sliceTranslatorOverride }
              : {}),
            ...(sliceOriginalLanguageOverride !== undefined
              ? { original_language: sliceOriginalLanguageOverride }
              : {}),
            ...(sliceCountryOverride !== undefined
              ? { country: sliceCountryOverride }
              : {}),
            ...(audioMinutesOverride !== undefined
              ? { audio_minutes: audioMinutesOverride }
              : {}),
            ...(recommendedByOverride !== undefined
              ? { recommended_by: recommendedByOverride }
              : {}),
            ...(shelfAcquisitionOverride !== undefined
              ? shelfAcquisitionOverride
              : {}),
            ...(moodsOverride !== undefined ? { moods: moodsOverride } : {}),
            ...(paceOverride !== undefined ? { pace: paceOverride } : {}),
            ...(coverUrlOverride !== undefined
              ? { cover_url: coverUrlOverride }
              : {}),
            ...(dnfOverride !== undefined
              ? {
                  dnf_reason: dnfOverride.dnf_reason,
                  affects_taste: dnfOverride.affects_taste,
                  ...(dnfOverride.dnf_stopped_at !== undefined
                    ? { dnf_stopped_at: dnfOverride.dnf_stopped_at }
                    : {}),
                  ...(dnfOverride.defer_until !== undefined
                    ? { defer_until: dnfOverride.defer_until }
                    : {}),
                  ...(dnfOverride.defer_reason !== undefined
                    ? { defer_reason: dnfOverride.defer_reason }
                    : {}),
                  ...(dnfOverride.defer_return_status !== undefined
                    ? { defer_return_status: dnfOverride.defer_return_status }
                    : {}),
                }
              : {}),
            ...(loanOverride !== undefined ? { active_loan: loanOverride } : {}),
            ...(awardOverride !== undefined ? { awards: awardOverride } : {}),
            ...(copyOverride !== undefined
              ? { copies: copyOverride, copy_count: copyOverride.length }
              : {}),
            ...(componentOverride !== undefined
              ? { components: componentOverride }
              : {}),
            ...(companionLinkOverride !== undefined
              ? { companion_links: companionLinkOverride }
              : {}),
            ...(contentWarningsOverride !== undefined
              ? { content_warnings: contentWarningsOverride }
              : {}),
          };
    if (nextBook.status !== "recommended") {
      return nextBook.recommendation_run_id
        ? { ...nextBook, recommendation_run_id: "" }
        : nextBook;
    }
    if (!fromFallback && book.status === "recommended" && book.recommendation_run_id) {
      return nextBook;
    }
    const sliceIds = undoBookSnapshots.get(book.id)?.sliceRunIds;
    if (!sliceIds) {
      return fromFallback && nextBook.recommendation_run_id
        ? { ...nextBook, recommendation_run_id: "" }
        : nextBook;
    }
    const restoredRunId =
      sliceKind === "unfiltered"
        ? (sliceIds.unfilteredRunId ?? "")
        : sliceKind === "filtered"
          ? sliceIds.filteredKey !== undefined && sliceIds.filteredKey === filterKey
            ? (sliceIds.filteredRunId ?? "")
            : ""
          : (sliceIds.digestRunId ?? "");
    return nextBook.recommendation_run_id === restoredRunId
      ? nextBook
      : { ...nextBook, recommendation_run_id: restoredRunId };
  }
  function clearBookNoteError(bookId: number) {
    if (!(bookId in bookNoteErrors)) return;
    const next = { ...bookNoteErrors };
    delete next[bookId];
    bookNoteErrors = next;
  }
  function clearBookContentWarningsError(bookId: number) {
    if (!Object.prototype.hasOwnProperty.call(bookContentWarningsErrors, bookId)) return;
    const next = { ...bookContentWarningsErrors };
    delete next[bookId];
    bookContentWarningsErrors = next;
  }
  function resetBookNoteState() {
    bookNoteEpoch += 1;
    detailsBookId = null;
    bookNoteOverrides = {};
    openBookNoteIds = new Set();
    bookNoteDrafts = {};
    bookNoteErrors = {};
    pendingBookNoteIds = new Set();
    bookContentWarningsOverrides = {};
    openBookContentWarningsIds = new Set();
    bookContentWarningsDrafts = {};
    bookContentWarningsErrors = {};
    pendingBookContentWarningsIds = new Set();
    bookTagsEpoch += 1;
    bookTagsOverrides = {};
    openBookTagsIds = new Set();
    bookTagInputs = {};
    bookTagErrors = {};
    pendingBookTagsIds = new Set();
    shortlistPositionEpoch += 1;
    bookShortlistPositionOverrides = {};
    shortlistPositionDrafts = {};
    shortlistPositionErrors = {};
    pendingShortlistPosition = false;
    bookMetadataEpoch += 1;
    bookOwnedOverrides = {};
    bookFormatOverrides = {};
    bookNarratorOverrides = {};
    bookTranslatorOverrides = {};
    bookOriginalLanguageOverrides = {};
    bookCountryOverrides = {};
    bookAudioMinutesOverrides = {};
    bookRecommendedByOverrides = {};
    bookShelfAcquisitionOverrides = {};
    bookMoodsOverrides = {};
    bookPaceOverrides = {};
    bookCoverUrlOverrides = {};
    openCoverPickerBookId = null;
    bookDnfOverrides = {};
    pendingClearDnfStoppedAtIds = new Set();
    openDnfSelectorBookId = null;
    dnfDraftReason = null;
    dnfDraftAffectsTaste = true;
    dnfDraftDeferUntil = "";
    dnfDraftStoppedAt = "";
    dnfRevisitLaterOnly = false;
    bookLoanOverrides = {};
    bookAwardOverrides = {};
    bookComponentOverrides = {};
    bookCompanionLinkOverrides = {};
    bookCopyOverrides = {};
    pendingBookMetadataIds = new Set();
    bookMetadataErrors = {};
    pendingBookLoanIds = new Set();
    bookLoanErrors = {};
    pendingBookAwardIds = new Set();
    bookAwardErrors = {};
    pendingBookComponentIds = new Set();
    bookComponentErrors = {};
    pendingBookCopyIds = new Set();
    bookCopyErrors = {};
    savedMissingMetadata = "";
    usedShortlistFilters = [];
  }
  function clearBookTagError(bookId: number) {
    if (!(bookId in bookTagErrors)) return;
    const next = { ...bookTagErrors };
    delete next[bookId];
    bookTagErrors = next;
  }
  async function openBookTagsEditor(book: PageBook) {
    const capturedEpoch = bookTagsEpoch;
    const capturedProfileId = data.user?.profile_id;
    const nextOpen = new Set(openBookTagsIds);
    nextOpen.add(book.id);
    openBookTagsIds = nextOpen;
    if (!Object.prototype.hasOwnProperty.call(bookTagInputs, book.id)) {
      bookTagInputs = { ...bookTagInputs, [book.id]: "" };
    }
    clearBookTagError(book.id);
    await tick();
    if (
      capturedEpoch !== bookTagsEpoch ||
      capturedProfileId !== data.user?.profile_id ||
      !openBookTagsIds.has(book.id)
    ) {
      return;
    }
    if (typeof document !== "undefined") {
      document.getElementById(`book-tag-input-${book.id}`)?.focus();
    }
  }
  function isFocusInsideBookTagsForm(bookId: number): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!(active instanceof Element)) return false;
    return Boolean(active.closest(`[data-book-tags-form="${bookId}"]`));
  }
  function isFocusOnBookTagRemoveButton(bookId: number, tag: string): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!(active instanceof Element)) return false;
    return active.getAttribute("data-remove-book-tag") === `${bookId}:${tag}`;
  }
  async function restoreBookTagsFocus(
    bookId: number,
    options: {
      preferredRemoveTag?: string | null;
      preferAddButton?: boolean;
      expectedEpoch?: number;
      expectedProfileId?: string | undefined;
    } = {},
  ) {
    if (typeof document === "undefined") return;
    const capturedEpoch = options.expectedEpoch ?? bookTagsEpoch;
    const capturedProfileId =
      "expectedProfileId" in options
        ? options.expectedProfileId
        : data.user?.profile_id;
    await tick();
    if (
      capturedEpoch !== bookTagsEpoch ||
      capturedProfileId !== data.user?.profile_id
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
      const expectedAttr = `${bookId}:${preferredRemoveTag}`;
      return (
        Array.from(
          document.querySelectorAll<HTMLElement>(
            `[data-book-tags-section="${bookId}"] button[data-remove-book-tag]`,
          ),
        ).find((el) => el.getAttribute("data-remove-book-tag") === expectedAttr) ??
        null
      );
    };
    const findAnyRemoveButton = () => {
      const buttons = Array.from(
        document.querySelectorAll<HTMLElement>(
          `[data-book-tags-section="${bookId}"] button[data-remove-book-tag]`,
        ),
      );
      if (buttons.length === 0) return null;
      return options.preferAddButton ? buttons[buttons.length - 1] : buttons;
    };
    const cardFocusableFallback = () => {
      const card = document.querySelector<HTMLElement>(
        `article[data-book-card="${bookId}"]`,
      );
      if (!card) return null;
      return Array.from(
        card.querySelectorAll<HTMLElement>(
          'a[href], area[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), iframe, object, embed, summary, [contenteditable="true"], [tabindex]:not([tabindex="-1"])',
        ),
      );
    };
    const targets: FocusTarget[] = options.preferAddButton
      ? [
          `[data-add-book-tag="${bookId}"]`,
          findAnyRemoveButton,
          cardFocusableFallback,
          "[data-view-heading]",
        ]
      : [
          findRemoveButtonByTag,
          findAnyRemoveButton,
          `[data-add-book-tag="${bookId}"]`,
          cardFocusableFallback,
          "[data-view-heading]",
        ];
    resolveFocusTarget(targets)?.focus({ preventScroll: true });
  }
  async function closeBookTagsEditor(
    bookId: number,
    options: {
      restoreFocus?: boolean;
      expectedEpoch?: number;
      expectedProfileId?: string | undefined;
    } = {},
  ) {
    const capturedEpoch = options.expectedEpoch ?? bookTagsEpoch;
    const capturedProfileId =
      "expectedProfileId" in options
        ? options.expectedProfileId
        : data.user?.profile_id;
    const shouldRestoreFocus =
      options.restoreFocus ?? isFocusInsideBookTagsForm(bookId);
    if (openBookTagsIds.has(bookId)) {
      const nextOpen = new Set(openBookTagsIds);
      nextOpen.delete(bookId);
      openBookTagsIds = nextOpen;
    }
    if (bookId in bookTagInputs) {
      const nextInputs = { ...bookTagInputs };
      delete nextInputs[bookId];
      bookTagInputs = nextInputs;
    }
    clearBookTagError(bookId);
    if (!shouldRestoreFocus) return;
    await restoreBookTagsFocus(bookId, {
      preferAddButton: true,
      expectedEpoch: capturedEpoch,
      expectedProfileId: capturedProfileId,
    });
  }
  async function persistBookTags(
    book: PageBook,
    nextTags: string[],
    options: {
      successMessage: string;
      closeOnSuccess?: boolean;
      restoreFocus?: boolean;
      preferredRemoveTag?: string | null;
      fallbackRemoveTagOnError?: string | null;
    },
  ) {
    if (pendingBookTagsIds.has(book.id)) return;
    const capturedEpoch = bookTagsEpoch;
    const capturedProfileId = data.user?.profile_id;
    const shouldRestoreFocus =
      options.restoreFocus ?? isFocusInsideBookTagsForm(book.id);
    const isStale = () =>
      capturedEpoch !== bookTagsEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookTagsIds);
    nextPending.add(book.id);
    pendingBookTagsIds = nextPending;
    clearBookTagError(book.id);
    let postFocusAction: "close-editor" | "remove-tag" | "error-input" | "error-remove" | null =
      null;
    try {
      const response = await fetch(`/api/recommendations/${book.id}/tags`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ tags: nextTags }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        tags?: string[];
        message?: string;
        detail?: string;
      };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Personal tags could not be saved."),
        );
      }
      const persisted = Array.isArray(payload.tags)
        ? normalizePersonalTags(payload.tags)
        : nextTags;
      bookTagsOverrides = { ...bookTagsOverrides, [book.id]: persisted };
      announceActionSuccess(options.successMessage);
      if (options.closeOnSuccess) {
        if (openBookTagsIds.has(book.id)) {
          const nextOpen = new Set(openBookTagsIds);
          nextOpen.delete(book.id);
          openBookTagsIds = nextOpen;
        }
        if (book.id in bookTagInputs) {
          const nextInputs = { ...bookTagInputs };
          delete nextInputs[book.id];
          bookTagInputs = nextInputs;
        }
        clearBookTagError(book.id);
        if (shouldRestoreFocus) {
          postFocusAction = "close-editor";
        }
      } else {
        if (book.id in bookTagInputs) {
          bookTagInputs = { ...bookTagInputs, [book.id]: "" };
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
      bookTagErrors = { ...bookTagErrors, [book.id]: errorMessage };
      announceActionError(errorMessage);
      if (shouldRestoreFocus) {
        postFocusAction = openBookTagsIds.has(book.id)
          ? "error-input"
          : "error-remove";
      }
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookTagsIds);
        remaining.delete(book.id);
        pendingBookTagsIds = remaining;
      }
    }
    if (isStale() || !postFocusAction || typeof document === "undefined") return;
    if (postFocusAction === "close-editor") {
      await restoreBookTagsFocus(book.id, {
        preferAddButton: true,
        expectedEpoch: capturedEpoch,
        expectedProfileId: capturedProfileId,
      });
    } else if (postFocusAction === "remove-tag") {
      await restoreBookTagsFocus(book.id, {
        preferredRemoveTag: options.preferredRemoveTag ?? null,
        expectedEpoch: capturedEpoch,
        expectedProfileId: capturedProfileId,
      });
    } else if (postFocusAction === "error-input") {
      await tick();
      if (isStale()) return;
      if (
        isFocusInsideBookTagsForm(book.id) ||
        isDocumentFocusLost(document, document.activeElement)
      ) {
        document.getElementById(`book-tag-input-${book.id}`)?.focus();
      }
    } else if (postFocusAction === "error-remove") {
      await restoreBookTagsFocus(book.id, {
        preferredRemoveTag: options.fallbackRemoveTagOnError ?? null,
        expectedEpoch: capturedEpoch,
        expectedProfileId: capturedProfileId,
      });
    }
  }
  async function submitBookTagAdd(book: PageBook) {
    const capturedEpoch = bookTagsEpoch;
    const capturedProfileId = data.user?.profile_id;
    const shouldRestoreFocus = isFocusInsideBookTagsForm(book.id);
    const raw = bookTagInputs[book.id] ?? "";
    const result = addPersonalTag(book.tags ?? [], raw);
    if (!result.ok) {
      bookTagErrors = { ...bookTagErrors, [book.id]: result.message };
      announceActionError(result.message);
      if (shouldRestoreFocus && typeof document !== "undefined") {
        await tick();
        if (
          capturedEpoch !== bookTagsEpoch ||
          capturedProfileId !== data.user?.profile_id
        ) {
          return;
        }
        document.getElementById(`book-tag-input-${book.id}`)?.focus();
      }
      return;
    }
    await persistBookTags(book, result.tags, {
      successMessage: `Added tag "${result.added}" to ${book.title}.`,
      closeOnSuccess: true,
      restoreFocus: shouldRestoreFocus,
    });
  }
  async function handleRemoveBookTag(book: PageBook, tagToRemove: string) {
    const currentTags = book.tags ?? [];
    const removedIndex = currentTags.findIndex(
      (tag) => tag.toLowerCase() === tagToRemove.toLowerCase(),
    );
    const nextTags = removePersonalTag(currentTags, tagToRemove);
    const preferredNextTag =
      removedIndex >= 0
        ? (nextTags[removedIndex] ?? nextTags[removedIndex - 1] ?? null)
        : (nextTags[0] ?? null);
    const shouldRestoreFocus = isFocusOnBookTagRemoveButton(book.id, tagToRemove);
    await persistBookTags(book, nextTags, {
      successMessage: `Removed tag "${tagToRemove}" from ${book.title}.`,
      closeOnSuccess: false,
      restoreFocus: shouldRestoreFocus,
      preferredRemoveTag: preferredNextTag,
      fallbackRemoveTagOnError: tagToRemove,
    });
  }
  function isFocusInsideBookNoteForm(bookId: number): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!(active instanceof Element)) return false;
    return Boolean(active.closest(`[data-book-note-form="${bookId}"]`));
  }
  async function openBookNoteEditor(book: PageBook) {
    const capturedEpoch = bookNoteEpoch;
    const capturedProfileId = data.user?.profile_id;
    const nextOpen = new Set(openBookNoteIds);
    nextOpen.add(book.id);
    openBookNoteIds = nextOpen;
    if (!Object.prototype.hasOwnProperty.call(bookNoteDrafts, book.id)) {
      bookNoteDrafts = { ...bookNoteDrafts, [book.id]: book.note ?? "" };
    }
    clearBookNoteError(book.id);
    await tick();
    if (
      capturedEpoch !== bookNoteEpoch ||
      capturedProfileId !== data.user?.profile_id ||
      !openBookNoteIds.has(book.id)
    ) {
      return;
    }
    if (typeof document !== "undefined") {
      document.getElementById(`book-note-${book.id}`)?.focus();
    }
  }
  async function closeBookNoteEditor(
    bookId: number,
    options: {
      restoreFocus?: boolean;
      expectedEpoch?: number;
      expectedProfileId?: string | undefined;
    } = {},
  ) {
    const capturedEpoch = options.expectedEpoch ?? bookNoteEpoch;
    const capturedProfileId =
      "expectedProfileId" in options
        ? options.expectedProfileId
        : data.user?.profile_id;
    const shouldRestoreFocus =
      options.restoreFocus ?? isFocusInsideBookNoteForm(bookId);
    if (openBookNoteIds.has(bookId)) {
      const nextOpen = new Set(openBookNoteIds);
      nextOpen.delete(bookId);
      openBookNoteIds = nextOpen;
    }
    if (bookId in bookNoteDrafts) {
      const nextDrafts = { ...bookNoteDrafts };
      delete nextDrafts[bookId];
      bookNoteDrafts = nextDrafts;
    }
    clearBookNoteError(bookId);
    if (!shouldRestoreFocus || typeof document === "undefined") return;
    await tick();
    if (
      capturedEpoch !== bookNoteEpoch ||
      capturedProfileId !== data.user?.profile_id
    ) {
      return;
    }
    if (
      document.activeElement &&
      !isDocumentFocusLost(document, document.activeElement)
    ) {
      return;
    }
    resolveFocusTarget([
      `[data-edit-book-note="${bookId}"]`,
      `[data-add-book-note="${bookId}"]`,
      () => {
        const card = document.querySelector<HTMLElement>(
          `article[data-book-card="${bookId}"]`,
        );
        if (!card) return null;
        return Array.from(
          card.querySelectorAll<HTMLElement>(
            'a[href], area[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), iframe, object, embed, summary, [contenteditable="true"], [tabindex]:not([tabindex="-1"])',
          ),
        );
      },
      "[data-view-heading]",
    ])?.focus({ preventScroll: true });
  }
  async function saveBookNote(book: PageBook, explicitNote?: string) {
    if (pendingBookNoteIds.has(book.id)) return;
    const capturedEpoch = bookNoteEpoch;
    const capturedProfileId = data.user?.profile_id;
    const shouldRestoreFocus = isFocusInsideBookNoteForm(book.id);
    const isStale = () =>
      capturedEpoch !== bookNoteEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const savedNote = book.note ?? "";
    const hasDraft = Object.prototype.hasOwnProperty.call(bookNoteDrafts, book.id);
    const rawValue =
      explicitNote !== undefined
        ? explicitNote
        : hasDraft
          ? bookNoteDrafts[book.id]
          : savedNote;
    const normalized = normalizeCandidateNote(rawValue);
    if (normalized.length > MAX_CANDIDATE_NOTE_LENGTH) {
      bookNoteErrors = {
        ...bookNoteErrors,
        [book.id]: CANDIDATE_NOTE_LENGTH_VALIDATION_MESSAGE,
      };
      announceActionError(CANDIDATE_NOTE_LENGTH_VALIDATION_MESSAGE);
      await tick();
      if (isStale()) return;
      if (typeof document !== "undefined") {
        document.getElementById(`book-note-${book.id}`)?.focus();
      }
      return;
    }
    if (explicitNote !== undefined && normalized === "" && savedNote === "") {
      await closeBookNoteEditor(book.id, {
        restoreFocus: shouldRestoreFocus,
        expectedEpoch: capturedEpoch,
        expectedProfileId: capturedProfileId,
      });
      return;
    }
    if (
      explicitNote === undefined &&
      normalized === savedNote &&
      !bookNoteErrors[book.id]
    ) {
      await closeBookNoteEditor(book.id, {
        restoreFocus: shouldRestoreFocus,
        expectedEpoch: capturedEpoch,
        expectedProfileId: capturedProfileId,
      });
      return;
    }
    const nextPending = new Set(pendingBookNoteIds);
    nextPending.add(book.id);
    pendingBookNoteIds = nextPending;
    clearBookNoteError(book.id);
    try {
      const response = await fetch(`/api/recommendations/${book.id}/note`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({ note: normalized }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        note?: string;
        message?: string;
        detail?: string;
      };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Personal note could not be saved."),
        );
      }
      const persisted =
        typeof payload.note === "string" ? payload.note : normalized;
      bookNoteOverrides = { ...bookNoteOverrides, [book.id]: persisted };
      announceActionSuccess(
        persisted
          ? `Saved personal note for ${book.title}.`
          : `Cleared personal note for ${book.title}.`,
      );
      await closeBookNoteEditor(book.id, {
        restoreFocus: shouldRestoreFocus,
        expectedEpoch: capturedEpoch,
        expectedProfileId: capturedProfileId,
      });
    } catch (error) {
      if (isStale()) return;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Personal note could not be saved.",
      );
      bookNoteErrors = {
        ...bookNoteErrors,
        [book.id]: errorMessage,
      };
      announceActionError(errorMessage);
      await tick();
      if (isStale()) return;
      if (
        shouldRestoreFocus &&
        typeof document !== "undefined" &&
        (isFocusInsideBookNoteForm(book.id) ||
          isDocumentFocusLost(document, document.activeElement))
      ) {
        document.getElementById(`book-note-${book.id}`)?.focus();
      }
    } finally {
      if (!isStale()) {
        const finished = new Set(pendingBookNoteIds);
        finished.delete(book.id);
        pendingBookNoteIds = finished;
      }
    }
  }
  async function openBookContentWarningsEditor(book: PageBook) {
    const nextOpen = new Set(openBookContentWarningsIds);
    nextOpen.add(book.id);
    openBookContentWarningsIds = nextOpen;
    bookContentWarningsDrafts = {
      ...bookContentWarningsDrafts,
      [book.id]: book.content_warnings ?? "",
    };
    clearBookContentWarningsError(book.id);
    await tick();
    if (typeof document !== "undefined") {
      document.getElementById(`book-content-warnings-${book.id}`)?.focus();
    }
  }
  function closeBookContentWarningsEditor(bookId: number) {
    if (openBookContentWarningsIds.has(bookId)) {
      const nextOpen = new Set(openBookContentWarningsIds);
      nextOpen.delete(bookId);
      openBookContentWarningsIds = nextOpen;
    }
    if (Object.prototype.hasOwnProperty.call(bookContentWarningsDrafts, bookId)) {
      const nextDrafts = { ...bookContentWarningsDrafts };
      delete nextDrafts[bookId];
      bookContentWarningsDrafts = nextDrafts;
    }
    clearBookContentWarningsError(bookId);
  }
  async function saveBookContentWarnings(book: PageBook, explicitValue?: string) {
    if (pendingBookContentWarningsIds.has(book.id)) return;
    const savedValue = normalizeContentWarningsNote(book.content_warnings);
    const rawValue =
      explicitValue !== undefined
        ? explicitValue
        : Object.prototype.hasOwnProperty.call(bookContentWarningsDrafts, book.id)
          ? bookContentWarningsDrafts[book.id]
          : (savedValue ?? "");
    const trimmed = rawValue.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (trimmed.length > MAX_CONTENT_WARNINGS_NOTE_LENGTH) {
      bookContentWarningsErrors = {
        ...bookContentWarningsErrors,
        [book.id]: CONTENT_WARNINGS_NOTE_LENGTH_VALIDATION_MESSAGE,
      };
      return;
    }
    const normalized = trimmed || null;
    if (normalized === savedValue) {
      closeBookContentWarningsEditor(book.id);
      return;
    }
    const capturedEpoch = bookNoteEpoch;
    const capturedProfileId = data.user?.profile_id ?? "";
    const isStale = () =>
      bookNoteEpoch !== capturedEpoch ||
      (data.user?.profile_id ?? "") !== capturedProfileId;
    const nextPending = new Set(pendingBookContentWarningsIds);
    nextPending.add(book.id);
    pendingBookContentWarningsIds = nextPending;
    clearBookContentWarningsError(book.id);
    try {
      const response = await fetch(
        `/api/recommendations/${book.id}/content-warnings`,
        {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify({ content_warnings: normalized }),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        content_warnings?: string | null;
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
        payload.content_warnings !== undefined
          ? payload.content_warnings
          : normalized,
      );
      const wasHidden = isBookHiddenByContentWarnings(book);
      const nextOverrides = {
        ...bookContentWarningsOverrides,
        [book.id]: persisted,
      };
      bookContentWarningsOverrides = nextOverrides;
      const isNowHidden = isBookHiddenByContentWarnings({
        ...book,
        content_warnings: persisted,
      });
      announceActionSuccess(
        persisted
          ? `Saved content warning note for ${book.title}.`
          : `Cleared content warning note for ${book.title}.`,
      );
      closeBookContentWarningsEditor(book.id);
      const reconciledContentWarnings = reconcileDiscoverContentWarnings({
        workspaceDiscoverBooks,
        additionalDiscoverBooks,
        filteredDiscoverBooks,
        ...(Array.isArray(workspaceDigestBooks) ? { workspaceDigestBooks } : {}),
        unfilteredDiscoverOffset,
        filteredDiscoverOffset,
        filteredDiscoverLoadedKey,
        contentWarningTerms,
        contentWarningMode,
        bookContentWarningsOverrides: nextOverrides,
      });
      if (reconciledContentWarnings.didPrune) {
        workspaceDiscoverBooks =
          reconciledContentWarnings.workspaceDiscoverBooks;
        additionalDiscoverBooks =
          reconciledContentWarnings.additionalDiscoverBooks;
        filteredDiscoverBooks = reconciledContentWarnings.filteredDiscoverBooks;
        if (
          Array.isArray(workspaceDigestBooks) &&
          reconciledContentWarnings.workspaceDigestBooks
        ) {
          workspaceDigestBooks = reconciledContentWarnings.workspaceDigestBooks;
        }
        unfilteredDiscoverOffset =
          reconciledContentWarnings.unfilteredDiscoverOffset;
        filteredDiscoverOffset =
          reconciledContentWarnings.filteredDiscoverOffset;
        refillDrainedActiveSlice(lastCardActionFocusSnapshot);
      } else if (wasHidden && !isNowHidden) {
        filteredDiscoverLoadedKey = "";
        if (sliceHydrationErrors.discover) {
          sliceHydrationErrors = {
            ...sliceHydrationErrors,
            discover: "",
          };
        }
        if (hydratedSlices.discover) {
          hydratedSlices = { ...hydratedSlices, discover: false };
        }
      }
    } catch (error) {
      if (isStale()) return;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Content warning note could not be saved.",
      );
      bookContentWarningsErrors = {
        ...bookContentWarningsErrors,
        [book.id]: errorMessage,
      };
      announceActionError(errorMessage);
    } finally {
      if (!isStale()) {
        const finished = new Set(pendingBookContentWarningsIds);
        finished.delete(book.id);
        pendingBookContentWarningsIds = finished;
      }
    }
  }
  function sourceEnabled(source: { id: number; enabled: number }) {
    return sourceEnabledOverrides[source.id] ?? Boolean(source.enabled);
  }
  function isBookSourceEnabled(book: PageBook) {
    const defaultSourceId = workspaceProfile.default_source_id ?? null;
    if (
      book.source_id === null ||
      (defaultSourceId !== null && book.source_id === defaultSourceId)
    ) {
      return defaultSourceEnabledOverride ?? book.source_enabled !== false;
    }
    if (sourceEnabledOverrides[book.source_id] !== undefined) {
      return sourceEnabledOverrides[book.source_id];
    }
    const matchedSource = workspaceSources.find((source) => source.id === book.source_id);
    if (matchedSource) return sourceEnabled(matchedSource);
    return book.source_enabled !== false;
  }
  function isBookQualityAccepted(book: PageBook) {
    const qualityStatus = (book as { quality_status?: string | null }).quality_status;
    return qualityStatus === undefined || qualityStatus === "accepted";
  }
  function isBookSourceFilterEligible(book: PageBook) {
    return book.source_filter_eligible !== false;
  }
  function isBookRestorable(book: PageBook) {
    if (book.defer_return_status === "saved" || book.defer_return_status === "imported") {
      return true;
    }
    return (
      isBookSourceEnabled(book) &&
      isBookQualityAccepted(book) &&
      isBookSourceFilterEligible(book)
    );
  }
  function disabledRestoreMessage(book: PageBook) {
    if (!isBookSourceEnabled(book)) {
      return "Re-enable this book’s source in Sources to return it to Discover. You can still shortlist it—and remove it later—or mark it read.";
    }
    if (!isBookQualityAccepted(book)) {
      return "This book has not passed Discover catalog quality checks, so it stays off Discover. You can still shortlist it—and remove it later—or mark it read.";
    }
    return "Update this book’s source genre filters in Sources to return it to Discover. You can still shortlist it—and remove it later—or mark it read.";
  }
  const digestSettings = $derived(workspaceProfile.digest);
  const activeLocationUrl = $derived(page.shallow?.url ?? page.url);
  const hasDigestPeriodQuery = $derived(
    activeLocationUrl.searchParams.has("digest_period"),
  );
  const rawDigestPeriodQuery = $derived(
    activeLocationUrl.searchParams.get("digest_period")?.trim() ?? "",
  );
  const digestVisible = $derived(
    digestMode &&
      (!hasDigestPeriodQuery ||
        (Boolean(rawDigestPeriodQuery) && data.digestReview.requested)),
  );
  const digestPeriodRequested = $derived(
    digestVisible && hasDigestPeriodQuery && data.digestReview.requested,
  );
  const digestPreviewRequested = $derived(
    digestVisible &&
      !hasDigestPeriodQuery &&
      Boolean(data.digestPreview?.requested),
  );
  const digestRequested = $derived(
    digestPeriodRequested || digestPreviewRequested,
  );
  const allBooks = $derived.by(() => {
    const byId = new Map<number, PageBook>();
    const activeShortlistSliceBooks = workspaceShortlistBooks.filter(
      (item) => item.status === "saved" || item.status === "imported",
    );
    const orderedSlices = digestRequested
      ? [
          ...activeShortlistSliceBooks,
          ...(workspaceDigestBooks ?? []),
          ...workspaceDiscoverBooks,
          ...workspaceShortlistBooks,
          ...additionalDiscoverBooks,
          ...filteredDiscoverBooks,
          ...workspaceDecisions,
          ...additionalDecisionBooks,
          ...queriedDecisionBooks,
          ...detachedBooks.values(),
        ]
      : [
          ...activeShortlistSliceBooks,
          ...workspaceDiscoverBooks,
          ...workspaceShortlistBooks,
          ...additionalDiscoverBooks,
          ...filteredDiscoverBooks,
          ...(workspaceDigestBooks ?? []),
          ...workspaceDecisions,
          ...additionalDecisionBooks,
          ...queriedDecisionBooks,
          ...detachedBooks.values(),
        ];
    for (const raw of orderedSlices) {
      const book = withStatusOverride(raw);
      const existing = byId.get(book.id);
      if (!existing) {
        byId.set(book.id, book);
      } else if (
        existing.status === "recommended" &&
        (book.status === "saved" || book.status === "imported")
      ) {
        byId.set(book.id, book);
      } else if (
        digestRequested &&
        existing.status === "recommended" &&
        !existing.recommendation_run_id &&
        book.status === "recommended" &&
        book.recommendation_run_id
      ) {
        byId.set(book.id, {
          ...existing,
          recommendation_run_id: book.recommendation_run_id,
        });
      }
    }
    for (const [id, snap] of undoBookSnapshots) {
      if (!byId.has(id) && bookStatusOverrides[id] !== undefined) {
        byId.set(id, withStatusOverride(snap.book));
      }
    }
    return [...byId.values()];
  });
  function resolveUndoBook(id: number): PageBook | undefined {
    return allBooks.find((book) => book.id === id) ?? undoBookSnapshots.get(id)?.book;
  }
  function undoBannerBookTitle(banner: UndoBanner): string {
    if (banner.mutedAuthor) return banner.mutedAuthor.name;
    if (banner.mutedSeries) return banner.mutedSeries.name;
    if (banner.mutedGenre) return banner.mutedGenre.name;
    if (!banner.decisions.length) return "";
    const first = resolveUndoBook(banner.decisions[0].id);
    if (banner.decisions.length === 1) return first?.title?.trim() ?? "";
    const firstTitle = first?.title?.trim() ?? "";
    if (!firstTitle) return "";
    return `${firstTitle} + ${banner.decisions.length - 1} more`;
  }
  function collectActiveUndoBookIds(): Set<number> {
    const ids = new Set<number>();
    for (const banner of undoBanners) {
      for (const decision of banner.decisions) {
        ids.add(decision.id);
      }
    }
    return ids;
  }
  function pruneInactiveUndoBookSnapshots() {
    const activeIds = collectActiveUndoBookIds();
    if (activeIds.size === 0) {
      undoBookSnapshots.clear();
      return;
    }
    for (const id of [...undoBookSnapshots.keys()]) {
      if (!activeIds.has(id)) {
        undoBookSnapshots.delete(id);
      }
    }
  }
  const mutedAuthorKeys = $derived(
    buildMutedAuthorKeySet(workspaceProfile.muted_authors),
  );
  const followedAuthors = $derived(workspaceProfile.followed_authors ?? []);
  const followedAuthorKeys = $derived(
    buildFollowedAuthorKeySet(followedAuthors),
  );
  const mutedSeriesMap = $derived(
    buildMutedSeriesMap(workspaceProfile.muted_series),
  );
  const mutedGenreKeys = $derived(
    buildMutedGenreKeySet(workspaceProfile.muted_genres),
  );
  const contentWarningTerms = $derived(
    workspaceProfile.content_warning_terms ?? [],
  );
  const snoozeMonths = $derived(normalizeSnoozeMonths(workspaceProfile.snooze_months));
  const contentWarningMode = $derived<ContentWarningMode>(
    normalizeContentWarningMode(workspaceProfile.content_warning_mode),
  );
  function getBookMatchedContentWarnings(book: PageBook): string[] {
    const effectiveBook = Object.prototype.hasOwnProperty.call(
      bookContentWarningsOverrides,
      book.id,
    )
      ? { ...book, content_warnings: bookContentWarningsOverrides[book.id] }
      : book;
    if (Array.isArray(workspaceProfile.content_warning_terms)) {
      return matchedContentWarnings(effectiveBook, contentWarningTerms);
    }
    return book.matched_content_warnings ?? [];
  }
  function isBookHiddenByContentWarnings(book: PageBook): boolean {
    if (contentWarningMode !== "hide" || contentWarningTerms.length === 0) {
      return false;
    }
    return getBookMatchedContentWarnings(book).length > 0;
  }
  const activeDigestReviewBooks = $derived.by(() => {
    if (Array.isArray(workspaceDigestBooks)) {
      return overlayDigestRunIds(workspaceDigestBooks, [
        ...workspaceDiscoverBooks,
        ...additionalDiscoverBooks,
      ])
        .map((book) => withSliceStatusOverride(book, "digest"))
        .filter(
          (book) =>
            book.status === "recommended" &&
            !isAuthorMuted(book.author, mutedAuthorKeys) &&
            !isBookSeriesMuted(book, mutedSeriesMap) &&
            !isBookGenreMuted(book, mutedGenreKeys) &&
            !isBookHiddenByContentWarnings(book),
        );
    }
    const fallbackIds = data.digestReview.requested
      ? data.digestReview.ids
      : (data.digestPreview?.ids ?? []);
    return allBooks.filter(
      (book) =>
        book.status === "recommended" &&
        fallbackIds.includes(book.id) &&
        !isAuthorMuted(book.author, mutedAuthorKeys) &&
        !isBookSeriesMuted(book, mutedSeriesMap) &&
        !isBookGenreMuted(book, mutedGenreKeys) &&
        !isBookHiddenByContentWarnings(book),
    );
  });
  const unfilteredDiscoverBooks = $derived.by(() => {
    const seen = new Set<number>();
    const items: PageBook[] = [];
    for (const raw of [...workspaceDiscoverBooks, ...additionalDiscoverBooks]) {
      if (seen.has(raw.id)) continue;
      seen.add(raw.id);
      const book = withSliceStatusOverride(raw, "unfiltered");
      if (
        book.status === "recommended" &&
        !isAuthorMuted(book.author, mutedAuthorKeys) &&
        !isBookSeriesMuted(book, mutedSeriesMap) &&
        !isBookGenreMuted(book, mutedGenreKeys) &&
        !isBookHiddenByContentWarnings(book)
      ) {
        items.push(book);
      }
    }
    const optimisticRestored = allBooks
      .filter(
        (book) =>
          !seen.has(book.id) &&
          bookStatusOverrides[book.id] === "recommended" &&
          book.status === "recommended" &&
          !isAuthorMuted(book.author, mutedAuthorKeys) &&
          !isBookSeriesMuted(book, mutedSeriesMap) &&
          !isBookGenreMuted(book, mutedGenreKeys) &&
          !isBookHiddenByContentWarnings(book),
      )
      .sort(
        (left, right) =>
          (undoBookSnapshots.get(left.id)?.discoverViewIndex ?? Number.MAX_SAFE_INTEGER) -
          (undoBookSnapshots.get(right.id)?.discoverViewIndex ?? Number.MAX_SAFE_INTEGER),
      );
    for (const rawRestored of optimisticRestored) {
      const book = withSliceStatusOverride(rawRestored, "unfiltered", "", true);
      const targetIndex = undoBookSnapshots.get(book.id)?.discoverViewIndex;
      if (targetIndex !== undefined && targetIndex >= 0 && targetIndex <= items.length) {
        items.splice(targetIndex, 0, book);
      } else {
        const scoreIdx = items.findIndex((item) => item.score < book.score);
        if (scoreIdx >= 0) items.splice(scoreIdx, 0, book);
        else items.push(book);
      }
    }
    return items;
  });
  const discoverSources = $derived.by(() => {
    const items: Array<{ id: number; label: string }> = [];
    const seen = new Set<number>();
    for (const source of workspaceSources) {
      if (!sourceEnabled(source) || seen.has(source.id)) continue;
      seen.add(source.id);
      items.push({ id: source.id, label: source.label });
    }
    const defaultId = workspaceProfile.default_source_id ?? null;
    if (
      defaultSourceEnabled &&
      typeof defaultId === "number" &&
      Number.isSafeInteger(defaultId) &&
      defaultId > 0 &&
      !seen.has(defaultId)
    ) {
      seen.add(defaultId);
      items.push({ id: defaultId, label: "Bookward demo books" });
    }
    return items.sort((left, right) => left.label.localeCompare(right.label));
  });
  const activeDiscoverSource = $derived(
    discoverSourceId !== null
      ? (discoverSources.find((source) => source.id === discoverSourceId) ?? null)
      : null,
  );
  const effectiveDiscoverSourceId = $derived(activeDiscoverSource?.id ?? null);
  const activeSimilarSeeds = $derived(
    resolveNormalizedSimilarSeeds({
      similarToRead,
      similarToCandidate,
      similarToList,
      similarToReads,
      similarToCandidates,
      notSimilarToReads,
      notSimilarToCandidates,
    }),
  );
  const activeDiscoverSimilarKey = $derived(
    formatSimilarSeedsKey(activeSimilarSeeds),
  );
  const hasActiveDiscoverSimilar = $derived(
    !digestVisible && activeDiscoverSimilarKey !== "",
  );
  const hasActiveBookSimilar = $derived(
    !digestVisible &&
      activeSimilarSeeds.similarToList === null &&
      (activeSimilarSeeds.similarToReads.length > 0 ||
        activeSimilarSeeds.similarToCandidates.length > 0),
  );
  function resolveSimilarSeedLabel(
    entityType: SimilarBookEntityType,
    entityId: number,
  ): { title: string; author: string } {
    const key = `${entityType}:${entityId}`;
    const anchorSeeds = [
      ...(discoverSimilarAnchor?.positive_anchors ?? []),
      ...(discoverSimilarAnchor?.negative_anchors ?? []),
    ];
    const fromAnchorList = anchorSeeds.find(
      (seed) => seed.entity_type === entityType && seed.entity_id === entityId,
    );
    if (fromAnchorList?.title?.trim()) {
      return {
        title: fromAnchorList.title.trim(),
        author: fromAnchorList.author?.trim() ?? "",
      };
    }
    if (
      discoverSimilarAnchor &&
      discoverSimilarAnchor.entity_type === entityType &&
      discoverSimilarAnchor.entity_id === entityId &&
      discoverSimilarAnchor.title?.trim()
    ) {
      return {
        title: discoverSimilarAnchor.title.trim(),
        author: discoverSimilarAnchor.author?.trim() ?? "",
      };
    }
    const cached = similarSeedLabels.get(key);
    if (cached?.title) {
      return cached;
    }
    if (entityType === "read") {
      const historyMatch = workspaceHistory.find((item) => item.id === entityId);
      if (historyMatch?.title?.trim()) {
        return {
          title: historyMatch.title.trim(),
          author: historyMatch.author?.trim() ?? "",
        };
      }
    } else {
      const localBooks = [
        ...workspaceDiscoverBooks,
        ...filteredDiscoverBooks,
        ...shortlistBooks,
        ...decisionBooks,
      ];
      const bookMatch = localBooks.find((item) => item.id === entityId);
      if (bookMatch?.title?.trim()) {
        return {
          title: bookMatch.title.trim(),
          author: bookMatch.author?.trim() ?? "",
        };
      }
    }
    return {
      title: entityType === "read" ? `Book #${entityId}` : `Catalog book #${entityId}`,
      author: "",
    };
  }
  const activePositiveSimilarSeeds = $derived([
    ...activeSimilarSeeds.similarToReads.map((entityId) => ({
      entityType: "read" as const,
      entityId,
      ...resolveSimilarSeedLabel("read", entityId),
    })),
    ...activeSimilarSeeds.similarToCandidates.map((entityId) => ({
      entityType: "candidate" as const,
      entityId,
      ...resolveSimilarSeedLabel("candidate", entityId),
    })),
  ]);
  const activeNegativeSimilarSeeds = $derived([
    ...activeSimilarSeeds.notSimilarToReads.map((entityId) => ({
      entityType: "read" as const,
      entityId,
      ...resolveSimilarSeedLabel("read", entityId),
    })),
    ...activeSimilarSeeds.notSimilarToCandidates.map((entityId) => ({
      entityType: "candidate" as const,
      entityId,
      ...resolveSimilarSeedLabel("candidate", entityId),
    })),
  ]);
  const canAddPositiveSimilarSeed = $derived(
    activePositiveSimilarSeeds.length < MAX_POSITIVE_SIMILAR_SEEDS,
  );
  const canAddNegativeSimilarSeed = $derived(
    activePositiveSimilarSeeds.length > 0 &&
      activeNegativeSimilarSeeds.length < MAX_NEGATIVE_SIMILAR_SEEDS,
  );
  function isSeedInActiveSimilar(
    entityType: SimilarBookEntityType,
    entityId: number,
  ): "positive" | "negative" | null {
    if (
      entityType === "read"
        ? activeSimilarSeeds.similarToReads.includes(entityId)
        : activeSimilarSeeds.similarToCandidates.includes(entityId)
    ) {
      return "positive";
    }
    if (
      entityType === "read"
        ? activeSimilarSeeds.notSimilarToReads.includes(entityId)
        : activeSimilarSeeds.notSimilarToCandidates.includes(entityId)
    ) {
      return "negative";
    }
    return null;
  }
  const similarAddSuggestions = $derived.by(() => {
    const query = similarAddQuery.trim().toLowerCase();
    const seen = new Set<string>();
    const results: Array<{
      entityType: SimilarBookEntityType;
      entityId: number;
      title: string;
      author: string;
      sourceLabel: string;
    }> = [];
    const pushItem = (
      entityType: SimilarBookEntityType,
      entityId: number,
      title: string,
      author: string,
      sourceLabel: string,
    ) => {
      if (!title.trim()) return;
      if (isSeedInActiveSimilar(entityType, entityId) !== null) return;
      const key = `${entityType}:${entityId}`;
      if (seen.has(key)) return;
      if (
        query &&
        !title.toLowerCase().includes(query) &&
        !author.toLowerCase().includes(query)
      ) {
        return;
      }
      seen.add(key);
      results.push({
        entityType,
        entityId,
        title: title.trim(),
        author: author.trim(),
        sourceLabel,
      });
    };
    for (const remote of similarAddRemoteResults) {
      pushItem(
        remote.entityType,
        remote.entityId,
        remote.title,
        remote.author,
        "Catalog",
      );
    }
    // Discover does not load reading history, so the picker fetches its own.
    for (const item of [...similarAddHistory, ...workspaceHistory]) {
      pushItem("read", item.id, item.title, item.author ?? "", "Read");
    }
    for (const book of [
      ...shortlistBooks,
      ...workspaceDiscoverBooks,
      ...filteredDiscoverBooks,
    ]) {
      pushItem(
        "candidate",
        book.id,
        book.title,
        book.author ?? "",
        book.status === "saved" ? "Shortlist" : "Catalog",
      );
    }
    return results.slice(0, 8);
  });
  const discoverExcludeKey = $derived(
    buildDiscoverExcludeKey(discoverExcludedGenres),
  );
  const discoverPublicationYearRange = $derived(
    resolvePublicationYearRange(
      discoverPublishedAfterInput,
      discoverPublishedBeforeInput,
    ),
  );
  const discoverPublishedAfter = $derived(
    discoverPublicationYearRange.publishedAfter,
  );
  const discoverPublishedBefore = $derived(
    discoverPublicationYearRange.publishedBefore,
  );
  const discoverYearKey = $derived(
    `${discoverPublishedAfter ?? ""}:${discoverPublishedBefore ?? ""}`,
  );
  const savedPublicationYearRange = $derived(
    resolvePublicationYearRange(
      savedPublishedAfterInput,
      savedPublishedBeforeInput,
    ),
  );
  const savedPublishedAfter = $derived(savedPublicationYearRange.publishedAfter);
  const savedPublishedBefore = $derived(savedPublicationYearRange.publishedBefore);
  const hasActiveDiscoverFilter = $derived(
    !digestVisible &&
      Boolean(
        discoverSearch.trim() ||
          discoverGenres.length > 0 ||
          discoverLength !== "" ||
          discoverExcludedGenres.length > 0 ||
          discoverSeriesMode !== "all" ||
          discoverAuthorFamiliarity !== "all" ||
          discoverReleaseStatus !== "all" ||
          discoverAward.trim() !== "" ||
          discoverHonorLevel !== "" ||
          discoverSort !== "score" ||
          effectiveDiscoverSourceId !== null ||
          activeDiscoverSimilarKey !== "" ||
          discoverPublishedAfter !== null ||
          discoverPublishedBefore !== null ||
          discoverTranslatedOnly ||
          discoverOriginalLanguage.trim() !== "" ||
          discoverCountry.trim() !== "" ||
          discoverCountryFamiliarity !== "all" ||
          discoverSettingPlace.trim() !== "" ||
          discoverSettingPeriod.trim() !== "" ||
          discoverMoods.length > 0 ||
          discoverPace !== "",
      ),
  );
  const activeDiscoverFilterKey = $derived(
    buildDiscoverFilterKey({
      search: discoverSearch,
      searchMode: discoverSearchMode,
      genres: discoverGenres,
      sourceId: effectiveDiscoverSourceId,
      similarKey: activeDiscoverSimilarKey,
      excludeGenres: discoverExcludedGenres,
      yearKey: discoverYearKey,
      lengthKey: discoverLength,
      seriesKey: discoverSeriesMode !== "all" ? discoverSeriesMode : "",
      authorFamiliarityKey:
        discoverAuthorFamiliarity !== "all" ? discoverAuthorFamiliarity : "",
      releaseStatusKey:
        discoverReleaseStatus !== "all" ? discoverReleaseStatus : "",
      awardKey: discoverAward,
      honorLevelKey: discoverHonorLevel,
      translatedOnly: discoverTranslatedOnly,
      originalLanguage: discoverOriginalLanguage,
      country: discoverCountry,
      countryFamiliarity:
        discoverCountryFamiliarity !== "all" ? discoverCountryFamiliarity : "",
      settingPlace: discoverSettingPlace,
      settingPeriod: discoverSettingPeriod,
      moods: discoverMoods,
      pace: discoverPace,
      moodStrictness: discoverEffectiveMoodStrictness,
      sortKey: discoverSort !== "score" ? discoverSort : "",
    }),
  );
  const discoverQueryPending = $derived(
    hasActiveDiscoverFilter &&
      (filteredDiscoverPending ||
        (discoverLoading && filteredDiscoverLoadedKey !== activeDiscoverFilterKey) ||
        (filteredDiscoverLoadedKey !== activeDiscoverFilterKey &&
          !discoverLoadError &&
          discoverRunRetryMode !== "initial" &&
          discoverRunRetryMode !== "refresh")),
  );
  const discoverBooks = $derived.by(() => {
    if (!hasActiveDiscoverFilter) return unfilteredDiscoverBooks;
    if (filteredDiscoverLoadedKey === activeDiscoverFilterKey) {
      const seen = new Set<number>();
      const items: PageBook[] = [];
      for (const raw of filteredDiscoverBooks) {
        seen.add(raw.id);
        const book = withSliceStatusOverride(
          raw,
          "filtered",
          activeDiscoverFilterKey,
        );
        if (
          book.status === "recommended" &&
          !isAuthorMuted(book.author, mutedAuthorKeys) &&
          !isBookSeriesMuted(book, mutedSeriesMap) &&
          !isBookGenreMuted(book, mutedGenreKeys) &&
          !isBookHiddenByContentWarnings(book)
        ) {
          items.push(book);
        }
      }
      const optimisticFilteredRestored = allBooks
        .filter(
          (book) =>
            !seen.has(book.id) &&
            bookStatusOverrides[book.id] === "recommended" &&
            book.status === "recommended" &&
            !isAuthorMuted(book.author, mutedAuthorKeys) &&
            !isBookSeriesMuted(book, mutedSeriesMap) &&
            !isBookGenreMuted(book, mutedGenreKeys) &&
            !isBookHiddenByContentWarnings(book) &&
            matchesBookFilter(
              book,
              discoverSearch,
              discoverGenres,
              effectiveDiscoverSourceId,
              discoverExcludedGenres,
              discoverPublishedAfter,
              discoverPublishedBefore,
              discoverLength,
              discoverSeriesMode,
              discoverAuthorFamiliarity,
              discoverReleaseStatus,
            ),
        )
        .sort((left, right) => {
          const leftSnap = undoBookSnapshots.get(left.id);
          const rightSnap = undoBookSnapshots.get(right.id);
          const leftIdx =
            leftSnap?.filteredDiscoverKey === activeDiscoverFilterKey &&
            leftSnap.filteredDiscoverIndex >= 0
              ? leftSnap.filteredDiscoverIndex
              : Number.MAX_SAFE_INTEGER;
          const rightIdx =
            rightSnap?.filteredDiscoverKey === activeDiscoverFilterKey &&
            rightSnap.filteredDiscoverIndex >= 0
              ? rightSnap.filteredDiscoverIndex
              : Number.MAX_SAFE_INTEGER;
          if (leftIdx !== rightIdx) return leftIdx - rightIdx;
          return right.score - left.score;
        });
      for (const rawRestored of optimisticFilteredRestored) {
        const book = withSliceStatusOverride(
          rawRestored,
          "filtered",
          activeDiscoverFilterKey,
          true,
        );
        const snap = undoBookSnapshots.get(book.id);
        const savedIdx =
          snap?.filteredDiscoverKey === activeDiscoverFilterKey
            ? snap.filteredDiscoverIndex
            : -1;
        if (savedIdx >= 0 && savedIdx <= items.length) {
          items.splice(savedIdx, 0, book);
        } else if (discoverSort === "release_asc") {
          const insertIdx = items.findIndex(
            (item) => compareBooksByReleaseAsc(book, item) < 0,
          );
          if (insertIdx >= 0) items.splice(insertIdx, 0, book);
          else items.push(book);
        } else {
          const scoreIdx = items.findIndex((item) => item.score < book.score);
          if (scoreIdx >= 0) items.splice(scoreIdx, 0, book);
          else items.push(book);
        }
      }
      return items;
    }
    const loadedKeyParts = filteredDiscoverLoadedKey.split("\u0000");
    const loadedSourcePart = loadedKeyParts[2] ?? "";
    const loadedSimilarPart = loadedKeyParts[3] ?? "";
    const activeSourcePart =
      effectiveDiscoverSourceId !== null ? String(effectiveDiscoverSourceId) : "";
    if (
      loadedSourcePart !== activeSourcePart ||
      loadedSimilarPart !== activeDiscoverSimilarKey
    ) {
      return [];
    }
    if (filteredDiscoverLoadedKey !== "" || filteredDiscoverCommitted) {
      return filteredDiscoverBooks
        .map(withStatusOverride)
        .filter(
          (book) =>
            book.status === "recommended" &&
            !isAuthorMuted(book.author, mutedAuthorKeys) &&
            !isBookSeriesMuted(book, mutedSeriesMap) &&
            !isBookGenreMuted(book, mutedGenreKeys) &&
            !isBookHiddenByContentWarnings(book) &&
            ((discoverExcludedGenres.length === 0 &&
              discoverPublishedAfter === null &&
              discoverPublishedBefore === null &&
              discoverLength === "" &&
              discoverSeriesMode === "all" &&
              discoverAuthorFamiliarity === "all" &&
              discoverReleaseStatus === "all") ||
              matchesBookFilter(
                book,
                discoverSearchMode === "semantic" ? "" : discoverSearch,
                discoverGenres,
                effectiveDiscoverSourceId,
                discoverExcludedGenres,
                discoverPublishedAfter,
                discoverPublishedBefore,
                discoverLength,
                discoverSeriesMode,
                discoverAuthorFamiliarity,
                discoverReleaseStatus,
              )),
        );
    }
    return discoverExcludedGenres.length === 0 &&
      discoverPublishedAfter === null &&
      discoverPublishedBefore === null &&
      discoverLength === "" &&
      discoverSeriesMode === "all" &&
      discoverAuthorFamiliarity === "all" &&
      discoverReleaseStatus === "all"
      ? unfilteredDiscoverBooks
      : unfilteredDiscoverBooks.filter((book) =>
          matchesBookFilter(
            book,
            discoverSearch,
            discoverGenres,
            effectiveDiscoverSourceId,
            discoverExcludedGenres,
            discoverPublishedAfter,
            discoverPublishedBefore,
            discoverLength,
            discoverSeriesMode,
            discoverAuthorFamiliarity,
            discoverReleaseStatus,
          ),
        );
  });
  const effectiveDiscoverHasMore = $derived(
    digestVisible
      ? false
      : hasActiveDiscoverFilter
        ? filteredDiscoverLoadedKey === activeDiscoverFilterKey && filteredDiscoverHasMore
        : unfilteredDiscoverHasMore,
  );
  const discoverViewBooks = $derived(
    digestVisible
      ? digestRequested
        ? activeDigestReviewBooks.filter((book) =>
            matchesBookFilter(book, discoverSearch, discoverGenres),
          )
        : discoverBooks
            .filter((book) => book.score >= digestSettings.minimum_score)
            .filter((book) =>
              matchesBookFilter(book, discoverSearch, discoverGenres),
            )
      : discoverBooks,
  );
  // Similar-book and mood search order by similarity, so the first card may not be the best match.
  const discoverRankedBySimilarity = $derived(
    hasActiveDiscoverSimilar ||
      (discoverSearchMode === "semantic" &&
        discoverSearch.trim() !== "" &&
        discoverSemanticSearch?.status !== "fallback"),
  );
  const discoverViewVisibleBooks = $derived(
    digestVisible
      ? discoverViewBooks
      : discoverViewBooks.slice(0, discoverVisibleCount),
  );
  const savedBooks = $derived(
    allBooks.filter(isOnActiveShortlist),
  );
  const shortlistTotalCount = $derived(
    computeShortlistTotalCount({
      hydratedSaved: hydratedSlices.saved,
      serverShortlistCount: workspaceShortlistCount,
      baselineShortlistIds,
      effectiveBooks: allBooks.filter((book) => !book.series_held),
    }),
  );
  const allShortlistCustomOrder = $derived(
    sortShortlistBooks(savedBooks, "custom"),
  );
  const globalShortlistPositionById = $derived(
    new Map(
      allShortlistCustomOrder.map((book, idx) => [book.id, idx + 1] as const),
    ),
  );
  const activeSavedSemanticKey = $derived.by(() => {
    const query = savedSearch.trim();
    if (savedSearchMode !== "semantic" || !query) return "";
    return buildDiscoverFilterKey({
      search: query,
      searchMode: "semantic",
      genres: savedGenres,
      excludeGenres: savedExcludedGenres,
      yearKey: `${savedPublishedAfter ?? ""}:${savedPublishedBefore ?? ""}`,
      lengthKey: savedLength,
      seriesKey: savedSeriesMode !== "all" ? savedSeriesMode : "",
      authorFamiliarityKey:
        savedAuthorFamiliarity !== "all" ? savedAuthorFamiliarity : "",
      releaseStatusKey:
        savedReleaseStatus !== "all" ? savedReleaseStatus : "",
      awardKey: savedAward,
      honorLevelKey: savedHonorLevel,
      ownedOnly: savedOwnedOnly,
      bookFormat: savedBookFormat,
      challengeFilter: savedChallengeFilter,
      onLoanOnly: savedOnLoanOnly,
      onHoldOnly: savedOnHoldOnly,
      translatedOnly: savedTranslatedOnly,
      originalLanguage: savedOriginalLanguage,
      country: savedCountry,
      countryFamiliarity:
        savedCountryFamiliarity !== "all" ? savedCountryFamiliarity : "",
      settingPlace: savedSettingPlace,
      settingPeriod: savedSettingPeriod,
    });
  });
  const discoverSettingPlaceOptions = $derived(
    collectSettingFacetOptions(
      [...unfilteredDiscoverBooks, ...filteredDiscoverBooks].map(
        (book) => book.setting_places,
      ),
      { limit: 12 },
    ),
  );
  const discoverSettingPeriodOptions = $derived(
    collectSettingFacetOptions(
      [...unfilteredDiscoverBooks, ...filteredDiscoverBooks].map(
        (book) => book.setting_periods,
      ),
      { limit: 12 },
    ),
  );
  const savedSettingPlaceOptions = $derived(
    collectSettingFacetOptions(
      savedBooks.map((book) => book.setting_places),
      { limit: 12 },
    ),
  );
  const savedSettingPeriodOptions = $derived(
    collectSettingFacetOptions(
      savedBooks.map((book) => book.setting_periods),
      { limit: 12 },
    ),
  );
  function toggleSettingPlaceForView(view: FilterableView, place: string) {
    if (view === "saved") {
      savedSettingPlace =
        savedSettingPlace.trim().toLowerCase() === place.toLowerCase()
          ? ""
          : place;
      syncViewFilterUrl("saved");
    } else if (view === "discover") {
      discoverSettingPlace =
        discoverSettingPlace.trim().toLowerCase() === place.toLowerCase()
          ? ""
          : place;
      syncViewFilterUrl("discover");
    }
  }
  function toggleSettingPeriodForView(view: FilterableView, period: string) {
    if (view === "saved") {
      savedSettingPeriod =
        savedSettingPeriod.trim().toLowerCase() === period.toLowerCase()
          ? ""
          : period;
      syncViewFilterUrl("saved");
    } else if (view === "discover") {
      discoverSettingPeriod =
        discoverSettingPeriod.trim().toLowerCase() === period.toLowerCase()
          ? ""
          : period;
      syncViewFilterUrl("discover");
    }
  }
  const shortlistShelfLocations = $derived(
    collectDistinctMetadataValues(savedBooks.map((book) => book.shelf_location)),
  );
  const shortlistAllShelfValues = $derived(
    savedBooks.map((book) => book.shelf_location),
  );
  const shortlistShelfBranchCount = $derived.by(() => {
    const trimmed = savedShelfLocationFilter.trim();
    if (!trimmed) return savedBooks.length;
    return savedBooks.filter((book) =>
      matchesShelfLocationFilter(
        book.shelf_location,
        trimmed,
        savedShelfLocationFilterMode,
      ),
    ).length;
  });
  const shortlistBulkShelfQuickChips = $derived.by(() => {
    const parsed = parseShelfLocationPath(shortlistBulkShelfLocation);
    if (parsed.length > 0) return parsed;
    return shortlistShelfLocations.slice(0, 3);
  });
  const shortlistAcquisitionSources = $derived(
    collectDistinctMetadataValues(
      savedBooks.map((book) => book.acquisition_source),
    ),
  );
  const shortlistRecommenders = $derived(
    collectDistinctMetadataValues(
      savedBooks.map((book) => book.recommended_by),
    ),
  );
  function applyShortlistMoodPaceRanking(books: PageBook[]): PageBook[] {
    if (savedMoods.length === 0 && savedPace === "") {
      return books;
    }
    if (savedMoodStrictness === "exact") {
      return books.filter((book) =>
        matchesMoodsAndPaceFilter(book, savedMoods, savedPace),
      );
    }
    const scored = books.map((book, index) => ({
      book,
      index,
      soft: scoreMoodPaceLength(book, {
        moods: savedMoods,
        pace: savedPace,
        length: savedLength,
      }),
    }));
    const filtered =
      savedMoodStrictness === "balanced"
        ? scored.filter((entry) => entry.soft.passesBalanced)
        : scored;
    return filtered
      .sort((a, b) => b.soft.score - a.soft.score || a.index - b.index)
      .map((entry) => entry.book);
  }
  const shortlistBooksBase = $derived.by(() => {
    const useSoftMoodRanking =
      (savedMoods.length > 0 || savedPace !== "") &&
      savedMoodStrictness !== "exact";
    if (activeSavedSemanticKey !== "") {
      if (savedSemanticLoadedKey !== activeSavedSemanticKey) {
        return [];
      }
      const reconciled = savedSemanticBooks
        .map(withStatusOverride)
        .filter((book) => book.status === "saved" || book.status === "imported")
        .filter((book) =>
          matchesPersonalTagFilters(book.tags ?? [], {
            tags: savedSelectedTags,
            excludeTags: savedExcludedTags,
          }),
        )
        .filter((book) => (!savedOwnedOnly ? true : Boolean(book.owned)))
        .filter((book) =>
          matchesLoanFilters(book.active_loan, savedOnLoanOnly, savedOnHoldOnly),
        )
        .filter((book) =>
          matchesBookAwardFilter(book.awards, {
            award: savedAward,
            honorLevel: savedHonorLevel,
          }),
        )
        .filter((book) =>
          !savedBookFormat
            ? true
            : normalizeBookFormat(book.book_format) === savedBookFormat,
        )
        .filter((book) =>
          matchesShortlistChallengeFilter(
            activeChallengePromptsForShortlistBook(book),
            savedChallengeFilter,
          ),
        )
        .filter((book) =>
          matchesShelfLocationFilter(
            book.shelf_location,
            savedShelfLocationFilter,
            savedShelfLocationFilterMode,
          ),
        )
        .filter((book) =>
          matchesCopyConditionFilter(
            book.copy_condition,
            savedCopyConditionFilter,
          ),
        )
        .filter((book) =>
          matchesMetadataFilter(
            book.acquisition_source,
            savedAcquisitionSourceFilter,
          ),
        )
        .filter((book) =>
          matchesMetadataFilter(book.recommended_by, savedRecommendedByFilter) &&
          matchesShortlistAgeBucket(book.saved_at, savedAgeBucket) &&
          matchesTimeBudgetBucket(book, savedTimeBudget, readingSpeedPreferences) &&
          matchesWorldCoverageFilter(book, {
            translatedOnly: savedTranslatedOnly,
            originalLanguage: savedOriginalLanguage,
            country: savedCountry,
            countryFamiliarity: savedCountryFamiliarity,
            readCountries: readCountriesForFilter,
          }) &&
          matchesSettingPlaceFilter(book.setting_places, savedSettingPlace) &&
          matchesSettingPeriodFilter(book.setting_periods, savedSettingPeriod),
        );
      if (savedSemanticMeta?.effective_mode === "semantic") {
        return applyShortlistMoodPaceRanking(reconciled);
      }
      return applyShortlistMoodPaceRanking(
        sortShortlistBooks(reconciled, shortlistSort),
      );
    }
    return applyShortlistMoodPaceRanking(
      sortShortlistBooks(
        savedBooks.filter(
          (book) =>
            matchesBookFilter(
              book,
              savedSearch,
              savedGenres,
              null,
              savedExcludedGenres,
              savedPublishedAfter,
              savedPublishedBefore,
              useSoftMoodRanking ? "" : savedLength,
              savedSeriesMode,
              savedAuthorFamiliarity,
              savedReleaseStatus,
              savedSelectedTags,
              savedOwnedOnly,
              savedBookFormat,
              savedOnLoanOnly,
              savedTimeBudget,
              readingSpeedPreferences,
              savedOnHoldOnly,
              savedAward,
              savedHonorLevel,
              savedExcludedTags,
            ) &&
            matchesShortlistChallengeFilter(
              activeChallengePromptsForShortlistBook(book),
              savedChallengeFilter,
            ) &&
            matchesShelfLocationFilter(
              book.shelf_location,
              savedShelfLocationFilter,
              savedShelfLocationFilterMode,
            ) &&
            matchesCopyConditionFilter(
              book.copy_condition,
              savedCopyConditionFilter,
            ) &&
            matchesMetadataFilter(
              book.acquisition_source,
              savedAcquisitionSourceFilter,
            ) &&
            matchesMetadataFilter(book.recommended_by, savedRecommendedByFilter) &&
            matchesShortlistAgeBucket(book.saved_at, savedAgeBucket) &&
            matchesWorldCoverageFilter(book, {
              translatedOnly: savedTranslatedOnly,
              originalLanguage: savedOriginalLanguage,
              country: savedCountry,
              countryFamiliarity: savedCountryFamiliarity,
              readCountries: readCountriesForFilter,
            }) &&
            matchesSettingPlaceFilter(book.setting_places, savedSettingPlace) &&
            matchesSettingPeriodFilter(book.setting_periods, savedSettingPeriod),
        ),
        shortlistSort,
      ),
    );
  });
  const shortlistCompletenessSummary = $derived(
    computeMetadataCompletenessSummary(shortlistBooksBase),
  );
  const shortlistBooksBeforeInventory = $derived.by(() => {
    if (!savedMissingMetadata) {
      return shortlistBooksBase;
    }
    return shortlistBooksBase.filter((book) =>
      matchesMissingMetadataFilter(book, savedMissingMetadata),
    );
  });
  const shortlistShelfAuditSummary = $derived(
    savedShelfLocationFilter.trim()
      ? computeShelfAuditSummary(shortlistBooksBeforeInventory)
      : null,
  );
  const matchingShortlistBooks = $derived.by(() => {
    if (savedInventoryStatusFilter === "all") {
      return shortlistBooksBeforeInventory;
    }
    return shortlistBooksBeforeInventory.filter((book) =>
      matchesInventoryStatusFilter(
        book.inventory_status,
        savedInventoryStatusFilter,
      ),
    );
  });
  // Custom order is the reader's own; its position controls need it unchanged.
  const orderedShortlistBooks = $derived(
    shortlistSort === "custom"
      ? matchingShortlistBooks
      : librarrProblemsFirst(matchingShortlistBooks),
  );
  // An edit can stop a book matching the filters. Keep it in place until its
  // details close, so the dialog does not vanish mid-edit.
  const shortlistBooks = $derived.by(() => {
    if (
      detailsBookId === null ||
      orderedShortlistBooks.some((book) => book.id === detailsBookId)
    ) {
      return orderedShortlistBooks;
    }
    const open = savedBooks.find((book) => book.id === detailsBookId);
    return open
      ? orderedShortlistBooks.toSpliced(detailsBookIndex, 0, open)
      : orderedShortlistBooks;
  });
  const shortlistFiltersHideItems = $derived(
    shortlistBooks.length < savedBooks.length,
  );
  let shortlistChecklistExcludeOwned = $state(false);
  let shortlistChecklistIncludeNotes = $state(false);
  let shortlistChecklistPrintActive = $state(false);
  let shortlistChecklistAnnouncement = $state("");
  let shortlistChecklistAnnouncementSeq = $state(0);

  const shortlistChecklistPrintController = createChecklistPrintController({
    setActive: (active) => {
      shortlistChecklistPrintActive = active;
    },
  });

  onDestroy(() => {
    shortlistChecklistPrintController.cleanup();
  });

  const shortlistChecklistItems = $derived(
    buildShortlistChecklistItems(shortlistBooks, {
      excludeOwned: shortlistChecklistExcludeOwned,
      includeNotes: shortlistChecklistIncludeNotes,
    }),
  );

  const shortlistChecklistFilterSummary = $derived(
    formatShortlistFilterSummary({
      sort: shortlistSort,
      search: savedSearch,
      genre: savedGenres.map((item) => genreLabel(item)).join(" + "),
      excludedGenres: savedExcludedGenres,
      tag: savedSelectedTags[0] ?? "",
      tags: savedSelectedTags,
      excludedTags: savedExcludedTags,
      ownedOnly: savedOwnedOnly,
      excludeOwned: shortlistChecklistExcludeOwned,
      bookFormat: savedBookFormat,
      length: savedLength,
      seriesMode: savedSeriesMode,
      authorFamiliarity: savedAuthorFamiliarity,
      releaseStatus: savedReleaseStatus,
      pace: savedPace,
      moods: savedMoods,
      ageBucket: savedAgeBucket,
      onLoanOnly: savedOnLoanOnly,
      publishedAfter: savedPublishedAfter,
      publishedBefore: savedPublishedBefore,
      shelfLocation: savedShelfLocationFilter,
      acquisitionSource: savedAcquisitionSourceFilter,
      recommendedBy: savedRecommendedByFilter,
      onHoldOnly: savedOnHoldOnly,
      moreFilters:
        savedTimeBudget !== "" ||
        savedInventoryStatusFilter !== "all" ||
        savedCopyConditionFilter !== "" ||
        savedAward.trim() !== "" ||
        savedHonorLevel !== "" ||
        savedTranslatedOnly ||
        savedOriginalLanguage.trim() !== "" ||
        savedCountry.trim() !== "" ||
        savedCountryFamiliarity !== "all" ||
        savedSettingPlace.trim() !== "" ||
        savedSettingPeriod.trim() !== "" ||
        savedChallengeFilter !== "",
    }),
  );
  // Semantic search is paged; a checklist of one page would silently omit books.
  const shortlistChecklistPartial = $derived(
    activeSavedSemanticKey !== "" && savedSemanticHasMore,
  );

  function announceShortlistChecklist(message: string) {
    shortlistChecklistAnnouncement = message;
    shortlistChecklistAnnouncementSeq += 1;
  }

  async function handlePrintShortlistChecklist() {
    if (shortlistChecklistPartial || shortlistChecklistItems.length === 0) return;
    await shortlistChecklistPrintController.trigger(() => tick());
  }

  async function handleCopyShortlistChecklist() {
    if (shortlistChecklistPartial || shortlistChecklistItems.length === 0) return;
    const markdown = formatChecklistMarkdown({
      heading: "Bookward Shortlist Checklist",
      filterSummary: shortlistChecklistFilterSummary,
      items: shortlistChecklistItems,
      includeNotes: shortlistChecklistIncludeNotes,
    });
    const clipboard =
      typeof navigator !== "undefined" ? navigator.clipboard : undefined;
    const result = await copyChecklistMarkdown(
      markdown,
      shortlistChecklistItems.length,
      clipboard,
    );
    announceShortlistChecklist(result.message);
  }

  async function updateBookOwnedAndFormat(
    book: PageBook,
    patch: {
      owned?: boolean;
      book_format?: BookFormat | null;
      narrator?: string | null;
      translator?: string | null;
      original_language?: string | null;
      country?: string | null;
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
      cover_url?: string | null;
    },
  ): Promise<boolean> {
    if (pendingBookMetadataIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const hadOwnedOverride = book.id in bookOwnedOverrides;
    const prevOwnedOverride = bookOwnedOverrides[book.id];
    const hadFormatOverride = book.id in bookFormatOverrides;
    const prevFormatOverride = bookFormatOverrides[book.id];
    const hadNarratorOverride = book.id in bookNarratorOverrides;
    const prevNarratorOverride = bookNarratorOverrides[book.id];
    const hadTranslatorOverride = book.id in bookTranslatorOverrides;
    const prevTranslatorOverride = bookTranslatorOverrides[book.id];
    const hadOriginalLanguageOverride = book.id in bookOriginalLanguageOverrides;
    const prevOriginalLanguageOverride = bookOriginalLanguageOverrides[book.id];
    const hadCountryOverride = book.id in bookCountryOverrides;
    const prevCountryOverride = bookCountryOverrides[book.id];
    const hadAudioMinutesOverride = book.id in bookAudioMinutesOverrides;
    const prevAudioMinutesOverride = bookAudioMinutesOverrides[book.id];
    const hadRecommendedByOverride = book.id in bookRecommendedByOverrides;
    const prevRecommendedByOverride = bookRecommendedByOverrides[book.id];
    const hadShelfAcquisitionOverride = book.id in bookShelfAcquisitionOverrides;
    const prevShelfAcquisitionOverride = bookShelfAcquisitionOverrides[book.id];
    const hadMoodsOverride = book.id in bookMoodsOverrides;
    const prevMoodsOverride = bookMoodsOverrides[book.id];
    const hadPaceOverride = book.id in bookPaceOverrides;
    const prevPaceOverride = bookPaceOverrides[book.id];
    const hadCoverUrlOverride = book.id in bookCoverUrlOverrides;
    const prevCoverUrlOverride = bookCoverUrlOverrides[book.id];
    const hasShelfAcquisitionPatch =
      patch.shelf_location !== undefined ||
      patch.acquisition_source !== undefined ||
      patch.acquired_at !== undefined ||
      patch.purchase_price !== undefined ||
      patch.copy_condition !== undefined ||
      patch.inventory_status !== undefined ||
      patch.last_verified_at !== undefined;

    const nextPending = new Set(pendingBookMetadataIds);
    nextPending.add(book.id);
    pendingBookMetadataIds = nextPending;
    if (book.id in bookMetadataErrors) {
      const nextErrors = { ...bookMetadataErrors };
      delete nextErrors[book.id];
      bookMetadataErrors = nextErrors;
    }
    if (patch.owned !== undefined) {
      bookOwnedOverrides = { ...bookOwnedOverrides, [book.id]: patch.owned };
    }
    if (patch.book_format !== undefined) {
      bookFormatOverrides = {
        ...bookFormatOverrides,
        [book.id]: patch.book_format,
      };
    }
    if (patch.narrator !== undefined) {
      bookNarratorOverrides = {
        ...bookNarratorOverrides,
        [book.id]: patch.narrator,
      };
    }
    if (patch.translator !== undefined) {
      bookTranslatorOverrides = {
        ...bookTranslatorOverrides,
        [book.id]: patch.translator,
      };
    }
    if (patch.original_language !== undefined) {
      bookOriginalLanguageOverrides = {
        ...bookOriginalLanguageOverrides,
        [book.id]: patch.original_language,
      };
    }
    if (patch.country !== undefined) {
      bookCountryOverrides = {
        ...bookCountryOverrides,
        [book.id]: patch.country,
      };
    }
    if (patch.audio_minutes !== undefined) {
      bookAudioMinutesOverrides = {
        ...bookAudioMinutesOverrides,
        [book.id]: patch.audio_minutes,
      };
    }
    if (patch.recommended_by !== undefined) {
      bookRecommendedByOverrides = {
        ...bookRecommendedByOverrides,
        [book.id]: patch.recommended_by,
      };
    }
    if (hasShelfAcquisitionPatch) {
      bookShelfAcquisitionOverrides = {
        ...bookShelfAcquisitionOverrides,
        [book.id]: {
          ...(prevShelfAcquisitionOverride ?? {}),
          ...(patch.shelf_location !== undefined
            ? { shelf_location: patch.shelf_location }
            : {}),
          ...(patch.acquisition_source !== undefined
            ? { acquisition_source: patch.acquisition_source }
            : {}),
          ...(patch.acquired_at !== undefined
            ? { acquired_at: patch.acquired_at }
            : {}),
          ...(patch.purchase_price !== undefined
            ? { purchase_price: patch.purchase_price }
            : {}),
          ...(patch.copy_condition !== undefined
            ? { copy_condition: patch.copy_condition }
            : {}),
          ...(patch.inventory_status !== undefined
            ? { inventory_status: patch.inventory_status }
            : {}),
          ...(patch.last_verified_at !== undefined
            ? { last_verified_at: patch.last_verified_at }
            : {}),
        },
      };
    }
    if (patch.moods !== undefined) {
      bookMoodsOverrides = {
        ...bookMoodsOverrides,
        [book.id]: normalizeMoods(patch.moods),
      };
    }
    if (patch.pace !== undefined) {
      bookPaceOverrides = {
        ...bookPaceOverrides,
        [book.id]: normalizePace(patch.pace),
      };
    }
    if (patch.cover_url !== undefined) {
      bookCoverUrlOverrides = {
        ...bookCoverUrlOverrides,
        [book.id]: normalizeCoverUrl(patch.cover_url) ?? "",
      };
    }

    try {
      const response = await fetch(`/api/recommendations/${book.id}/metadata`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(patch),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        owned?: boolean;
        book_format?: BookFormat | null;
        narrator?: string | null;
        translator?: string | null;
        original_language?: string | null;
        country?: string | null;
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
        cover_url?: string | null;
        copies?: unknown;
        copy_count?: number;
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
      if (payload.owned !== undefined) {
        bookOwnedOverrides = {
          ...bookOwnedOverrides,
          [book.id]: Boolean(payload.owned),
        };
      }
      if ("book_format" in payload) {
        bookFormatOverrides = {
          ...bookFormatOverrides,
          [book.id]: normalizeBookFormat(payload.book_format),
        };
      }
      if ("narrator" in payload) {
        bookNarratorOverrides = {
          ...bookNarratorOverrides,
          [book.id]: normalizeContributorCredit(payload.narrator),
        };
      }
      if ("translator" in payload) {
        bookTranslatorOverrides = {
          ...bookTranslatorOverrides,
          [book.id]: normalizeContributorCredit(payload.translator),
        };
      }
      if ("original_language" in payload) {
        bookOriginalLanguageOverrides = {
          ...bookOriginalLanguageOverrides,
          [book.id]: normalizeOriginalLanguage(payload.original_language),
        };
      }
      if ("country" in payload) {
        bookCountryOverrides = {
          ...bookCountryOverrides,
          [book.id]: normalizeCountry(payload.country),
        };
      }
      if ("audio_minutes" in payload) {
        bookAudioMinutesOverrides = {
          ...bookAudioMinutesOverrides,
          [book.id]: normalizeAudioMinutes(payload.audio_minutes),
        };
      }
      if ("recommended_by" in payload) {
        bookRecommendedByOverrides = {
          ...bookRecommendedByOverrides,
          [book.id]: normalizeRecommendedBy(payload.recommended_by),
        };
      }
      if (
        hasShelfAcquisitionPatch ||
        "shelf_location" in payload ||
        "acquisition_source" in payload ||
        "acquired_at" in payload ||
        "purchase_price" in payload ||
        "copy_condition" in payload ||
        "inventory_status" in payload ||
        "last_verified_at" in payload
      ) {
        bookShelfAcquisitionOverrides = {
          ...bookShelfAcquisitionOverrides,
          [book.id]: {
            ...(bookShelfAcquisitionOverrides[book.id] ?? {}),
            ...("shelf_location" in payload
              ? { shelf_location: normalizeShelfLocation(payload.shelf_location) }
              : {}),
            ...("acquisition_source" in payload
              ? {
                  acquisition_source: normalizeAcquisitionSource(
                    payload.acquisition_source,
                  ),
                }
              : {}),
            ...("acquired_at" in payload
              ? { acquired_at: normalizeAcquiredAt(payload.acquired_at) }
              : {}),
            ...("purchase_price" in payload
              ? { purchase_price: normalizePurchasePrice(payload.purchase_price) }
              : {}),
            ...("copy_condition" in payload
              ? { copy_condition: normalizeCopyCondition(payload.copy_condition) }
              : {}),
            ...("inventory_status" in payload
              ? {
                  inventory_status: normalizeInventoryStatus(
                    payload.inventory_status,
                  ),
                }
              : {}),
            ...("last_verified_at" in payload
              ? {
                  last_verified_at: normalizeLastVerifiedAt(
                    payload.last_verified_at,
                  ),
                }
              : {}),
          },
        };
      }
      if ("moods" in payload) {
        bookMoodsOverrides = {
          ...bookMoodsOverrides,
          [book.id]: normalizeMoods(payload.moods),
        };
      }
      if ("pace" in payload) {
        bookPaceOverrides = {
          ...bookPaceOverrides,
          [book.id]: normalizePace(payload.pace),
        };
      }
      if ("cover_url" in payload) {
        bookCoverUrlOverrides = {
          ...bookCoverUrlOverrides,
          [book.id]: normalizeCoverUrl(payload.cover_url) ?? "",
        };
      }
      if (Array.isArray(payload.copies)) {
        bookCopyOverrides = {
          ...bookCopyOverrides,
          [book.id]: normalizeBookCopies(payload.copies),
        };
      }
      if (patch.cover_url !== undefined) {
        announceActionSuccess(
          patch.cover_url !== null
            ? `Updated cover for ${book.title}.`
            : `Reset cover for ${book.title} to automatic.`,
        );
      } else if (patch.inventory_status !== undefined) {
        announceActionSuccess(
          patch.inventory_status === "present"
            ? `Verified ${book.title} present on shelf.`
            : patch.inventory_status === "missing"
              ? `Marked ${book.title} missing from shelf.`
              : `Cleared shelf verification for ${book.title}.`,
        );
      }
      return true;
    } catch (error) {
      if (isStale()) return false;
      if (patch.owned !== undefined) {
        const rolledBack = { ...bookOwnedOverrides };
        if (hadOwnedOverride) rolledBack[book.id] = prevOwnedOverride;
        else delete rolledBack[book.id];
        bookOwnedOverrides = rolledBack;
      }
      if (patch.book_format !== undefined) {
        const rolledBack = { ...bookFormatOverrides };
        if (hadFormatOverride) rolledBack[book.id] = prevFormatOverride;
        else delete rolledBack[book.id];
        bookFormatOverrides = rolledBack;
      }
      if (patch.narrator !== undefined) {
        const rolledBack = { ...bookNarratorOverrides };
        if (hadNarratorOverride) rolledBack[book.id] = prevNarratorOverride;
        else delete rolledBack[book.id];
        bookNarratorOverrides = rolledBack;
      }
      if (patch.translator !== undefined) {
        const rolledBack = { ...bookTranslatorOverrides };
        if (hadTranslatorOverride) rolledBack[book.id] = prevTranslatorOverride;
        else delete rolledBack[book.id];
        bookTranslatorOverrides = rolledBack;
      }
      if (patch.original_language !== undefined) {
        const rolledBack = { ...bookOriginalLanguageOverrides };
        if (hadOriginalLanguageOverride) {
          rolledBack[book.id] = prevOriginalLanguageOverride;
        } else {
          delete rolledBack[book.id];
        }
        bookOriginalLanguageOverrides = rolledBack;
      }
      if (patch.country !== undefined) {
        const rolledBack = { ...bookCountryOverrides };
        if (hadCountryOverride) rolledBack[book.id] = prevCountryOverride;
        else delete rolledBack[book.id];
        bookCountryOverrides = rolledBack;
      }
      if (patch.audio_minutes !== undefined) {
        const rolledBack = { ...bookAudioMinutesOverrides };
        if (hadAudioMinutesOverride) {
          rolledBack[book.id] = prevAudioMinutesOverride;
        } else {
          delete rolledBack[book.id];
        }
        bookAudioMinutesOverrides = rolledBack;
      }
      if (patch.recommended_by !== undefined) {
        const rolledBack = { ...bookRecommendedByOverrides };
        if (hadRecommendedByOverride) {
          rolledBack[book.id] = prevRecommendedByOverride;
        } else {
          delete rolledBack[book.id];
        }
        bookRecommendedByOverrides = rolledBack;
      }
      if (hasShelfAcquisitionPatch) {
        const rolledBack = { ...bookShelfAcquisitionOverrides };
        if (hadShelfAcquisitionOverride) {
          rolledBack[book.id] = prevShelfAcquisitionOverride;
        } else {
          delete rolledBack[book.id];
        }
        bookShelfAcquisitionOverrides = rolledBack;
      }
      if (patch.moods !== undefined) {
        const rolledBack = { ...bookMoodsOverrides };
        if (hadMoodsOverride) rolledBack[book.id] = prevMoodsOverride;
        else delete rolledBack[book.id];
        bookMoodsOverrides = rolledBack;
      }
      if (patch.pace !== undefined) {
        const rolledBack = { ...bookPaceOverrides };
        if (hadPaceOverride) rolledBack[book.id] = prevPaceOverride;
        else delete rolledBack[book.id];
        bookPaceOverrides = rolledBack;
      }
      if (patch.cover_url !== undefined) {
        const rolledBack = { ...bookCoverUrlOverrides };
        if (hadCoverUrlOverride) rolledBack[book.id] = prevCoverUrlOverride;
        else delete rolledBack[book.id];
        bookCoverUrlOverrides = rolledBack;
      }
      const message = clientFetchErrorMessage(
        error,
        "Book metadata could not be saved.",
      );
      bookMetadataErrors = { ...bookMetadataErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookMetadataIds);
        remaining.delete(book.id);
        pendingBookMetadataIds = remaining;
      }
    }
  }

  async function saveBookLoan(book: PageBook, input: BookLoanInput): Promise<boolean> {
    if (pendingBookLoanIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookLoanIds);
    nextPending.add(book.id);
    pendingBookLoanIds = nextPending;
    if (book.id in bookLoanErrors) {
      const nextErrors = { ...bookLoanErrors };
      delete nextErrors[book.id];
      bookLoanErrors = nextErrors;
    }
    try {
      const response = await fetch(`/api/recommendations/${book.id}/loan`, {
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
      bookLoanOverrides = {
        ...bookLoanOverrides,
        [book.id]: normalizeBookLoan(payload.active_loan),
      };
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(
        error,
        "Book loan could not be saved.",
      );
      bookLoanErrors = { ...bookLoanErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookLoanIds);
        remaining.delete(book.id);
        pendingBookLoanIds = remaining;
      }
    }
  }

  async function returnBookLoan(book: PageBook): Promise<boolean> {
    if (pendingBookLoanIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookLoanIds);
    nextPending.add(book.id);
    pendingBookLoanIds = nextPending;
    if (book.id in bookLoanErrors) {
      const nextErrors = { ...bookLoanErrors };
      delete nextErrors[book.id];
      bookLoanErrors = nextErrors;
    }
    try {
      const response = await fetch(`/api/recommendations/${book.id}/loan/return`, {
        method: "POST",
        headers: {
          ...profileHeaders,
        },
      });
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
      bookLoanOverrides = {
        ...bookLoanOverrides,
        [book.id]: null,
      };
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(
        error,
        "Book loan could not be marked returned.",
      );
      bookLoanErrors = { ...bookLoanErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookLoanIds);
        remaining.delete(book.id);
        pendingBookLoanIds = remaining;
      }
    }
  }

  async function checkoutBookHold(
    book: PageBook,
    input?: BookHoldCheckoutInput,
  ): Promise<boolean> {
    if (pendingBookLoanIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookLoanIds);
    nextPending.add(book.id);
    pendingBookLoanIds = nextPending;
    if (book.id in bookLoanErrors) {
      const nextErrors = { ...bookLoanErrors };
      delete nextErrors[book.id];
      bookLoanErrors = nextErrors;
    }
    try {
      const hasInput = Boolean(input && Object.keys(input).length > 0);
      const response = await fetch(
        `/api/recommendations/${book.id}/loan/checkout`,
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
          payloadErrorMessage(payload, "Library hold could not be checked out."),
        );
      }
      bookLoanOverrides = {
        ...bookLoanOverrides,
        [book.id]: normalizeBookLoan(payload.active_loan),
      };
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(
        error,
        "Library hold could not be checked out.",
      );
      bookLoanErrors = { ...bookLoanErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookLoanIds);
        remaining.delete(book.id);
        pendingBookLoanIds = remaining;
      }
    }
  }

  async function createBookAward(
    book: PageBook,
    input: BookAwardInput,
  ): Promise<boolean> {
    if (pendingBookAwardIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookAwardIds);
    nextPending.add(book.id);
    pendingBookAwardIds = nextPending;
    if (book.id in bookAwardErrors) {
      const nextErrors = { ...bookAwardErrors };
      delete nextErrors[book.id];
      bookAwardErrors = nextErrors;
    }
    try {
      const response = await fetch(`/api/recommendations/${book.id}/awards`, {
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
        const existing = normalizeBookAwards(
          book.id in bookAwardOverrides ? bookAwardOverrides[book.id] : book.awards,
        );
        bookAwardOverrides = {
          ...bookAwardOverrides,
          [book.id]: [created, ...existing.filter((entry) => entry.id !== created.id)],
        };
      }
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(
        error,
        "Book award could not be saved.",
      );
      bookAwardErrors = { ...bookAwardErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookAwardIds);
        remaining.delete(book.id);
        pendingBookAwardIds = remaining;
      }
    }
  }

  async function updateBookAward(
    book: PageBook,
    awardId: number,
    input: BookAwardInput,
  ): Promise<boolean> {
    if (pendingBookAwardIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookAwardIds);
    nextPending.add(book.id);
    pendingBookAwardIds = nextPending;
    if (book.id in bookAwardErrors) {
      const nextErrors = { ...bookAwardErrors };
      delete nextErrors[book.id];
      bookAwardErrors = nextErrors;
    }
    try {
      const response = await fetch(
        `/api/recommendations/${book.id}/awards/${awardId}`,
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
        const existing = normalizeBookAwards(
          book.id in bookAwardOverrides ? bookAwardOverrides[book.id] : book.awards,
        );
        bookAwardOverrides = {
          ...bookAwardOverrides,
          [book.id]: existing.map((entry) =>
            entry.id === updated.id ? updated : entry,
          ),
        };
      }
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(
        error,
        "Book award could not be updated.",
      );
      bookAwardErrors = { ...bookAwardErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookAwardIds);
        remaining.delete(book.id);
        pendingBookAwardIds = remaining;
      }
    }
  }

  async function deleteBookAward(
    book: PageBook,
    awardId: number,
  ): Promise<boolean> {
    if (pendingBookAwardIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookAwardIds);
    nextPending.add(book.id);
    pendingBookAwardIds = nextPending;
    if (book.id in bookAwardErrors) {
      const nextErrors = { ...bookAwardErrors };
      delete nextErrors[book.id];
      bookAwardErrors = nextErrors;
    }
    try {
      const response = await fetch(
        `/api/recommendations/${book.id}/awards/${awardId}`,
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
      const existing = normalizeBookAwards(
        book.id in bookAwardOverrides ? bookAwardOverrides[book.id] : book.awards,
      );
      bookAwardOverrides = {
        ...bookAwardOverrides,
        [book.id]: existing.filter((entry) => entry.id !== awardId),
      };
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(
        error,
        "Book award could not be removed.",
      );
      bookAwardErrors = { ...bookAwardErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookAwardIds);
        remaining.delete(book.id);
        pendingBookAwardIds = remaining;
      }
    }
  }

  async function mutateBookComponents(
    book: PageBook,
    url: string,
    method: "POST" | "PUT" | "DELETE",
    fallbackError: string,
    body?: BookComponentInput | { ordered_ids: number[] },
  ): Promise<boolean> {
    if (pendingBookComponentIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookComponentIds);
    nextPending.add(book.id);
    pendingBookComponentIds = nextPending;
    if (book.id in bookComponentErrors) {
      const nextErrors = { ...bookComponentErrors };
      delete nextErrors[book.id];
      bookComponentErrors = nextErrors;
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
      bookComponentOverrides = {
        ...bookComponentOverrides,
        [book.id]: normalizeBookComponents(payload.components),
      };
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(error, fallbackError);
      bookComponentErrors = { ...bookComponentErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookComponentIds);
        remaining.delete(book.id);
        pendingBookComponentIds = remaining;
      }
    }
  }

  function createBookComponent(
    book: PageBook,
    input: BookComponentInput,
  ): Promise<boolean> {
    return mutateBookComponents(
      book,
      `/api/recommendations/${book.id}/components`,
      "POST",
      "Book component could not be saved.",
      input,
    );
  }

  function updateBookComponent(
    book: PageBook,
    componentId: number,
    input: BookComponentInput,
  ): Promise<boolean> {
    return mutateBookComponents(
      book,
      `/api/recommendations/${book.id}/components/${componentId}`,
      "PUT",
      "Book component could not be updated.",
      input,
    );
  }

  function reorderBookComponents(
    book: PageBook,
    orderedIds: number[],
  ): Promise<boolean> {
    return mutateBookComponents(
      book,
      `/api/recommendations/${book.id}/components/reorder`,
      "PUT",
      "Book contents could not be reordered.",
      { ordered_ids: orderedIds },
    );
  }

  function deleteBookComponent(
    book: PageBook,
    componentId: number,
  ): Promise<boolean> {
    return mutateBookComponents(
      book,
      `/api/recommendations/${book.id}/components/${componentId}`,
      "DELETE",
      "Book component could not be deleted.",
    );
  }

  function applyBookCopySyncPayload(
    bookId: number,
    payload: BookCopySyncSummary & { copies?: unknown },
  ) {
    if (Array.isArray(payload.copies)) {
      bookCopyOverrides = {
        ...bookCopyOverrides,
        [bookId]: normalizeBookCopies(payload.copies),
      };
    }
    if (typeof payload.owned === "boolean") {
      bookOwnedOverrides = { ...bookOwnedOverrides, [bookId]: payload.owned };
    }
    if ("book_format" in payload) {
      bookFormatOverrides = {
        ...bookFormatOverrides,
        [bookId]: normalizeBookFormat(payload.book_format),
      };
    }
    const nextShelf: Partial<ShelfAcquisitionMetadata> = {
      ...(bookShelfAcquisitionOverrides[bookId] ?? {}),
    };
    let touchedShelf = false;
    if ("shelf_location" in payload) {
      nextShelf.shelf_location = payload.shelf_location ?? null;
      touchedShelf = true;
    }
    if ("acquisition_source" in payload) {
      nextShelf.acquisition_source = payload.acquisition_source ?? null;
      touchedShelf = true;
    }
    if ("acquired_at" in payload) {
      nextShelf.acquired_at = payload.acquired_at ?? null;
      touchedShelf = true;
    }
    if ("purchase_price" in payload) {
      nextShelf.purchase_price = payload.purchase_price ?? null;
      touchedShelf = true;
    }
    if ("replacement_value" in payload) {
      nextShelf.replacement_value = payload.replacement_value ?? null;
      touchedShelf = true;
    }
    if ("copy_condition" in payload) {
      nextShelf.copy_condition = payload.copy_condition ?? null;
      touchedShelf = true;
    }
    if ("inventory_status" in payload) {
      nextShelf.inventory_status = payload.inventory_status ?? null;
      touchedShelf = true;
    }
    if ("last_verified_at" in payload) {
      nextShelf.last_verified_at = payload.last_verified_at ?? null;
      touchedShelf = true;
    }
    if ("disposition_status" in payload) {
      nextShelf.disposition_status = payload.disposition_status ?? null;
      touchedShelf = true;
    }
    if ("deaccessioned_at" in payload) {
      nextShelf.deaccessioned_at = payload.deaccessioned_at ?? null;
      touchedShelf = true;
    }
    if ("disposal_proceeds" in payload) {
      nextShelf.disposal_proceeds = payload.disposal_proceeds ?? null;
      touchedShelf = true;
    }
    if (touchedShelf) {
      bookShelfAcquisitionOverrides = {
        ...bookShelfAcquisitionOverrides,
        [bookId]: nextShelf,
      };
    }
  }

  async function mutateBookCopy(
    book: PageBook,
    url: string,
    method: "POST" | "PUT" | "DELETE",
    fallbackError: string,
    body?: BookCopyInput,
  ): Promise<boolean> {
    if (pendingBookCopyIds.has(book.id)) return false;
    const capturedEpoch = bookMetadataEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== bookMetadataEpoch ||
      capturedProfileId !== data.user?.profile_id;
    const nextPending = new Set(pendingBookCopyIds);
    nextPending.add(book.id);
    pendingBookCopyIds = nextPending;
    if (book.id in bookCopyErrors) {
      const nextErrors = { ...bookCopyErrors };
      delete nextErrors[book.id];
      bookCopyErrors = nextErrors;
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
        message?: string;
        detail?: string;
      };
      if (isStale()) return false;
      if (!response.ok) {
        throw new Error(payloadErrorMessage(payload, fallbackError));
      }
      applyBookCopySyncPayload(book.id, payload);
      return true;
    } catch (error) {
      if (isStale()) return false;
      const message = clientFetchErrorMessage(error, fallbackError);
      bookCopyErrors = { ...bookCopyErrors, [book.id]: message };
      return false;
    } finally {
      if (!isStale()) {
        const remaining = new Set(pendingBookCopyIds);
        remaining.delete(book.id);
        pendingBookCopyIds = remaining;
      }
    }
  }

  function createBookCopy(book: PageBook, input: BookCopyInput): Promise<boolean> {
    return mutateBookCopy(
      book,
      `/api/recommendations/${book.id}/copies`,
      "POST",
      "Book copy could not be saved.",
      input,
    );
  }

  function updateBookCopy(
    book: PageBook,
    copyId: number,
    input: BookCopyInput,
  ): Promise<boolean> {
    return mutateBookCopy(
      book,
      `/api/recommendations/${book.id}/copies/${copyId}`,
      "PUT",
      "Book copy could not be updated.",
      input,
    );
  }

  function promoteBookCopy(book: PageBook, copyId: number): Promise<boolean> {
    return mutateBookCopy(
      book,
      `/api/recommendations/${book.id}/copies/${copyId}/promote`,
      "POST",
      "Primary copy could not be updated.",
    );
  }

  function deleteBookCopy(book: PageBook, copyId: number): Promise<boolean> {
    return mutateBookCopy(
      book,
      `/api/recommendations/${book.id}/copies/${copyId}`,
      "DELETE",
      "Book copy could not be removed.",
    );
  }

  function clearShortlistPositionDraft(bookId: number) {
    if (!(bookId in shortlistPositionDrafts)) return;
    const next = { ...shortlistPositionDrafts };
    delete next[bookId];
    shortlistPositionDrafts = next;
  }

  function clearShortlistPositionError(bookId: number) {
    if (!(bookId in shortlistPositionErrors)) return;
    const next = { ...shortlistPositionErrors };
    delete next[bookId];
    shortlistPositionErrors = next;
  }

  function focusShortlistReorderControl(
    bookId: number,
    controlKind: "input" | "top" | "up" | "down",
  ) {
    if (typeof document === "undefined") return;
    const selector =
      controlKind === "up"
        ? `[data-shortlist-move-up="${bookId}"]`
        : controlKind === "down"
          ? `[data-shortlist-move-down="${bookId}"]`
          : `[data-shortlist-position-input="${bookId}"]`;
    const preferred = document.querySelector<HTMLElement>(selector);
    if (
      preferred &&
      !(preferred instanceof HTMLButtonElement && preferred.disabled)
    ) {
      preferred.focus();
      return;
    }
    const fallback = document.querySelector<HTMLInputElement>(
      `[data-shortlist-position-input="${bookId}"]`,
    );
    fallback?.focus();
  }

  async function updateShortlistPosition(
    book: PageBook,
    targetPosition: number,
    controlKind: "input" | "top" | "up" | "down",
  ) {
    if (pendingShortlistPosition) return;
    const totalCount = allShortlistCustomOrder.length;
    if (totalCount === 0) return;
    const clampedTarget = Math.max(1, Math.min(Math.trunc(targetPosition), totalCount));
    const currentGlobalPos = globalShortlistPositionById.get(book.id) ?? 1;
    const hasExplicitRank = normalizeShortlistPosition(book.shortlist_position) !== null;
    clearShortlistPositionDraft(book.id);
    clearShortlistPositionError(book.id);
    if (clampedTarget === currentGlobalPos && hasExplicitRank) {
      return;
    }
    const capturedEpoch = shortlistPositionEpoch;
    const capturedProfileId = data.user?.profile_id;
    const isStale = () =>
      capturedEpoch !== shortlistPositionEpoch ||
      capturedProfileId !== data.user?.profile_id;
    pendingShortlistPosition = true;
    try {
      const response = await fetch(
        `/api/recommendations/${book.id}/shortlist-position`,
        {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify({ shortlist_position: clampedTarget }),
        },
      );
      const payload = (await response.json().catch(() => ({}))) as {
        shortlist_position?: number | null;
        positions?: Array<{ id: number; shortlist_position: number | null }>;
        message?: string;
        detail?: string;
      };
      if (isStale()) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Shortlist position could not be saved."),
        );
      }
      const nextOverrides: Record<number, number | null> = {
        ...bookShortlistPositionOverrides,
      };
      if (Array.isArray(payload.positions) && payload.positions.length > 0) {
        for (const entry of payload.positions) {
          if (typeof entry.id === "number" && Number.isInteger(entry.id)) {
            nextOverrides[entry.id] = normalizeShortlistPosition(
              entry.shortlist_position,
            );
          }
        }
      } else {
        nextOverrides[book.id] =
          normalizeShortlistPosition(payload.shortlist_position) ?? clampedTarget;
      }
      bookShortlistPositionOverrides = nextOverrides;
      shortlistPositionAnnouncement = `Moved ${book.title} to position #${clampedTarget} of ${totalCount}.`;
      shortlistPositionAnnouncementSeq += 1;
      pendingShortlistPosition = false;
      await tick();
      if (!isStale()) {
        focusShortlistReorderControl(book.id, controlKind);
      }
    } catch (error) {
      if (isStale()) return;
      const errorMessage = clientFetchErrorMessage(
        error,
        "Shortlist position could not be saved.",
      );
      shortlistPositionErrors = {
        ...shortlistPositionErrors,
        [book.id]: errorMessage,
      };
      announceActionError(errorMessage);
    } finally {
      if (!isStale()) {
        pendingShortlistPosition = false;
      }
    }
  }

  function commitShortlistPositionDraft(book: PageBook) {
    if (pendingShortlistPosition) return;
    if (!(book.id in shortlistPositionDrafts)) return;
    const raw = shortlistPositionDrafts[book.id] ?? "";
    const cleaned = raw.trim().replace(/^#/, "").trim();
    clearShortlistPositionDraft(book.id);
    if (!/^\d+$/.test(cleaned)) return;
    const parsed = Number.parseInt(cleaned, 10);
    if (!Number.isInteger(parsed) || parsed < 1) return;
    void updateShortlistPosition(book, parsed, "input");
  }
  const spotlightBook = $derived(
    spotlightBookId === null
      ? null
      : (shortlistBooks.find((book) => book.id === spotlightBookId) ?? null),
  );
  $effect(() => {
    if (
      spotlightBookId !== null &&
      !shortlistBooks.some((book) => book.id === spotlightBookId)
    ) {
      spotlightBookId = null;
    }
  });

  function pickNextShortlistBook(focusSpotlight = false) {
    const { book, nextSeenIds } = pickRandomShortlistBook(
      shortlistBooks,
      spotlightSeenIds,
      spotlightBookId,
    );
    spotlightSeenIds = nextSeenIds;
    if (!book) {
      spotlightBookId = null;
      return;
    }
    spotlightBookId = book.id;
    const waitLabel = formatSavedWaitTime(book.saved_at);
    spotlightPickAnnouncement = `Picked ${book.title}${book.author ? ` by ${book.author}` : ""}${waitLabel ? `, ${waitLabel.toLowerCase()}` : ""}.`;
    spotlightPickAnnouncementSeq += 1;
    if (focusSpotlight) {
      void tick().then(() => {
        spotlightHeadingEl?.focus();
      });
    }
  }

  function dismissSpotlightPick() {
    spotlightBookId = null;
    void tick().then(() => {
      pickOneButtonEl?.focus();
    });
  }

  function jumpToSpotlightCard(bookId: number) {
    if (typeof document === "undefined") return;
    const card = document.querySelector<HTMLElement>(
      `article[data-book-card="${bookId}"]`,
    );
    if (!card) return;
    card.scrollIntoView({
      behavior: motionDuration(250) === 0 ? "auto" : "smooth",
      block: "center",
    });
    const focusTarget =
      card.querySelector<HTMLElement>("button, a, [tabindex]") ?? card;
    focusTarget.focus({ preventScroll: true });
    highlightedShortlistCardId = bookId;
    if (highlightedShortlistCardTimer !== null) {
      clearTimeout(highlightedShortlistCardTimer);
    }
    highlightedShortlistCardTimer = setTimeout(() => {
      if (highlightedShortlistCardId === bookId) {
        highlightedShortlistCardId = null;
      }
      highlightedShortlistCardTimer = null;
    }, 2200);
  }
  const isQueriedDecisionMode = $derived(
    decisionFilter !== "read" &&
      (decisionFilter !== "all" ||
        Boolean(decisionsSearch.trim() || decisionsGenre.trim())),
  );
  const activeDecisionApiStatus = $derived(
    decisionFilter === "waiting" ||
      decisionFilter === "rejected" ||
      decisionFilter === "dnf"
      ? decisionFilter
      : "decisions",
  );
  const activeDecisionQueryKey = $derived(
    `${activeDecisionApiStatus}\u0000${decisionsSearch.trim().toLowerCase()}\u0000${decisionsGenre.trim().toLowerCase()}`,
  );
  const committedDecisionStatus = $derived(
    queriedDecisionLoadedKey ? queriedDecisionLoadedKey.split("\u0000")[0] : "",
  );
  const unfilteredDecisionBooks = $derived.by(() => {
    const decisionIdSet = new Set(
      [...workspaceDecisions, ...additionalDecisionBooks].map((book) => book.id),
    );
    const optimisticDecisions = allBooks.filter(
      (book) =>
        !decisionIdSet.has(book.id) &&
        ["rejected", "maybe_later", "dnf"].includes(book.status),
    );
    const optimisticNew: PageBook[] = [];
    const optimisticRestored: PageBook[] = [];
    for (const book of optimisticDecisions) {
      const savedViewIndex = undoBookSnapshots.get(book.id)?.decisionViewIndex;
      if (savedViewIndex !== undefined && savedViewIndex >= 0) {
        optimisticRestored.push(book);
      } else {
        optimisticNew.push(book);
      }
    }
    const seen = new Set<number>(optimisticDecisions.map((book) => book.id));
    const ordered = [...optimisticNew];
    for (const raw of [...workspaceDecisions, ...additionalDecisionBooks]) {
      if (seen.has(raw.id)) continue;
      seen.add(raw.id);
      const book = withStatusOverride(raw);
      if (["rejected", "maybe_later", "dnf"].includes(book.status)) {
        ordered.push(book);
      }
    }
    optimisticRestored.sort(
      (left, right) =>
        (undoBookSnapshots.get(left.id)?.decisionViewIndex ?? 0) -
        (undoBookSnapshots.get(right.id)?.decisionViewIndex ?? 0),
    );
    for (const book of optimisticRestored) {
      const targetIndex = undoBookSnapshots.get(book.id)?.decisionViewIndex ?? ordered.length;
      ordered.splice(Math.min(Math.max(0, targetIndex), ordered.length), 0, book);
    }
    return ordered;
  });
  const discoverPreparation = $derived.by(() => {
    const base = workspacePreparation;
    const scanning = Boolean(
      base.scanning || jobTrackerState.scanningActive || localScanningQueued,
    );
    const scoring = Boolean(
      base.scoring ||
        jobTrackerState.scoringActive ||
        workspaceCatalogQuality.audit.active,
    );
    return {
      active: Boolean(base.active || scanning || scoring),
      scanning,
      scoring,
    };
  });
  const isPreparingDiscover = $derived(Boolean(discoverPreparation.active));
  const isScoringOnlyDiscover = $derived(
    Boolean(discoverPreparation.scoring) && !discoverPreparation.scanning,
  );
  const priorDecisionCount = $derived(
    Math.max(
      workspacePriorDecisionCount,
      shortlistTotalCount + unfilteredDecisionBooks.length,
    ),
  );
  const hasPriorDiscoverActivity = $derived(
    (workspaceReadCount ?? data.readCount ?? 0) > 0 || priorDecisionCount > 0,
  );
  const emptyDiscoverState = $derived<EmptyDiscoverState>(
    isPreparingDiscover
      ? isScoringOnlyDiscover
        ? "preparing_score"
        : "preparing_scan"
      : hasPriorDiscoverActivity
        ? "caught_up"
        : "cold_start",
  );
  $effect(() => {
    if (typeof window === "undefined") return;
    if (
      activeView !== "discover" ||
      !hydratedSlices.discover ||
      discoverViewVisibleBooks.length > 0 ||
      effectiveDiscoverHasMore ||
      !discoverPreparation.active ||
      jobTrackerState.activeCount > 0
    ) {
      return;
    }
    if (untrack(() => localScanningQueued)) {
      localScanningQueued = false;
      void runCoordinatedWorkspaceRefresh();
    }
    const timer = window.setInterval(() => {
      void runCoordinatedWorkspaceRefresh();
    }, 4000);
    return () => window.clearInterval(timer);
  });
  const decisionBooks = $derived.by(() => {
    const matchesRevisitFilter = (book: PageBook) =>
      decisionFilter !== "dnf" || !dnfRevisitLaterOnly || isRevisitLaterDnfBook(book);
    if (!isQueriedDecisionMode) {
      return unfilteredDecisionBooks.filter(matchesRevisitFilter);
    }
    const matchesDecisionStatus = (book: PageBook) =>
      decisionFilter === "waiting"
        ? isBookDeferred(book)
        : ["rejected", "maybe_later", "dnf"].includes(book.status) &&
          (decisionFilter === "all" || book.status === decisionFilter) &&
          matchesRevisitFilter(book);
    const matchesDecisionTab = (book: PageBook) =>
      matchesDecisionStatus(book) &&
      matchesBookFilter(book, decisionsSearch, decisionsGenre);
    if (queriedDecisionLoadedKey === activeDecisionQueryKey) {
      const queriedIdSet = new Set(queriedDecisionBooks.map((book) => book.id));
      const optimisticMatches = allBooks.filter(
        (book) =>
          bookStatusOverrides[book.id] !== undefined &&
          !queriedIdSet.has(book.id) &&
          matchesDecisionTab(book),
      );
      return [
        ...optimisticMatches,
        ...queriedDecisionBooks.map(withStatusOverride).filter(matchesDecisionTab),
      ];
    }
    if (committedDecisionStatus === activeDecisionApiStatus) {
      const queriedIdSet = new Set(queriedDecisionBooks.map((book) => book.id));
      const optimisticMatches = allBooks.filter(
        (book) =>
          bookStatusOverrides[book.id] !== undefined &&
          !queriedIdSet.has(book.id) &&
          matchesDecisionTab(book),
      );
      return [
        ...optimisticMatches,
        ...queriedDecisionBooks.map(withStatusOverride).filter(matchesDecisionStatus),
      ];
    }
    if (committedDecisionStatus === "" && decisionFilter === "all") {
      return unfilteredDecisionBooks;
    }
    return unfilteredDecisionBooks.filter(matchesDecisionTab);
  });
  const unfilteredDecisionsHasMore = $derived(
    decisionsHasMoreOverride ?? Boolean(data.decisions_has_more),
  );
  const wrapUpDnfDecisions = $derived(
    unfilteredDecisionBooks.filter((book) => book.status === "dnf"),
  );
  const decisionsHasMore = $derived(
    decisionFilter === "read"
      ? false
      : isQueriedDecisionMode
        ? queriedDecisionLoadedKey === activeDecisionQueryKey
          ? queriedDecisionsHasMore
          : !queriedDecisionPending &&
              !decisionsLoading &&
              !decisionsSearch.trim() &&
              !decisionsGenre.trim() &&
              unfilteredDecisionsHasMore
        : unfilteredDecisionsHasMore,
  );
  const discoverAvailableGenres = $derived(
    digestRequested
      ? mergeGenres(...activeDigestReviewBooks.map((book) => book.genre_groups ?? []))
      : mergeGenres(
          workspaceRecommendationGenres,
          ...unfilteredDiscoverBooks.map((book) => book.genre_groups ?? []),
          ...filteredDiscoverBooks.map((book) => book.genre_groups ?? []),
        ),
  );
  const savedAvailableGenres = $derived(
    mergeGenres(...savedBooks.map((book) => book.genre_groups ?? [])),
  );
  const savedTags = $derived(collectUniqueTags(savedBooks));
  const savedAvailableIncludeTags = $derived(
    savedTags.filter(
      (tag) =>
        !savedSelectedTags.some(
          (selected) => selected.toLowerCase() === tag.toLowerCase(),
        ),
    ),
  );
  const savedAvailableExcludeTags = $derived(
    savedTags.filter(
      (tag) =>
        !savedExcludedTags.some(
          (excluded) => excluded.toLowerCase() === tag.toLowerCase(),
        ),
    ),
  );
  const candidateTagSuggestions = $derived(collectUniqueTags(allBooks));
  const decisionGenres = $derived(
    decisionFilter === "read"
      ? []
      : mergeGenres(
          workspaceDecisionGenres,
          ...workspaceDecisions.map((book) => book.genre_groups ?? []),
          ...additionalDecisionBooks.map((book) => book.genre_groups ?? []),
          ...queriedDecisionBooks.map((book) => book.genre_groups ?? []),
        ),
  );
  function genresForView(view: FilterableView) {
    if (view === "saved") return savedAvailableGenres;
    if (view === "decisions") return decisionGenres;
    return discoverAvailableGenres;
  }
  function canonicalGenreForView(view: FilterableView, rawGenre: string) {
    const target = rawGenre.trim().toLowerCase();
    return (
      genresForView(view).find((genre) => genre.toLowerCase() === target) ??
      rawGenre.trim()
    );
  }
  function resolveActiveSurfaceBook(candidateId: number): PageBook | undefined {
    if (activeView === "discover") {
      const activeList = digestRequested ? activeDigestReviewBooks : discoverViewBooks;
      return (
        activeList.find((book) => book.id === candidateId) ??
        (digestRequested
          ? undefined
          : unfilteredDiscoverBooks.find((book) => book.id === candidateId)) ??
        allBooks.find((book) => book.id === candidateId)
      );
    }
    if (activeView === "saved") {
      return (
        savedBooks.find((book) => book.id === candidateId) ??
        allBooks.find((book) => book.id === candidateId)
      );
    }
    if (activeView === "decisions") {
      return (
        decisionBooks.find((book) => book.id === candidateId) ??
        allBooks.find((book) => book.id === candidateId)
      );
    }
    return allBooks.find((book) => book.id === candidateId);
  }
  const selectedDigestCount = $derived(selectedDigestIds.size);
  const selectedShortlistCount = $derived(selectedShortlistIds.size);
  const selectedShortlistTags = $derived.by(() => {
    if (!selectedShortlistIds.size) return [] as string[];
    const selectedItems = shortlistBooks.filter((book) =>
      selectedShortlistIds.has(book.id),
    );
    return collectUniqueTags(selectedItems);
  });
  const manualCustomLists = $derived(
    customLists.filter((list) => list.list_kind !== "smart"),
  );

  // Buttons disable while their request runs, and some stay disabled or vanish
  // afterwards; either way the browser drops focus to the body.
  async function keepShortlistBulkFocus(origin: Element | null) {
    await tick();
    const lost = () =>
      document.activeElement === document.body ||
      Boolean(document.activeElement?.matches(":disabled"));
    if (activeView !== "saved" || !lost()) return;
    if (
      origin instanceof HTMLElement &&
      origin.isConnected &&
      !origin.matches(":disabled")
    ) {
      origin.focus({ preventScroll: true });
    } else {
      focusShortlistBulkToolbarFallback();
    }
  }

  function focusShortlistBulkToolbarFallback() {
    const selectAllFocusable =
      shortlistBooks.length > 0 &&
      shortlistBulkSelectAllButtonEl !== null &&
      !shortlistBulkSelectAllButtonEl.disabled
        ? shortlistBulkSelectAllButtonEl
        : null;
    (
      selectAllFocusable ??
      shortlistBulkDoneButtonEl ??
      shortlistSelectToggleButtonEl
    )?.focus({ preventScroll: true });
  }

  function reconcileShortlistSelection(): Set<number> {
    const pruned = pruneBulkSelectionToVisible(
      selectedShortlistIds,
      shortlistBooks,
    );
    if (pruned === null) return selectedShortlistIds;
    const shouldRestoreFocus =
      pruned.size === 0 &&
      typeof document !== "undefined" &&
      shortlistBulkClearButtonEl !== null &&
      document.activeElement === shortlistBulkClearButtonEl;
    selectedShortlistIds = pruned;
    if (shouldRestoreFocus) {
      focusShortlistBulkToolbarFallback();
    }
    return pruned;
  }

  $effect(() => {
    if (!shortlistBulkSnoozeTouched) {
      shortlistBulkSnoozeMonths = snoozeMonths;
    }
  });

  $effect(() => {
    if (!shortlistSelectMode || selectedShortlistIds.size === 0) return;
    reconcileShortlistSelection();
  });

  $effect(() => {
    if (
      shortlistBulkRemoveTag &&
      !selectedShortlistTags.some(
        (tag) => tag.toLowerCase() === shortlistBulkRemoveTag.toLowerCase(),
      )
    ) {
      shortlistBulkRemoveTag = "";
    }
  });

  $effect(() => {
    if (
      activeView !== "saved" &&
      (shortlistSelectMode ||
        selectedShortlistIds.size > 0 ||
        shortlistBulkUndoBanner)
    ) {
      shortlistSelectMode = false;
      selectedShortlistIds = new Set();
      shortlistBulkTagInput = "";
      shortlistBulkRemoveTag = "";
      shortlistBulkFormatValue = "";
      shortlistBulkListId = "";
      shortlistBulkError = "";
      shortlistBulkUndoBanner = null;
    }
  });

  function toggleShortlistSelectMode() {
    if (shortlistSelectMode) {
      exitShortlistSelectMode({ restoreFocus: false });
      return;
    }
    shortlistSelectMode = true;
    selectedShortlistIds = new Set();
    shortlistBulkTagInput = "";
    shortlistBulkRemoveTag = "";
    shortlistBulkFormatValue = "";
    shortlistBulkShelfLocation = "";
    shortlistBulkListId = "";
    shortlistBulkError = "";
    if (!customListsLoaded) {
      void loadCustomLists();
    }
  }

  function exitShortlistSelectMode(
    options: { restoreFocus?: boolean } = { restoreFocus: true },
  ) {
    const hadFocusInside =
      options.restoreFocus !== false &&
      typeof document !== "undefined" &&
      document.activeElement instanceof Node &&
      ((shortlistBulkBarEl !== null &&
        shortlistBulkBarEl.contains(document.activeElement)) ||
        (document.activeElement instanceof HTMLElement &&
          document.activeElement.hasAttribute("data-shortlist-select-checkbox")));
    shortlistSelectMode = false;
    selectedShortlistIds = new Set();
    shortlistBulkTagInput = "";
    shortlistBulkRemoveTag = "";
    shortlistBulkFormatValue = "";
    shortlistBulkShelfLocation = "";
    shortlistBulkListId = "";
    shortlistBulkError = "";
    if (hadFocusInside) {
      void tick().then(() => {
        shortlistSelectToggleButtonEl?.focus({ preventScroll: true });
      });
    }
  }

  function toggleShortlistBookSelection(id: number) {
    shortlistBulkError = "";
    const next = new Set(selectedShortlistIds);
    if (next.has(id)) {
      next.delete(id);
    } else {
      if (next.size >= MAX_BULK_CURATION_IDS) {
        shortlistBulkError = `You can select up to ${MAX_BULK_CURATION_IDS} books at a time.`;
        return;
      }
      next.add(id);
    }
    selectedShortlistIds = next;
  }

  function selectVisibleShortlistBooks(items: readonly PageBook[]) {
    const limited = items
      .slice(0, MAX_BULK_CURATION_IDS)
      .map((item) => item.id);
    selectedShortlistIds = new Set(limited);
    shortlistBulkError =
      items.length > MAX_BULK_CURATION_IDS
        ? `Selected the first ${MAX_BULK_CURATION_IDS} visible books (maximum per batch).`
        : "";
    announceActionSuccess(
      `${limited.length} shortlist ${limited.length === 1 ? "book" : "books"} selected.`,
    );
  }

  function clearShortlistSelection(
    options: { restoreFocus?: boolean } = { restoreFocus: true },
  ) {
    const shouldRestoreFocus =
      options.restoreFocus !== false &&
      typeof document !== "undefined" &&
      shortlistBulkClearButtonEl !== null &&
      document.activeElement === shortlistBulkClearButtonEl;
    selectedShortlistIds = new Set();
    shortlistBulkRemoveTag = "";
    shortlistBulkError = "";
    if (shouldRestoreFocus) {
      focusShortlistBulkToolbarFallback();
    }
  }

  function dismissShortlistBulkUndoBanner() {
    shortlistBulkUndoBanner = null;
  }

  async function applyShortlistBulkEdit(action: {
    addTags?: string[];
    removeTags?: string[];
    owned?: boolean;
    bookFormat?: BookFormat | null;
    shelfLocation?: string | null;
    addToListId?: number;
    addToListName?: string;
  }) {
    if (shortlistBulkPending) return;
    const ids = [...reconcileShortlistSelection()];
    if (!ids.length) {
      shortlistBulkError = "Select at least one shortlist book first.";
      return;
    }
    const addTags = action.addTags ?? [];
    const removeTags = action.removeTags ?? [];
    const hasOwned = action.owned !== undefined;
    const hasBookFormat = Object.prototype.hasOwnProperty.call(
      action,
      "bookFormat",
    );
    const hasShelfLocation = Object.prototype.hasOwnProperty.call(
      action,
      "shelfLocation",
    );
    const hasAddToList =
      typeof action.addToListId === "number" &&
      Number.isInteger(action.addToListId) &&
      action.addToListId > 0;
    if (
      !addTags.length &&
      !removeTags.length &&
      !hasOwned &&
      !hasBookFormat &&
      !hasShelfLocation &&
      !hasAddToList
    ) {
      return;
    }

    const seq = ++shortlistBulkRequestSeq;
    const origin = document.activeElement;
    shortlistBulkPending = true;
    shortlistBulkError = "";
    try {
      const response = await fetch("/api/recommendations/bulk-edit", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          ids,
          add_tags: addTags,
          remove_tags: removeTags,
          ...(hasOwned ? { owned: action.owned } : {}),
          ...(hasBookFormat ? { book_format: action.bookFormat ?? null } : {}),
          ...(hasShelfLocation
            ? { shelf_location: action.shelfLocation ?? null }
            : {}),
          ...(hasAddToList ? { add_to_list_id: action.addToListId } : {}),
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<
        BulkCandidateEditResponse
      > & { message?: string; detail?: string };
      if (seq !== shortlistBulkRequestSeq) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            "Bulk shortlist edit could not be saved.",
          ),
        );
      }

      const items = Array.isArray(payload.items) ? payload.items : [];
      const changedItems = items.filter((item) => item.changed);
      const updatedCount = Number(payload.updated ?? 0);
      const cappedCount = Number(payload.capped_count ?? 0);
      const listAddedCount = Number(payload.list_added_count ?? 0);
      const listSkippedCount = Number(payload.list_skipped_existing_count ?? 0);

      if (changedItems.length > 0) {
        const nextTags = { ...bookTagsOverrides };
        const nextOwned = { ...bookOwnedOverrides };
        const nextFormats = { ...bookFormatOverrides };
        const nextShelfOverrides = { ...bookShelfAcquisitionOverrides };
        for (const item of changedItems) {
          nextTags[item.id] = item.tags;
          nextOwned[item.id] = Boolean(item.owned);
          nextFormats[item.id] = normalizeBookFormat(item.book_format);
          if (item.shelf_location !== undefined) {
            nextShelfOverrides[item.id] = {
              ...(nextShelfOverrides[item.id] ?? {}),
              shelf_location: normalizeShelfLocation(item.shelf_location),
            };
          }
        }
        bookTagsOverrides = nextTags;
        bookOwnedOverrides = nextOwned;
        bookFormatOverrides = nextFormats;
        bookShelfAcquisitionOverrides = nextShelfOverrides;
      }

      if (listAddedCount > 0) {
        void loadCustomLists(true);
      }

      if (addTags.length > 0) shortlistBulkTagInput = "";
      if (removeTags.length > 0) shortlistBulkRemoveTag = "";
      if (hasBookFormat) shortlistBulkFormatValue = "";
      if (hasShelfLocation) shortlistBulkShelfLocation = "";
      if (hasAddToList) shortlistBulkListId = "";

      const restoreItems: BulkCandidateRestoreItem[] = changedItems.map(
        (item) => ({
          id: item.id,
          tags: item.previous_tags,
          owned: item.previous_owned,
          book_format: normalizeBookFormat(item.previous_book_format),
          ...(hasShelfLocation
            ? {
                shelf_location: normalizeShelfLocation(
                  item.previous_shelf_location,
                ),
              }
            : {}),
          ...(item.added_to_list_id !== null
            ? { remove_from_list_id: item.added_to_list_id }
            : {}),
        }),
      );

      let summaryMessage: string;
      if (hasAddToList) {
        const listLabel = action.addToListName?.trim()
          ? `“${action.addToListName.trim()}”`
          : "the selected list";
        if (listAddedCount > 0) {
          const skipSuffix =
            listSkippedCount > 0
              ? ` (${listSkippedCount} already in list)`
              : "";
          summaryMessage = `Added ${listAddedCount} ${listAddedCount === 1 ? "book" : "books"} to ${listLabel}${skipSuffix}.`;
        } else {
          summaryMessage = `All selected books are already in ${listLabel}.`;
        }
      } else if (updatedCount === 0) {
        summaryMessage = "No shortlist books needed changes.";
      } else if (addTags.length > 0) {
        summaryMessage = `Added ${addTags.length === 1 ? `tag “${addTags[0]}”` : `${addTags.length} tags`} to ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`;
      } else if (removeTags.length > 0) {
        summaryMessage = `Removed tag “${removeTags[0]}” from ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`;
      } else if (hasOwned) {
        summaryMessage = action.owned
          ? `Marked ${updatedCount} ${updatedCount === 1 ? "book" : "books"} as owned.`
          : `Marked ${updatedCount} ${updatedCount === 1 ? "book" : "books"} as not owned.`;
      } else if (hasBookFormat) {
        const fmtLabel = formatBookFormatLabel(action.bookFormat ?? null);
        summaryMessage = fmtLabel
          ? `Set format to ${fmtLabel} on ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`
          : `Cleared book format on ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`;
      } else if (hasShelfLocation) {
        summaryMessage = action.shelfLocation
          ? `Moved ${updatedCount} ${updatedCount === 1 ? "book" : "books"} to “${action.shelfLocation}”.`
          : `Cleared shelf location on ${updatedCount} ${updatedCount === 1 ? "book" : "books"}.`;
      } else {
        summaryMessage = `Updated ${updatedCount} shortlist ${updatedCount === 1 ? "book" : "books"}.`;
      }
      if (cappedCount > 0) {
        summaryMessage += ` ${cappedCount} ${cappedCount === 1 ? "book reached" : "books reached"} the personal tag limit.`;
      }

      if (restoreItems.length > 0) {
        shortlistBulkUndoBanner = {
          kind: "edit",
          message: summaryMessage,
          restoreItems,
        };
      }
      announceActionSuccess(summaryMessage);
    } catch (error) {
      if (seq !== shortlistBulkRequestSeq) return;
      const errMsg =
        error instanceof Error
          ? error.message
          : "Bulk shortlist edit could not be saved.";
      shortlistBulkError = errMsg;
      announceActionError(errMsg);
    } finally {
      if (seq === shortlistBulkRequestSeq) {
        shortlistBulkPending = false;
        void keepShortlistBulkFocus(origin);
      }
    }
  }

  function submitShortlistBulkAddTags() {
    const parsed = parseBulkTagInput(shortlistBulkTagInput);
    if (!parsed.ok) {
      shortlistBulkError = parsed.message;
      return;
    }
    void applyShortlistBulkEdit({ addTags: parsed.tags });
  }

  function submitShortlistBulkRemoveTag() {
    if (!shortlistBulkRemoveTag.trim()) {
      shortlistBulkError = "Choose a tag to remove.";
      return;
    }
    void applyShortlistBulkEdit({ removeTags: [shortlistBulkRemoveTag] });
  }

  function submitShortlistBulkFormat() {
    if (!shortlistBulkFormatValue) {
      shortlistBulkError = "Choose a book format to apply.";
      return;
    }
    const nextFormat =
      shortlistBulkFormatValue === "__clear__"
        ? null
        : shortlistBulkFormatValue;
    void applyShortlistBulkEdit({ bookFormat: nextFormat });
  }

  function submitShortlistBulkShelfLocation() {
    const parsed = parseShelfLocationPayload(shortlistBulkShelfLocation);
    if (!parsed.ok) {
      shortlistBulkError = parsed.message;
      return;
    }
    if (!parsed.value) {
      shortlistBulkError = "Enter a shelf path to move selected books.";
      return;
    }
    void applyShortlistBulkEdit({ shelfLocation: parsed.value });
  }

  function submitShortlistBulkClearShelfLocation() {
    void applyShortlistBulkEdit({ shelfLocation: null });
  }

  function handleShortlistShelfSelect(
    nextPath: string,
    mode: "branch" | "substring",
  ) {
    savedShelfLocationFilter = nextPath;
    savedShelfLocationFilterMode = mode;
  }

  function handleShortlistShelfRenamed(result: ShelfRenameResult) {
    const nextShelfOverrides = { ...bookShelfAcquisitionOverrides };
    let anyPatched = false;
    for (const book of savedBooks) {
      const rewritten = rewriteShelfLocationPrefix(
        book.shelf_location,
        result.from_path,
        result.to_path,
        result.include_descendants,
      );
      if (rewritten.ok && rewritten.matched && rewritten.value !== book.shelf_location) {
        nextShelfOverrides[book.id] = {
          ...(nextShelfOverrides[book.id] ?? {}),
          shelf_location: rewritten.value,
        };
        anyPatched = true;
      }
    }
    if (anyPatched) {
      bookShelfAcquisitionOverrides = nextShelfOverrides;
    }
    if (
      savedShelfLocationFilter.trim() &&
      savedShelfLocationFilter !== SHELF_FILTER_UNASSIGNED
    ) {
      const rewrittenFilter = rewriteShelfLocationPrefix(
        savedShelfLocationFilter,
        result.from_path,
        result.to_path,
        result.include_descendants,
      );
      if (rewrittenFilter.ok && rewrittenFilter.matched && rewrittenFilter.value) {
        savedShelfLocationFilter = rewrittenFilter.value;
      }
    }
    announceActionSuccess(
      `Renamed “${result.from_path}” to “${result.to_path}” across ${result.total_updated} ${result.total_updated === 1 ? "record" : "records"}.`,
    );
  }

  function submitShortlistBulkAddToList() {
    const listId = Number(shortlistBulkListId);
    if (!Number.isInteger(listId) || listId <= 0) {
      shortlistBulkError = "Choose a personal list first.";
      return;
    }
    const targetList = manualCustomLists.find((list) => list.id === listId);
    void applyShortlistBulkEdit({
      addToListId: listId,
      addToListName: targetList?.name,
    });
  }

  async function applyShortlistBulkFeedback(action: "maybe_later" | "restore") {
    if (shortlistBulkPending) return;
    const ids = [...reconcileShortlistSelection()];
    if (!ids.length) {
      shortlistBulkError = "Select at least one shortlist book first.";
      return;
    }
    const fallbackSnapshots = new Map<number, PageBook>();
    for (const book of shortlistBooks) {
      if (ids.includes(book.id)) {
        fallbackSnapshots.set(book.id, book);
      }
    }

    const seq = ++shortlistBulkRequestSeq;
    const origin = document.activeElement;
    shortlistBulkPending = true;
    shortlistBulkError = "";
    const deferUntil =
      action === "maybe_later"
        ? addMonthsIso(shortlistBulkSnoozeMonths)
        : undefined;
    const browserTz =
      typeof Intl !== "undefined"
        ? Intl.DateTimeFormat().resolvedOptions().timeZone
        : undefined;
    try {
      const response = await fetch("/api/recommendations/bulk-feedback", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          ids,
          action,
          ...(action === "maybe_later"
            ? {
                defer_until: deferUntil,
                defer_reason: "date",
                ...(browserTz ? { timezone: browserTz } : {}),
              }
            : {}),
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        updated?: number;
        status?: string;
        ids?: number[];
        decisions?: Array<{ id: number; decision_id: number }>;
        defer_until?: string | null;
        defer_reason?: DeferReason | null;
        positions?: Array<{ id: number; shortlist_position: number | null }>;
        message?: string;
        detail?: string;
      };
      if (seq !== shortlistBulkRequestSeq) return;
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(
            payload,
            action === "maybe_later"
              ? "Selected books could not be snoozed."
              : "Selected books could not be removed from shortlist.",
          ),
        );
      }

      const affectedIds = Array.isArray(payload.ids) ? payload.ids : ids;
      const decisions = Array.isArray(payload.decisions)
        ? payload.decisions.filter(
            (item) =>
              Number.isInteger(item?.id) &&
              item.id > 0 &&
              Number.isInteger(item?.decision_id) &&
              item.decision_id > 0,
          )
        : [];
      const positions = Array.isArray(payload.positions)
        ? payload.positions
        : undefined;

      applyActionDelta(
        {
          books: affectedIds.map((id) => {
            const prev = fallbackSnapshots.get(id);
            if (action === "maybe_later") {
              return {
                id,
                status: "maybe_later",
                defer_until: payload.defer_until ?? deferUntil ?? null,
                defer_reason: payload.defer_reason ?? "date",
                defer_return_status:
                  prev?.status === "imported" ? "imported" : "saved",
              };
            }
            return {
              id,
              status: "recommended",
              shortlist_position: null,
              defer_until: null,
              defer_reason: null,
              defer_return_status: null,
            };
          }),
          ...(positions ? { shortlistPositions: positions } : {}),
        },
        fallbackSnapshots,
      );

      selectedShortlistIds = new Set();
      shortlistBulkRemoveTag = "";

      const count = Number(payload.updated ?? affectedIds.length);
      const summaryMessage =
        action === "maybe_later"
          ? `Snoozed ${count} ${count === 1 ? "book" : "books"} for ${snoozeLengthLabel(shortlistBulkSnoozeMonths)}.`
          : `Removed ${count} ${count === 1 ? "book" : "books"} from your shortlist.`;

      if (decisions.length > 0) {
        shortlistBulkUndoBanner = {
          kind: "feedback",
          message: summaryMessage,
          decisions,
          fallbackSnapshots,
        };
      }
      announceActionSuccess(summaryMessage);
    } catch (error) {
      if (seq !== shortlistBulkRequestSeq) return;
      const errMsg =
        error instanceof Error
          ? error.message
          : "Bulk shortlist action could not be saved.";
      shortlistBulkError = errMsg;
      announceActionError(errMsg);
    } finally {
      if (seq === shortlistBulkRequestSeq) {
        shortlistBulkPending = false;
        void keepShortlistBulkFocus(origin);
      }
    }
  }

  async function undoShortlistBulkAction() {
    const banner = shortlistBulkUndoBanner;
    if (!banner || shortlistBulkUndoPending) return;
    const seq = ++shortlistBulkRequestSeq;
    const origin = document.activeElement;
    shortlistBulkUndoPending = true;
    shortlistBulkError = "";
    try {
      if (banner.kind === "edit") {
        const response = await fetch("/api/recommendations/bulk-edit", {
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
          BulkCandidateEditResponse
        > & { message?: string; detail?: string };
        if (seq !== shortlistBulkRequestSeq) return;
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(
              payload,
              "Bulk shortlist edit could not be undone.",
            ),
          );
        }
        const items = Array.isArray(payload.items) ? payload.items : [];
        if (items.length > 0) {
          const nextTags = { ...bookTagsOverrides };
          const nextOwned = { ...bookOwnedOverrides };
          const nextFormats = { ...bookFormatOverrides };
          const nextShelfOverrides = { ...bookShelfAcquisitionOverrides };
          for (const item of items) {
            nextTags[item.id] = item.tags;
            nextOwned[item.id] = Boolean(item.owned);
            nextFormats[item.id] = normalizeBookFormat(item.book_format);
            if (item.shelf_location !== undefined) {
              nextShelfOverrides[item.id] = {
                ...(nextShelfOverrides[item.id] ?? {}),
                shelf_location: normalizeShelfLocation(item.shelf_location),
              };
            }
          }
          bookTagsOverrides = nextTags;
          bookOwnedOverrides = nextOwned;
          bookFormatOverrides = nextFormats;
          bookShelfAcquisitionOverrides = nextShelfOverrides;
        }
        if (Number(payload.list_removed_count ?? 0) > 0) {
          void loadCustomLists(true);
        }
        shortlistBulkUndoBanner = null;
        announceActionSuccess("Restored previous shortlist book values.");
      } else {
        const response = await fetch("/api/recommendations/bulk-undo", {
          method: "POST",
          headers: {
            "content-type": "application/json",
            ...profileHeaders,
          },
          body: JSON.stringify({
            decisions: banner.decisions,
          }),
        });
        const payload = (await response.json().catch(() => ({}))) as {
          items?: Array<{
            id: number;
            status: string;
            shortlist_position?: number | null;
            defer_until?: string | null;
            defer_reason?: DeferReason | null;
            defer_return_status?: string | null;
          }>;
          positions?: Array<{ id: number; shortlist_position: number | null }>;
          message?: string;
          detail?: string;
        };
        if (seq !== shortlistBulkRequestSeq) return;
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(
              payload,
              "Bulk shortlist action could not be undone.",
            ),
          );
        }
        const restoredItems = Array.isArray(payload.items) ? payload.items : [];
        const positions = Array.isArray(payload.positions)
          ? payload.positions
          : undefined;
        applyActionDelta(
          {
            books: restoredItems.map((item) => ({
              id: item.id,
              status: item.status,
              ...(item.shortlist_position !== undefined
                ? { shortlist_position: item.shortlist_position }
                : {}),
              defer_until: item.defer_until ?? null,
              defer_reason: item.defer_reason ?? null,
              defer_return_status:
                item.defer_return_status === "saved" ||
                item.defer_return_status === "imported" ||
                item.defer_return_status === "recommended"
                  ? item.defer_return_status
                  : null,
            })),
            ...(positions ? { shortlistPositions: positions } : {}),
          },
          banner.fallbackSnapshots,
        );
        shortlistBulkUndoBanner = null;
        announceActionSuccess("Restored previous shortlist books and positions.");
      }
    } catch (error) {
      if (seq !== shortlistBulkRequestSeq) return;
      const errMsg =
        error instanceof Error
          ? error.message
          : "Bulk shortlist action could not be undone.";
      shortlistBulkError = errMsg;
      announceActionError(errMsg);
    } finally {
      if (seq === shortlistBulkRequestSeq) {
        shortlistBulkUndoPending = false;
        void keepShortlistBulkFocus(origin);
      }
    }
  }
  const selectedDigestEntries = $derived.by(() => {
    if (!selectedDigestIds.size) return [] as Array<{ id: number; runId: string }>;
    const activeList = digestRequested ? activeDigestReviewBooks : discoverViewBooks;
    const activeById = new Map(activeList.map((book) => [book.id, book]));
    const fallbackById = new Map(allBooks.map((book) => [book.id, book]));
    return [...selectedDigestIds].map((id) => {
      const book = activeById.get(id) ?? fallbackById.get(id);
      const runId =
        book?.status === "recommended"
          ? (book.recommendation_run_id?.trim() ?? "")
          : "";
      return { id, runId: runId.length >= 8 ? runId : "" };
    });
  });
  const defaultSourceEnabled = $derived(
    defaultSourceEnabledOverride ?? Boolean(workspaceProfile.default_source_enabled),
  );
  const librarrUrl = $derived(librarrUrlOverride ?? workspaceProfile.librar_url);
  const librarrConnected = $derived(
    librarrConnectedOverride ?? Boolean(workspaceProfile.librar_connected),
  );
  const configuredLibrarrMediaType = $derived(
    librarrMediaTypeOverride ?? workspaceProfile.librarr_media_type,
  );
  const externalLinkTemplates = $derived(
    workspaceProfile.external_link_templates ?? [],
  );
  const savedFilterPresets = $derived<SavedFilterPreset[]>(
    normalizeSavedFilterPresets(workspaceProfile.saved_filter_presets ?? []),
  );
  function currentPresetFiltersForView(
    targetView: "discover" | "saved",
  ): SavedFilterPresetFilters {
    if (targetView === "saved") {
      return {
        q: savedSearch.trim(),
        genre: savedGenres[0] ?? "",
        genres: [...savedGenres],
        exclude_genres: [...savedExcludedGenres],
        published_after: savedPublishedAfter,
        published_before: savedPublishedBefore,
        length: savedLength,
        series_mode: savedSeriesMode,
        author_familiarity: savedAuthorFamiliarity,
        release_status: savedReleaseStatus,
        source_id: null,
        sort: shortlistSort,
        tag: savedSelectedTags[0] ?? "",
        tags: [...savedSelectedTags],
        exclude_tags: [...savedExcludedTags],
        owned_only: savedOwnedOnly,
        book_format: savedBookFormat,
        ...(savedChallengeFilter
          ? { challenge_filter: savedChallengeFilter }
          : {}),
        award: savedAward.trim(),
        honor_level: savedHonorLevel,
        search_mode: savedSearchMode,
      };
    }
    return {
      q: discoverSearch.trim(),
      genre: discoverGenres[0] ?? "",
      genres: [...discoverGenres],
      exclude_genres: [...discoverExcludedGenres],
      published_after: discoverPublishedAfter,
      published_before: discoverPublishedBefore,
      length: discoverLength,
      series_mode: discoverSeriesMode,
      author_familiarity: discoverAuthorFamiliarity,
      release_status: discoverReleaseStatus,
      source_id: effectiveDiscoverSourceId,
      sort: discoverSort !== "score" ? discoverSort : null,
      tag: "",
      tags: [],
      exclude_tags: [],
      owned_only: false,
      book_format: "",
      award: discoverAward.trim(),
      honor_level: discoverHonorLevel,
      search_mode: discoverSearchMode,
    };
  }
  function applySavedFilterPreset(preset: SavedFilterPreset) {
    recommendationsImmediate = false;
    const f = preset.filters;
    const nextSearchMode = readSearchMode(f.search_mode);
    if (preset.view === "saved") {
      savedSearch = f.q;
      savedSearchMode = nextSearchMode;
      if (nextSearchMode === "literal") {
        savedSemanticMeta = null;
        savedSemanticError = "";
      }
      const presetGenres = normalizeIncludeGenres(
        Array.isArray(f.genres) ? f.genres : f.genre ? [f.genre] : [],
      );
      const presetIncludedGenreKeys = new Set(
        presetGenres.map((item) => item.toLowerCase()),
      );
      savedGenres = presetGenres;
      savedExcludedGenres = f.exclude_genres.filter(
        (item) => !presetIncludedGenreKeys.has(item.toLowerCase()),
      );
      savedPublishedAfterInput =
        f.published_after !== null ? String(f.published_after) : "";
      savedPublishedBeforeInput =
        f.published_before !== null ? String(f.published_before) : "";
      savedLength = normalizeBookLength(f.length);
      savedSeriesMode = readSeriesMode(f.series_mode);
      savedAuthorFamiliarity = readAuthorFamiliarity(f.author_familiarity);
      savedReleaseStatus = readReleaseStatus(f.release_status);
      savedAward = (f.award ?? "").trim().slice(0, MAX_AWARD_NAME_LENGTH);
      savedHonorLevel = normalizeHonorLevelFilter(f.honor_level);
      const presetTagFilters = normalizePersonalTagFilterLists(
        f.tags ?? (f.tag ? [f.tag] : []),
        f.exclude_tags,
      );
      savedSelectedTags = presetTagFilters.tags;
      savedExcludedTags = presetTagFilters.excludeTags;
      savedOwnedOnly = Boolean(f.owned_only);
      savedBookFormat = normalizeBookFormatFilter(f.book_format);
      savedChallengeFilter = normalizeShortlistChallengeFilter(
        f.challenge_filter,
      );
      shortlistSort = normalizeShortlistSort(f.sort);
      syncViewFilterUrl("saved", {
        searchQuery: f.q,
        searchMode: nextSearchMode,
        genres: savedGenres,
        excludeGenres: savedExcludedGenres,
        publishedAfter: f.published_after,
        publishedBefore: f.published_before,
        length: savedLength,
        seriesMode: f.series_mode,
        authorFamiliarity: savedAuthorFamiliarity,
        releaseStatus: savedReleaseStatus,
        award: savedAward,
        honorLevel: savedHonorLevel,
        tag: savedSelectedTags[0] ?? "",
        tags: savedSelectedTags,
        excludeTags: savedExcludedTags,
        ownedOnly: savedOwnedOnly,
        bookFormat: savedBookFormat,
        challengeFilter: savedChallengeFilter,
        shortlistSort: normalizeShortlistSort(f.sort),
      });
      notifications.announceSuccess(`Applied "${preset.name}" view.`);
      return;
    }
    // Discover preset: assign saved source_id directly so the source notice effect classifies paused/missing feeds
    if (f.source_id === null) {
      discoverSourceNotice = null;
    }
    similarToRead = null;
    similarToCandidate = null;
    similarToList = null;
    similarToReads = [];
    similarToCandidates = [];
    notSimilarToReads = [];
    notSimilarToCandidates = [];
    discoverSimilarAnchor = null;
    similarAddPickerOpen = false;
    discoverSearch = f.q;
    discoverSearchMode = nextSearchMode;
    if (nextSearchMode === "literal") {
      discoverSemanticSearch = null;
    }
    const presetGenres = normalizeIncludeGenres(
      Array.isArray(f.genres) ? f.genres : f.genre ? [f.genre] : [],
    );
    const presetIncludedGenreKeys = new Set(
      presetGenres.map((item) => item.toLowerCase()),
    );
    discoverGenres = presetGenres;
    discoverExcludedGenres = f.exclude_genres.filter(
      (item) => !presetIncludedGenreKeys.has(item.toLowerCase()),
    );
    discoverPublishedAfterInput =
      f.published_after !== null ? String(f.published_after) : "";
    discoverPublishedBeforeInput =
      f.published_before !== null ? String(f.published_before) : "";
    discoverLength = normalizeBookLength(f.length);
    discoverSeriesMode = readSeriesMode(f.series_mode);
    discoverAuthorFamiliarity = readAuthorFamiliarity(f.author_familiarity);
    discoverReleaseStatus = readReleaseStatus(f.release_status);
    discoverAward = (f.award ?? "").trim().slice(0, MAX_AWARD_NAME_LENGTH);
    discoverHonorLevel = normalizeHonorLevelFilter(f.honor_level);
    discoverSort = normalizeDiscoverSort(f.sort);
    discoverSourceId = f.source_id;
    if (
      discoverRunRetryMode === "filtered" ||
      discoverRunRetryMode === "filtered-pagination"
    ) {
      filteredDiscoverLoadedKey = "";
      discoverRunRetryMode = "none";
      discoverLoadError = "";
    } else if (
      discoverRunRetryMode !== "initial" &&
      discoverRunRetryMode !== "refresh"
    ) {
      discoverLoadError = "";
    }
    syncViewFilterUrl("discover", {
      searchQuery: f.q,
      searchMode: nextSearchMode,
      genres: discoverGenres,
      excludeGenres: discoverExcludedGenres,
      publishedAfter: f.published_after,
      publishedBefore: f.published_before,
      length: discoverLength,
      seriesMode: f.series_mode,
      authorFamiliarity: discoverAuthorFamiliarity,
      releaseStatus: discoverReleaseStatus,
      award: discoverAward,
      honorLevel: discoverHonorLevel,
      discoverSort,
      discoverSourceId: f.source_id,
    });
    notifications.announceSuccess(`Applied "${preset.name}" view.`);
  }
  const hasMoreDiscoverBooks = $derived(
    activeView === "discover" &&
      !digestVisible &&
      (discoverViewVisibleBooks.length < discoverViewBooks.length ||
        effectiveDiscoverHasMore),
  );
  const activeSourceCount = $derived(
    workspaceSources.filter(sourceEnabled).length + (defaultSourceEnabled ? 1 : 0),
  );
  const formState = $derived((form ?? null) as FormState);
  const formIsError = $derived(Boolean(transientNotice?.error));
  const formIsPending = $derived(
    Boolean(transientNotice?.pending && !transientNotice?.error),
  );

  function onNotificationFocusOut(event: FocusEvent) {
    const container = event.currentTarget as HTMLElement;
    if (event.relatedTarget instanceof Node && container.contains(event.relatedTarget)) return;
    notifications.setFocusInside(false);
  }

  $effect(() => {
    notifications.setProfile(data.user?.profile_id);
    notifications.applyForm(form as FormState);
  });

  function resetDiscoverFilters() {
    if (discoverFilterDebounceTimer) {
      clearTimeout(discoverFilterDebounceTimer);
      discoverFilterDebounceTimer = null;
    }
    discoverSession.abortFiltered();
    discoverSearch = "";
    discoverGenres = [];
    discoverLength = "";
    discoverExcludedGenres = [];
    discoverPublishedAfterInput = "";
    discoverPublishedBeforeInput = "";
    discoverSeriesMode = "all";
    discoverAuthorFamiliarity = "all";
    discoverReleaseStatus = "all";
    discoverAward = "";
    discoverHonorLevel = "";
    discoverTranslatedOnly = false;
    discoverOriginalLanguage = "";
    discoverCountry = "";
    discoverCountryFamiliarity = "all";
    discoverSettingPlace = "";
    discoverSettingPeriod = "";
    discoverMoods = [];
    discoverPace = "";
    discoverMoodStrictness = DEFAULT_MOOD_STRICTNESS;
    discoverSort = "score";
    discoverSourceId = null;
    similarToRead = null;
    similarToCandidate = null;
    similarToList = null;
    similarToReads = [];
    similarToCandidates = [];
    notSimilarToReads = [];
    notSimilarToCandidates = [];
    discoverSimilarAnchor = null;
    similarAddPickerOpen = false;
    filteredDiscoverPending = false;
    filteredDiscoverBooks = [];
    filteredDiscoverOffset = 0;
    filteredDiscoverHasMore = false;
    filteredDiscoverLoadedKey = "";
    filteredDiscoverCommitted = false;
    discoverLoading = false;
    const currentRetryMode = untrack(() => discoverRunRetryMode);
    if (
      currentRetryMode === "none" ||
      currentRetryMode === "filtered" ||
      currentRetryMode === "filtered-pagination"
    ) {
      discoverLoadError = "";
      discoverRunRetryMode = "none";
    }
    discoverVisibleCount = DISCOVER_PAGE_SIZE;
  }

  function shortlistFilterAvailable(id: ShortlistFilterId): boolean {
    if (activeShortlistFilters.includes(id)) return true;
    if (id === "exclude_genre") return genresForView("saved").length > 0;
    if (id === "tags") return savedTags.length > 0;
    if (id === "setting") {
      return savedSettingPlaceOptions.length > 0 || savedSettingPeriodOptions.length > 0;
    }
    if (id === "challenge") {
      return (
        activeReadingChallenges.length > 0 ||
        savedBooks.some((book) => (book.challenge_prompts?.length ?? 0) > 0)
      );
    }
    return id !== "missing" || savedBooks.length > 0;
  }

  function shortlistFilterShown(id: ShortlistFilterId): boolean {
    return (
      activeShortlistFilters.includes(id) ||
      (shortlistFilterAvailable(id) &&
        (pinnedShortlistFilters.includes(id) || usedShortlistFilters.includes(id)))
    );
  }

  function toggleShortlistFilter(id: ShortlistFilterId) {
    if (shortlistFilterShown(id)) {
      // A hidden filter must not keep narrowing the list.
      clearShortlistFilter(id);
      usedShortlistFilters = usedShortlistFilters.filter((used) => used !== id);
      pinnedShortlistFilters = pinnedShortlistFilters.filter((pinned) => pinned !== id);
    } else {
      pinnedShortlistFilters = [...pinnedShortlistFilters, id];
    }
    saveShortlistFilters(pinnedShortlistFilters, readingSpeedProfileId);
  }

  function clearShortlistFilter(id: ShortlistFilterId) {
    if (!activeShortlistFilters.includes(id)) return;
    const clear: Record<ShortlistFilterId, () => void> = {
      exclude_genre: () => (savedExcludedGenres = []),
      tags: () => {
        savedSelectedTags = [];
        savedExcludedTags = [];
      },
      year: () => {
        savedPublishedAfterInput = "";
        savedPublishedBeforeInput = "";
      },
      series: () => (savedSeriesMode = "all"),
      author: () => (savedAuthorFamiliarity = "all"),
      release: () => (savedReleaseStatus = "all"),
      awards: () => {
        savedAward = "";
        savedHonorLevel = "";
      },
      origin: () => {
        savedTranslatedOnly = false;
        savedOriginalLanguage = "";
        savedCountry = "";
        savedCountryFamiliarity = "all";
      },
      setting: () => {
        savedSettingPlace = "";
        savedSettingPeriod = "";
      },
      pace: () => (savedPace = ""),
      moods: () => (savedMoods = []),
      waiting: () => (savedAgeBucket = ""),
      finish: () => (savedTimeBudget = ""),
      format: () => (savedBookFormat = ""),
      availability: () => {
        savedOwnedOnly = false;
        savedOnLoanOnly = false;
        savedOnHoldOnly = false;
      },
      challenge: () => (savedChallengeFilter = ""),
      shelf: () => {
        savedShelfLocationFilter = "";
        savedInventoryStatusFilter = "all";
        savedCopyConditionFilter = "";
      },
      acquired: () => (savedAcquisitionSourceFilter = ""),
      recommended: () => (savedRecommendedByFilter = ""),
      missing: () => (savedMissingMetadata = ""),
    };
    recommendationsImmediate = false;
    clear[id]();
    syncViewFilterUrl("saved");
  }

  function clearFiltersForView(view: FilterableView) {
    if (view === "saved") {
      const hadSavedUrlFilters =
        Boolean(savedSearch.trim()) ||
        savedGenres.length > 0 ||
        savedExcludedGenres.length > 0 ||
        Boolean(savedPublishedAfterInput || savedPublishedBeforeInput) ||
        savedSeriesMode !== "all" ||
        savedAuthorFamiliarity !== "all" ||
        savedReleaseStatus !== "all" ||
        Boolean(savedAward.trim()) ||
        savedHonorLevel !== "" ||
        savedSelectedTags.length > 0 ||
        savedExcludedTags.length > 0 ||
        savedOwnedOnly ||
        savedBookFormat !== "" ||
        savedChallengeFilter !== "" ||
        savedOnLoanOnly ||
        savedOnHoldOnly ||
        savedMoods.length > 0 ||
        savedPace !== "" ||
        savedMoodStrictness !== DEFAULT_MOOD_STRICTNESS ||
        savedLength !== "" ||
        savedTranslatedOnly ||
        savedOriginalLanguage !== "" ||
        savedCountry !== "" ||
        savedCountryFamiliarity !== "all" ||
        savedSettingPlace !== "" ||
        savedSettingPeriod !== "";
      savedSearch = "";
      savedGenres = [];
      savedLength = "";
      savedExcludedGenres = [];
      savedPublishedAfterInput = "";
      savedPublishedBeforeInput = "";
      savedSeriesMode = "all";
      savedAuthorFamiliarity = "all";
      savedReleaseStatus = "all";
      savedAward = "";
      savedHonorLevel = "";
      savedSelectedTags = [];
      savedExcludedTags = [];
      savedOwnedOnly = false;
      savedBookFormat = "";
      savedChallengeFilter = "";
      savedOnLoanOnly = false;
      savedOnHoldOnly = false;
      savedMoods = [];
      savedPace = "";
      savedMoodStrictness = DEFAULT_MOOD_STRICTNESS;
      savedShelfLocationFilter = "";
      savedInventoryStatusFilter = "all";
      savedCopyConditionFilter = "";
      savedAcquisitionSourceFilter = "";
      savedRecommendedByFilter = "";
      savedAgeBucket = "";
      savedTimeBudget = "";
      savedTranslatedOnly = false;
      savedOriginalLanguage = "";
      savedCountry = "";
      savedCountryFamiliarity = "all";
      savedMissingMetadata = "";
      savedSettingPlace = "";
      savedSettingPeriod = "";
      usedShortlistFilters = [];
      if (hadSavedUrlFilters) {
        syncViewFilterUrl("saved", {
          searchQuery: "",
          genres: [],
          excludeGenres: [],
          publishedAfter: null,
          publishedBefore: null,
          releaseStatus: "all",
          award: "",
          honorLevel: "",
          seriesMode: "all",
          authorFamiliarity: "all",
          length: "",
          tag: "",
          ownedOnly: false,
          bookFormat: "",
          challengeFilter: "",
          onLoanOnly: false,
          onHoldOnly: false,
          moods: [],
          pace: "",
          moodStrictness: DEFAULT_MOOD_STRICTNESS,
          country: "",
          countryFamiliarity: "all",
        });
      }
      return;
    }
    if (view === "decisions") {
      decisionsSearch = "";
      decisionsGenre = "";
      dnfRevisitLaterOnly = false;
      if (decisionFilter !== "read") {
        decisionsLoadError = "";
      }
      return;
    }
    const hadSearch = Boolean(discoverSearch.trim());
    const hadGenre = discoverGenres.length > 0;
    discoverSearch = "";
    discoverGenres = [];
    const hadWorld =
      discoverTranslatedOnly ||
      discoverOriginalLanguage !== "" ||
      discoverCountry !== "" ||
      discoverCountryFamiliarity !== "all" ||
      discoverSettingPlace !== "" ||
      discoverSettingPeriod !== "";
    discoverTranslatedOnly = false;
    discoverOriginalLanguage = "";
    discoverCountry = "";
    discoverCountryFamiliarity = "all";
    discoverSettingPlace = "";
    discoverSettingPeriod = "";
    const hadMoods = discoverMoods.length > 0;
    const hadPace = discoverPace !== "";
    const hadMoodStrictness =
      discoverMoodStrictness !== DEFAULT_MOOD_STRICTNESS;
    discoverMoods = [];
    discoverPace = "";
    discoverMoodStrictness = DEFAULT_MOOD_STRICTNESS;
    const hadLength = discoverLength !== "";
    discoverLength = "";
    const hadExcluded = discoverExcludedGenres.length > 0;
    const hadYears = Boolean(
      discoverPublishedAfterInput || discoverPublishedBeforeInput,
    );
    const hadSeriesMode = discoverSeriesMode !== "all";
    const hadAuthorFamiliarity = discoverAuthorFamiliarity !== "all";
    const hadReleaseStatus = discoverReleaseStatus !== "all";
    const hadAward = Boolean(discoverAward.trim());
    const hadHonorLevel = discoverHonorLevel !== "";
    if (hadExcluded) {
      discoverExcludedGenres = [];
    }
    if (hadYears) {
      discoverPublishedAfterInput = "";
      discoverPublishedBeforeInput = "";
    }
    if (hadSeriesMode) {
      discoverSeriesMode = "all";
    }
    if (hadAuthorFamiliarity) {
      discoverAuthorFamiliarity = "all";
    }
    if (hadReleaseStatus) {
      discoverReleaseStatus = "all";
    }
    if (hadAward) {
      discoverAward = "";
    }
    if (hadHonorLevel) {
      discoverHonorLevel = "";
    }
    discoverLoadError = "";
    if (discoverSourceId !== null) {
      selectDiscoverSource(null);
    }
    if (hasAnySimilarSeeds(activeSimilarSeeds)) {
      selectDiscoverSimilar(null);
    }
    if (
      hadSearch ||
      hadGenre ||
      hadExcluded ||
      hadYears ||
      hadSeriesMode ||
      hadAuthorFamiliarity ||
      hadReleaseStatus ||
      hadAward ||
      hadHonorLevel ||
      hadLength ||
      hadWorld ||
      hadMoods ||
      hadPace ||
      hadMoodStrictness
    ) {
      syncViewFilterUrl("discover", {
        searchQuery: "",
        genres: [],
        excludeGenres: [],
        publishedAfter: null,
        publishedBefore: null,
        releaseStatus: "all",
        award: "",
        honorLevel: "",
        seriesMode: "all",
        authorFamiliarity: "all",
        length: "",
        moods: [],
        pace: "",
        moodStrictness: DEFAULT_MOOD_STRICTNESS,
        country: "",
        countryFamiliarity: "all",
      });
    }
  }

  function collectCommittedShortlistIds() {
    return collectShortlistBookIds([
      workspaceDiscoverBooks,
      workspaceShortlistBooks,
      workspaceDecisions,
      workspaceDigestBooks ?? [],
      additionalDiscoverBooks,
      filteredDiscoverBooks,
      additionalDecisionBooks,
      queriedDecisionBooks,
      [...detachedBooks.values()],
    ]);
  }

  function fallbackHydrationErrorMessage(target: HydrationTarget): string {
    if (target === "saved") return "Your shortlist could not be loaded.";
    if (target === "decisions") return "Past decisions could not be loaded.";
    if (target === "settings") return "Recent reads could not be loaded.";
    return "Recommendations could not be loaded.";
  }

  function startOverviewSliceHydration(
    target: HydrationTarget,
    filterHint?: DecisionFilter,
  ): () => void {
    sliceHydrationAbortController?.abort();
    const controller = new AbortController();
    sliceHydrationAbortController = controller;
    const generation = ++sliceHydrationGeneration;
    const capturedProfileId = data.user?.profile_id ?? "";
    const headers = { "x-bookward-profile": capturedProfileId };
    const committedShortlistAtStart = untrack(() => collectCommittedShortlistIds());
    const hadOptimisticOverridesAtStart = untrack(
      () => Object.keys(bookStatusOverrides).length > 0,
    );
    const hydrationSeq =
      target === "discover" || target === "saved" || target === "decisions"
        ? untrack(() => discoverSession.beginReload())
        : null;

    const params = new URLSearchParams({ view: target });
    if (target === "decisions" && filterHint) {
      params.set("filter", filterHint);
    }

    void fetch(`/api/overview?${params.toString()}`, {
      headers,
      signal: controller.signal,
    })
      .then(async (response) => {
        if (
          controller.signal.aborted ||
          generation !== sliceHydrationGeneration ||
          (data.user?.profile_id ?? "") !== capturedProfileId
        ) {
          return;
        }
        const payload = (await response.json().catch((error: unknown) => {
          if (controller.signal.aborted) throw error;
          return {};
        })) as Partial<MappedOverviewSlicePayload> & {
          message?: unknown;
          detail?: unknown;
        };
        if (
          controller.signal.aborted ||
          generation !== sliceHydrationGeneration ||
          (data.user?.profile_id ?? "") !== capturedProfileId
        ) {
          return;
        }
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(payload, fallbackHydrationErrorMessage(target)),
          );
        }

        if (typeof payload.readCount === "number") {
          workspaceReadCount = payload.readCount;
        }
        if (typeof payload.priorDecisionCount === "number") {
          workspacePriorDecisionCount = payload.priorDecisionCount;
        }
        if (payload.preparation) {
          workspacePreparation = payload.preparation;
        }
        if (payload.overviewJobs) {
          trackPassiveOverviewJobs(payload.overviewJobs);
        }

        if (target === "discover") {
          const nextRunId = (payload.recommendation_run_id ?? "").trim();
          const split = splitOverviewBooks(payload.books ?? []);
          workspaceDiscoverBooks = split.discoverBooks;
          activeRunBooksSnapshot = split.discoverBooks;
          if (Array.isArray(workspaceDigestBooks)) {
            workspaceDigestBooks = overlayDigestRunIds(
              workspaceDigestBooks,
              split.discoverBooks,
            );
          }
          additionalDiscoverBooks = [];
          discoverSeedRunId =
            payload.recommendation_run_id?.trim() ||
            split.discoverBooks
              .find(
                (book) =>
                  book.status === "recommended" && book.recommendation_run_id,
              )
              ?.recommendation_run_id?.trim() ||
            "";
          unfilteredDiscoverOffset = split.discoverBooks.filter(
            (book) => book.status === "recommended",
          ).length;
          unfilteredDiscoverHasMore = Boolean(payload.recommendations_has_more);
          workspaceRecommendationGenres = payload.recommendation_genres ?? [];
          activeRunIdOverride = nextRunId || null;
          discoverSessionInitializedOverride = true;
          discoverSession.notifyFreshServerRun();
          if (hydrationSeq !== null) {
            discoverSession.reapplyCommittedDeltasAfter(hydrationSeq);
          }
          hydratedSlices = { ...hydratedSlices, discover: true };
          recommendationsImmediate = true;
        } else if (target === "saved") {
          const split = splitOverviewBooks(payload.books ?? []);
          workspaceShortlistBooks = split.shortlistBooks;
          const shortlistIds = new Set(split.shortlistBooks.map((book) => book.id));
          if (detachedBooks.size > 0) {
            const nextDetached = new Map(detachedBooks);
            for (const id of shortlistIds) {
              nextDetached.delete(id);
            }
            detachedBooks = nextDetached;
          }
          if (hydrationSeq !== null) {
            discoverSession.reapplyCommittedDeltasAfter(hydrationSeq);
          }
          const postReapplyShortlistCount = workspaceShortlistBooks.filter(
            (book) => book.status === "saved" || book.status === "imported",
          ).length;
          const netShortlistDelta =
            postReapplyShortlistCount - split.shortlistBooks.length;
          workspaceShortlistCount =
            typeof payload.shortlistCount === "number"
              ? Math.max(0, payload.shortlistCount + netShortlistDelta)
              : postReapplyShortlistCount;
          baselineShortlistIds = collectCommittedShortlistIds();
          hydratedSlices = { ...hydratedSlices, saved: true };
          recommendationsImmediate = true;
        } else if (target === "decisions") {
          const nextDecisions = payload.decisions ?? [];
          workspaceDecisions = nextDecisions;
          additionalDecisionBooks = [];
          unfilteredDecisionOffset = nextDecisions.length;
          decisionsHasMoreOverride = Boolean(payload.decisions_has_more);
          workspaceDecisionGenres = payload.decision_genres ?? [];
          if (hydrationSeq !== null) {
            discoverSession.reapplyCommittedDeltasAfter(hydrationSeq);
          }
          decisionsLoadError = "";
          hydratedSlices = { ...hydratedSlices, decisions: true };
          recommendationsImmediate = true;
        } else if (target === "settings") {
          workspaceHistory = payload.history ?? [];
          hydratedSlices = { ...hydratedSlices, history: true };
        }

        if (
          target !== "saved" &&
          !hydratedSlices.saved &&
          typeof payload.shortlistCount === "number" &&
          !hadOptimisticOverridesAtStart &&
          Object.keys(bookStatusOverrides).length === 0
        ) {
          const currentCommitted = collectCommittedShortlistIds();
          const sameCommitted =
            currentCommitted.size === committedShortlistAtStart.size &&
            [...currentCommitted].every((id) => committedShortlistAtStart.has(id));
          if (sameCommitted) {
            workspaceShortlistCount = payload.shortlistCount;
            baselineShortlistIds = currentCommitted;
          }
        }
        if (pendingSliceRetryFocus?.target === target) {
          const retryFocus = pendingSliceRetryFocus;
          pendingSliceRetryFocus = null;
          const matchesActiveView =
            target === "settings"
              ? activeView === "settings"
              : activeView === target;
          if (matchesActiveView) {
            void tick().then(() => {
              reconcileRetryFocusAfterUpdate({
                context: retryFocus.context,
                outcome: "ready",
                retryTargets: `[data-slice-retry="${target}"]`,
                recoveryTargets: resolveSliceHydrationRecoveryTargets(target),
              });
            });
          }
        }
      })
      .catch((error: unknown) => {
        if (
          controller.signal.aborted ||
          generation !== sliceHydrationGeneration ||
          (data.user?.profile_id ?? "") !== capturedProfileId
        ) {
          return;
        }
        const message = clientFetchErrorMessage(
          error,
          fallbackHydrationErrorMessage(target),
        );
        sliceHydrationErrors = {
          ...sliceHydrationErrors,
          [target]: message,
        };
        if (pendingSliceRetryFocus?.target === target) {
          const retryFocus = pendingSliceRetryFocus;
          pendingSliceRetryFocus = null;
          const matchesActiveView =
            target === "settings"
              ? activeView === "settings"
              : activeView === target;
          if (matchesActiveView) {
            void tick().then(() => {
              reconcileRetryFocusAfterUpdate({
                context: retryFocus.context,
                outcome: "error",
                retryTargets: `[data-slice-retry="${target}"]`,
                recoveryTargets: resolveSliceHydrationRecoveryTargets(target),
              });
            });
          }
        }
      })
      .finally(() => {
        if (sliceHydrationAbortController === controller) {
          sliceHydrationAbortController = null;
        }
      });

    return () => {
      controller.abort();
      if (sliceHydrationAbortController === controller) {
        sliceHydrationAbortController = null;
      }
    };
  }

  function resolveSliceHydrationRecoveryTargets(
    target: HydrationTarget,
  ): FocusTarget[] {
    if (target === "settings") {
      return [
        'section[aria-label="Recent reads"] [role="radio"][tabindex="0"]',
        'section[aria-label="Recent reads"] [data-remove-read-trigger]',
        "#recent-reads-view-history",
        "[data-view-heading]",
      ];
    }
    return [
      ...resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
      '[data-view="recommendations"] button:not(:disabled)',
      "[data-view-heading]",
    ];
  }

  function retrySliceHydration(target: HydrationTarget) {
    pendingSliceRetryFocus = {
      target,
      context: captureRetryFocusContext(),
    };
    sliceHydrationErrors = {
      ...sliceHydrationErrors,
      [target]: "",
    };
    sliceHydrationRetrySeq += 1;
  }

  async function reloadActiveWorkspace(
    options: { preserveReadingHistory?: boolean } = {},
  ) {
    if (activeReloadSeq === null) {
      activeReloadSeq = discoverSession.beginReload();
    }
    sliceHydrationGeneration += 1;
    sliceHydrationAbortController?.abort();
    sliceHydrationAbortController = null;
    discoverSession.abortFiltered();
    decisionQueryAbortController?.abort();
    decisionQueryAbortController = null;
    if (!options.preserveReadingHistory) {
      resetReadingHistory();
    } else {
      invalidateImportedDnfItems();
    }

    if (typeof window === "undefined") {
      await refreshAll();
      return;
    }

    const currentLocation = new URL(window.location.href);
    const preserveDigestPeriod =
      digestMode &&
      Boolean(currentLocation.searchParams.get("digest_period")?.trim()) &&
      data.digestReview.requested;
    const targetUrl = buildActiveWorkspaceReloadUrl({
      baseUrl: currentLocation,
      activeView,
      decisionFilter,
      digestMode,
      discoverSourceId,
      similarToRead,
      similarToCandidate,
      similarToList,
      similarToReads,
      similarToCandidates,
      notSimilarToReads,
      notSimilarToCandidates,
      searchQuery: activeView === "saved" ? savedSearch : discoverSearch,
      genres: activeView === "saved" ? savedGenres : discoverGenres,
      discoverSort: activeView === "discover" ? discoverSort : "score",
      shortlistSort,
      excludeGenres:
        activeView === "saved" ? savedExcludedGenres : discoverExcludedGenres,
      publishedAfter:
        activeView === "saved" ? savedPublishedAfter : discoverPublishedAfter,
      publishedBefore:
        activeView === "saved" ? savedPublishedBefore : discoverPublishedBefore,
      releaseStatus:
        activeView === "saved" ? savedReleaseStatus : discoverReleaseStatus,
      award: activeView === "saved" ? savedAward : discoverAward,
      honorLevel:
        activeView === "saved" ? savedHonorLevel : discoverHonorLevel,
      seriesMode: activeView === "saved" ? savedSeriesMode : discoverSeriesMode,
      authorFamiliarity:
        activeView === "saved"
          ? savedAuthorFamiliarity
          : discoverAuthorFamiliarity,
      length: activeView === "saved" ? savedLength : discoverLength,
      tag: activeView === "saved" ? (savedSelectedTags[0] ?? "") : "",
      tags: activeView === "saved" ? savedSelectedTags : [],
      excludeTags: activeView === "saved" ? savedExcludedTags : [],
      ownedOnly: activeView === "saved" ? savedOwnedOnly : false,
      bookFormat: activeView === "saved" ? savedBookFormat : "",
      challengeFilter: activeView === "saved" ? savedChallengeFilter : "",
      onLoanOnly: activeView === "saved" ? savedOnLoanOnly : false,
      onHoldOnly: activeView === "saved" ? savedOnHoldOnly : false,
      moods: activeView === "saved" ? savedMoods : discoverMoods,
      pace: activeView === "saved" ? savedPace : discoverPace,
      moodStrictness:
        activeView === "saved" ? savedMoodStrictness : discoverMoodStrictness,
      translatedOnly:
        activeView === "saved" ? savedTranslatedOnly : discoverTranslatedOnly,
      originalLanguage:
        activeView === "saved" ? savedOriginalLanguage : discoverOriginalLanguage,
      country: activeView === "saved" ? savedCountry : discoverCountry,
      countryFamiliarity:
        activeView === "saved"
          ? savedCountryFamiliarity
          : discoverCountryFamiliarity,
      settingPlace:
        activeView === "saved" ? savedSettingPlace : discoverSettingPlace,
      settingPeriod:
        activeView === "saved" ? savedSettingPeriod : discoverSettingPeriod,
      preserveDigestPeriod,
    });
    if (
      shouldNavigateForWorkspaceReload({
        routedUrl: page.url,
        shallowUrl: page.shallow?.url ?? null,
        targetUrl,
      })
    ) {
      await goto(targetUrl, {
        replace: true,
        refreshAll: true,
        reset: false,
      });
      return;
    }
    await refreshAll();
  }

  function resetClientPagination(
    options: { retainFilteredDiscover?: boolean } = {},
  ) {
    discoverSession.abortFiltered();
    decisionQueryAbortController?.abort();
    decisionQueryAbortController = null;
    if (savedSemanticDebounceTimer) {
      clearTimeout(savedSemanticDebounceTimer);
      savedSemanticDebounceTimer = null;
    }
    savedSemanticAbortController?.abort();
    savedSemanticAbortController = null;
    const activeUndoIds = collectActiveUndoBookIds();
    const prevUndoCandidateSlices =
      activeUndoIds.size > 0
        ? [
            workspaceShortlistBooks,
            workspaceDiscoverBooks,
            workspaceDecisions,
            workspaceDigestBooks ?? [],
            additionalDiscoverBooks,
            filteredDiscoverBooks,
            additionalDecisionBooks,
            queriedDecisionBooks,
            [...detachedBooks.values()],
          ]
        : [];
    additionalDiscoverBooks = [];
    unfilteredDiscoverOffset = workspaceDiscoverBooks.filter(
      (book) => book.status === "recommended",
    ).length;
    unfilteredDiscoverHasMore = hydratedSlices.discover
      ? Boolean(data.recommendations_has_more)
      : false;
    discoverSeedRunId = (data.recommendation_run_id ?? "").trim();
    const retainFiltered = Boolean(
      (options.retainFilteredDiscover ?? true) && hasActiveDiscoverFilter,
    );
    filteredDiscoverBooks = retainFiltered
      ? filteredDiscoverBooks
          .map(withStatusOverride)
          .filter(
            (book) =>
              book.status === "recommended" &&
              !isBookHiddenByContentWarnings(book),
          )
      : [];
    if (!retainFiltered) {
      filteredDiscoverCommitted = false;
    }
    filteredDiscoverOffset = 0;
    filteredDiscoverHasMore = false;
    filteredDiscoverLoadedKey = "";
    filteredDiscoverPending = retainFiltered && activeView === "discover";
    discoverLoading = false;
    discoverLoadError = "";
    discoverRunRetryMode = "none";
    discoverVisibleCount = DISCOVER_PAGE_SIZE;
    additionalDecisionBooks = [];
    unfilteredDecisionOffset = workspaceDecisions.length;
    queriedDecisionBooks = [];
    queriedDecisionOffset = 0;
    queriedDecisionsHasMore = false;
    queriedDecisionLoadedKey = "";
    queriedDecisionPending = false;
    decisionsHasMoreOverride = null;
    decisionsLoading = false;
    decisionsLoadError = "";
    savedSemanticBooks = [];
    savedSemanticMeta = null;
    savedSemanticLoadedKey = "";
    savedSemanticOffset = 0;
    savedSemanticHasMore = false;
    savedSemanticPending = false;
    savedSemanticLoading = false;
    savedSemanticError = "";
    detachedBooks = retainActiveUndoDetachedBooks({
      activeUndoBookIds: activeUndoIds,
      previousBooks: prevUndoCandidateSlices,
      refreshedBooks: [
        workspaceShortlistBooks,
        workspaceDiscoverBooks,
        workspaceDecisions,
        workspaceDigestBooks ?? [],
        filteredDiscoverBooks,
      ],
      hydratedSaved: hydratedSlices.saved,
      hydratedDecisions: hydratedSlices.decisions,
    });
    pruneInactiveUndoBookSnapshots();
  }
  function resetReadingHistory() {
    readingHistoryCacheKey = {};
    readingHistoryStatusMessage = "";
    readingHistoryChunkError = "";
    invalidateImportedDnfItems();
  }

  function requestSourcesView(
    options: {
      clearError?: boolean;
      retryFocusContext?: RetryFocusContext | null;
    } = {},
  ) {
    if (typeof window === "undefined") return Promise.resolve(null);
    return untrack(() => {
      if (options.clearError) {
        sourcesChunkError = "";
      }
      if (ResolvedSourcesView) {
        sourcesChunkError = "";
        return Promise.resolve(ResolvedSourcesView);
      }
      if (!options.clearError && sourcesChunkError) {
        return Promise.resolve(null);
      }
      if (sourcesChunkLoading && sourcesViewPromise) {
        return sourcesViewPromise.catch(() => null);
      }
      sourcesChunkLoading = true;
      return loadSourcesView()
        .then(async (component) => {
          sourcesChunkError = "";
          if (options.retryFocusContext && activeView === "sources") {
            await tick();
            reconcileRetryFocusAfterUpdate({
              context: options.retryFocusContext,
              outcome: "ready",
              retryTargets: '[data-chunk-retry="sources"]',
              recoveryTargets: [
                '[data-view="sources"] [role="tab"][aria-selected="true"]',
                '[data-view="sources"] button:not(:disabled)',
                "[data-view-heading]",
              ],
            });
          }
          return component;
        })
        .catch(async () => {
          sourcesChunkError = "Sources could not be loaded.";
          await tick();
          if (activeView === "sources") {
            if (options.retryFocusContext) {
              reconcileRetryFocusAfterUpdate({
                context: options.retryFocusContext,
                outcome: "error",
                retryTargets: '[data-chunk-retry="sources"]',
                recoveryTargets: ["[data-view-heading]"],
              });
            } else if (isFocusLost()) {
              resolveFocusTarget(["[data-view-heading]"])?.focus({
                preventScroll: true,
              });
            }
          }
          return null;
        })
        .finally(() => {
          sourcesChunkLoading = false;
        });
    });
  }

  function retrySourcesView() {
    const retryFocusContext = captureRetryFocusContext();
    void requestSourcesView({ clearError: true, retryFocusContext });
  }

  async function completePendingSettingsFocus() {
    await tick();
    if (typeof document === "undefined" || activeView !== "settings") return;
    const sectionId = pendingSettingsSectionId;
    if (sectionId) {
      settingsTab = SETTINGS_SECTION_TABS[sectionId];
      await tick();
      const section = document.getElementById(sectionId);
      if (section) {
        pendingSettingsSectionId = null;
        pendingSettingsAnchorId =
          workspaceBackupStatus === null ? sectionId : null;
        scrollIntoStickyShellView(section, {
          behavior: motionScrollBehavior(),
        });
        return;
      }
    }
    if (restoreFenced) {
      backupRecoverySection?.focus();
    }
  }

  function requestSettingsView(
    options: {
      clearError?: boolean;
      focusSectionId?: SettingsSectionId;
      retryFocusContext?: RetryFocusContext | null;
    } = {},
  ) {
    return untrack(() => {
      if (options.focusSectionId) {
        pendingSettingsSectionId = options.focusSectionId;
      }
      if (typeof window === "undefined") return Promise.resolve(null);
      if (options.clearError) {
        settingsChunkError = "";
      }
      if (ResolvedSettingsView) {
        settingsChunkError = "";
        return completePendingSettingsFocus().then(() => ResolvedSettingsView);
      }
      if (!options.clearError && settingsChunkError) {
        return Promise.resolve(null);
      }
      if (settingsChunkLoading && settingsViewPromise) {
        return settingsViewPromise.catch(() => null);
      }
      settingsChunkLoading = true;
      return loadSettingsView()
        .then(async (component) => {
          settingsChunkError = "";
          await completePendingSettingsFocus();
          if (options.retryFocusContext && activeView === "settings") {
            await tick();
            reconcileRetryFocusAfterUpdate({
              context: options.retryFocusContext,
              outcome: "ready",
              retryTargets: '[data-chunk-retry="settings"]',
              recoveryTargets: [
                '[data-view="settings"] input:not([type="hidden"]):not(:disabled)',
                '[data-view="settings"] button:not(:disabled)',
                "[data-view-heading]",
              ],
            });
          }
          return component;
        })
        .catch(async () => {
          settingsChunkError = "Settings could not be loaded.";
          await tick();
          if (activeView === "settings") {
            if (options.retryFocusContext) {
              reconcileRetryFocusAfterUpdate({
                context: options.retryFocusContext,
                outcome: "error",
                retryTargets: '[data-chunk-retry="settings"]',
                recoveryTargets: ["[data-view-heading]"],
              });
            } else if (isFocusLost()) {
              resolveFocusTarget(["[data-view-heading]"])?.focus({
                preventScroll: true,
              });
            }
          }
          return null;
        })
        .finally(() => {
          settingsChunkLoading = false;
        });
    });
  }

  function retrySettingsView() {
    const retryFocusContext = captureRetryFocusContext();
    void requestSettingsView({ clearError: true, retryFocusContext });
  }

  function requestReadingHistoryPanel(
    options: {
      clearError?: boolean;
      retryFocusContext?: RetryFocusContext | null;
    } = {},
  ) {
    if (typeof window === "undefined") return;
    untrack(() => {
      if (options.clearError) {
        readingHistoryChunkError = "";
      }
      if (ReadingHistoryPanelComponent) {
        readingHistoryChunkError = "";
        return;
      }
      if (!options.clearError && readingHistoryChunkError) {
        return;
      }
      if (readingHistoryChunkLoading) {
        return;
      }
      readingHistoryChunkLoading = true;
      readingHistoryStatusMessage = "Loading your read books…";
      readingHistoryImmediate = true;
      void loadReadingHistoryPanel()
        .then(async () => {
          readingHistoryChunkError = "";
          if (
            options.retryFocusContext &&
            activeView === "decisions" &&
            decisionFilter === "read"
          ) {
            await tick();
            reconcileRetryFocusAfterUpdate({
              context: options.retryFocusContext,
              outcome: "ready",
              retryTargets: '[data-chunk-retry="reading-history"]',
              recoveryTargets: [
                'section[aria-label="Read books"] article [role="radio"][tabindex="0"]',
                'section[aria-label="Read books"] article button:not(:disabled)',
                "#reading-history-rating-filter",
                "[data-view-heading]",
              ],
            });
          }
        })
        .catch(async () => {
          readingHistoryStatusMessage = "";
          readingHistoryChunkError = "Reading history could not be loaded.";
          if (
            options.retryFocusContext &&
            activeView === "decisions" &&
            decisionFilter === "read"
          ) {
            await tick();
            reconcileRetryFocusAfterUpdate({
              context: options.retryFocusContext,
              outcome: "error",
              retryTargets: '[data-chunk-retry="reading-history"]',
              recoveryTargets: ["[data-view-heading]"],
            });
          }
        })
        .finally(() => {
          readingHistoryChunkLoading = false;
        });
    });
  }

  function retryReadingHistoryPanel() {
    const retryFocusContext = captureRetryFocusContext();
    requestReadingHistoryPanel({ clearError: true, retryFocusContext });
  }
  const urlNavigation = createUrlNavigationController({
    getState: () =>
      untrack(() => ({
        view: activeView,
        decisionFilter,
        digestMode,
        discoverSourceId,
        similarToRead,
        similarToCandidate,
        similarToList,
        similarToReads,
        similarToCandidates,
        notSimilarToReads,
        notSimilarToCandidates,
        discoverSearch,
        savedSearch,
        searchQuery: activeView === "saved" ? savedSearch : discoverSearch,
        discoverGenre: discoverGenres[0] ?? "",
        discoverGenres,
        savedGenre: savedGenres[0] ?? "",
        savedGenres,
        genre:
          activeView === "saved"
            ? (savedGenres[0] ?? "")
            : (discoverGenres[0] ?? ""),
        genres: activeView === "saved" ? savedGenres : discoverGenres,
        discoverSort,
        shortlistSort,
        discoverExcludedGenres,
        savedExcludedGenres,
        excludeGenres:
          activeView === "saved" ? savedExcludedGenres : discoverExcludedGenres,
        discoverPublishedAfter,
        discoverPublishedBefore,
        savedPublishedAfter,
        savedPublishedBefore,
        publishedAfter:
          activeView === "saved" ? savedPublishedAfter : discoverPublishedAfter,
        publishedBefore:
          activeView === "saved" ? savedPublishedBefore : discoverPublishedBefore,
        discoverReleaseStatus,
        savedReleaseStatus,
        releaseStatus:
          activeView === "saved" ? savedReleaseStatus : discoverReleaseStatus,
        discoverAward,
        savedAward,
        discoverHonorLevel,
        savedHonorLevel,
        discoverSeriesMode,
        savedSeriesMode,
        seriesMode: activeView === "saved" ? savedSeriesMode : discoverSeriesMode,
        discoverAuthorFamiliarity,
        savedAuthorFamiliarity,
        authorFamiliarity:
          activeView === "saved"
            ? savedAuthorFamiliarity
            : discoverAuthorFamiliarity,
        length: activeView === "saved" ? savedLength : discoverLength,
        discoverLength,
        savedLength,
        savedTag: savedSelectedTags[0] ?? "",
        tag: activeView === "saved" ? (savedSelectedTags[0] ?? "") : "",
        savedTags: savedSelectedTags,
        tags: activeView === "saved" ? savedSelectedTags : [],
        savedExcludeTags: savedExcludedTags,
        excludeTags: activeView === "saved" ? savedExcludedTags : [],
        savedOwnedOnly,
        ownedOnly: activeView === "saved" ? savedOwnedOnly : false,
        savedBookFormat,
        bookFormat: activeView === "saved" ? savedBookFormat : "",
        savedChallengeFilter,
        challengeFilter: activeView === "saved" ? savedChallengeFilter : "",
        savedOnLoanOnly,
        onLoanOnly: activeView === "saved" ? savedOnLoanOnly : false,
        savedOnHoldOnly,
        onHoldOnly: activeView === "saved" ? savedOnHoldOnly : false,
        discoverMoods,
        savedMoods,
        moods: activeView === "saved" ? savedMoods : discoverMoods,
        discoverPace,
        savedPace,
        pace: activeView === "saved" ? savedPace : discoverPace,
        discoverMoodStrictness,
        savedMoodStrictness,
        moodStrictness:
          activeView === "saved" ? savedMoodStrictness : discoverMoodStrictness,
        discoverTranslatedOnly,
        savedTranslatedOnly,
        discoverOriginalLanguage,
        savedOriginalLanguage,
        discoverCountry,
        savedCountry,
        discoverCountryFamiliarity,
        savedCountryFamiliarity,
        countryFamiliarity:
          activeView === "saved"
            ? savedCountryFamiliarity
            : discoverCountryFamiliarity,
        discoverSettingPlace,
        savedSettingPlace,
        discoverSettingPeriod,
        savedSettingPeriod,
      })),
    setState: (patch) => {
      if (patch.view !== undefined) activeView = patch.view;
      if (patch.decisionFilter !== undefined) {
        if (
          patch.decisionFilter === "read" &&
          untrack(() => decisionFilter) !== "read"
        ) {
          decisionsGenre = "";
        }
        decisionFilter = patch.decisionFilter;
      }
      if (patch.digestMode !== undefined) digestMode = patch.digestMode;
      if (patch.discoverSourceId !== undefined) {
        discoverSourceId = patch.discoverSourceId;
      }
      if (patch.similarToRead !== undefined) {
        similarToRead = patch.similarToRead;
        if (patch.similarToReads === undefined) {
          similarToReads = patch.similarToRead !== null ? [patch.similarToRead] : [];
        }
      }
      if (patch.similarToCandidate !== undefined) {
        similarToCandidate = patch.similarToCandidate;
        if (patch.similarToCandidates === undefined) {
          similarToCandidates =
            patch.similarToCandidate !== null ? [patch.similarToCandidate] : [];
        }
      }
      if (patch.similarToList !== undefined) {
        similarToList = patch.similarToList;
      }
      if (patch.similarToReads !== undefined) {
        similarToReads = [...patch.similarToReads];
        similarToRead = similarToReads[0] ?? null;
      }
      if (patch.similarToCandidates !== undefined) {
        similarToCandidates = [...patch.similarToCandidates];
        similarToCandidate = similarToCandidates[0] ?? null;
      }
      if (patch.notSimilarToReads !== undefined) {
        notSimilarToReads = [...patch.notSimilarToReads];
      }
      if (patch.notSimilarToCandidates !== undefined) {
        notSimilarToCandidates = [...patch.notSimilarToCandidates];
      }
      if (patch.discoverSearch !== undefined) {
        discoverSearch = patch.discoverSearch;
      }
      if (patch.savedSearch !== undefined) {
        savedSearch = patch.savedSearch;
      }
      if (patch.discoverGenres !== undefined) {
        discoverGenres = normalizeIncludeGenres(patch.discoverGenres);
      } else if (patch.discoverGenre !== undefined) {
        discoverGenres = patch.discoverGenre
          ? normalizeIncludeGenres([patch.discoverGenre])
          : [];
      }
      if (patch.savedGenres !== undefined) {
        savedGenres = normalizeIncludeGenres(patch.savedGenres);
      } else if (patch.savedGenre !== undefined) {
        savedGenres = patch.savedGenre
          ? normalizeIncludeGenres([patch.savedGenre])
          : [];
      }
      if (
        patch.savedTags !== undefined ||
        patch.tags !== undefined ||
        patch.savedTag !== undefined ||
        patch.tag !== undefined ||
        patch.savedExcludeTags !== undefined ||
        patch.excludeTags !== undefined
      ) {
        const nextTagFilters = normalizePersonalTagFilterLists(
          patch.savedTags ??
            patch.tags ??
            (patch.savedTag !== undefined
              ? patch.savedTag
                ? [patch.savedTag]
                : []
              : patch.tag !== undefined
                ? patch.tag
                  ? [patch.tag]
                  : []
                : savedSelectedTags),
          patch.savedExcludeTags ?? patch.excludeTags ?? savedExcludedTags,
        );
        savedSelectedTags = nextTagFilters.tags;
        savedExcludedTags = nextTagFilters.excludeTags;
      }
      if (patch.savedOwnedOnly !== undefined) {
        savedOwnedOnly = Boolean(patch.savedOwnedOnly);
      } else if (patch.ownedOnly !== undefined) {
        savedOwnedOnly = Boolean(patch.ownedOnly);
      }
      if (patch.savedBookFormat !== undefined) {
        savedBookFormat = normalizeBookFormatFilter(patch.savedBookFormat);
      } else if (patch.bookFormat !== undefined) {
        savedBookFormat = normalizeBookFormatFilter(patch.bookFormat);
      }
      if (patch.savedChallengeFilter !== undefined) {
        savedChallengeFilter = normalizeShortlistChallengeFilter(
          patch.savedChallengeFilter,
        );
      } else if (patch.challengeFilter !== undefined) {
        savedChallengeFilter = normalizeShortlistChallengeFilter(
          patch.challengeFilter,
        );
      }
      if (patch.savedOnLoanOnly !== undefined) {
        savedOnLoanOnly = Boolean(patch.savedOnLoanOnly);
      } else if (patch.onLoanOnly !== undefined) {
        savedOnLoanOnly = Boolean(patch.onLoanOnly);
      }
      if (patch.savedOnHoldOnly !== undefined) {
        savedOnHoldOnly = Boolean(patch.savedOnHoldOnly);
      } else if (patch.onHoldOnly !== undefined) {
        savedOnHoldOnly = Boolean(patch.onHoldOnly);
      }
      if (patch.discoverMoods !== undefined) {
        discoverMoods = normalizeMoods(patch.discoverMoods);
      }
      if (patch.savedMoods !== undefined) {
        savedMoods = normalizeMoods(patch.savedMoods);
      }
      if (patch.discoverPace !== undefined) {
        discoverPace = normalizePaceFilter(patch.discoverPace);
      }
      if (patch.savedPace !== undefined) {
        savedPace = normalizePaceFilter(patch.savedPace);
      }
      if (patch.discoverMoodStrictness !== undefined) {
        discoverMoodStrictness = normalizeMoodStrictness(
          patch.discoverMoodStrictness,
        );
      }
      if (patch.savedMoodStrictness !== undefined) {
        savedMoodStrictness = normalizeMoodStrictness(
          patch.savedMoodStrictness,
        );
      }
      if (patch.discoverTranslatedOnly !== undefined) {
        discoverTranslatedOnly = patch.discoverTranslatedOnly;
      }
      if (patch.savedTranslatedOnly !== undefined) {
        savedTranslatedOnly = patch.savedTranslatedOnly;
      }
      if (patch.discoverOriginalLanguage !== undefined) {
        discoverOriginalLanguage = patch.discoverOriginalLanguage;
      }
      if (patch.savedOriginalLanguage !== undefined) {
        savedOriginalLanguage = patch.savedOriginalLanguage;
      }
      if (patch.discoverCountry !== undefined) {
        discoverCountry = patch.discoverCountry;
      }
      if (patch.savedCountry !== undefined) savedCountry = patch.savedCountry;
      if (patch.discoverCountryFamiliarity !== undefined) {
        discoverCountryFamiliarity = readCountryFamiliarity(
          patch.discoverCountryFamiliarity,
        );
      }
      if (patch.savedCountryFamiliarity !== undefined) {
        savedCountryFamiliarity = readCountryFamiliarity(
          patch.savedCountryFamiliarity,
        );
      }
      if (patch.discoverSettingPlace !== undefined) {
        discoverSettingPlace = patch.discoverSettingPlace;
      }
      if (patch.savedSettingPlace !== undefined) {
        savedSettingPlace = patch.savedSettingPlace;
      }
      if (patch.discoverSettingPeriod !== undefined) {
        discoverSettingPeriod = patch.discoverSettingPeriod;
      }
      if (patch.savedSettingPeriod !== undefined) {
        savedSettingPeriod = patch.savedSettingPeriod;
      }
      if (patch.discoverSort !== undefined) {
        discoverSort = normalizeDiscoverSort(patch.discoverSort);
      }
      if (
        discoverSort === "contrast" &&
        (similarToRead !== null ||
          similarToCandidate !== null ||
          similarToList !== null ||
          similarToReads.length > 0 ||
          similarToCandidates.length > 0 ||
          notSimilarToReads.length > 0 ||
          notSimilarToCandidates.length > 0)
      ) {
        discoverSort = "score";
      }
      if (patch.shortlistSort !== undefined) {
        shortlistSort = normalizeShortlistSort(patch.shortlistSort);
      }
      if (patch.discoverExcludedGenres !== undefined) {
        discoverExcludedGenres = [...patch.discoverExcludedGenres];
      }
      if (patch.savedExcludedGenres !== undefined) {
        savedExcludedGenres = [...patch.savedExcludedGenres];
      }
      if (patch.discoverPublishedAfter !== undefined) {
        discoverPublishedAfterInput =
          patch.discoverPublishedAfter !== null
            ? String(patch.discoverPublishedAfter)
            : "";
      }
      if (patch.discoverPublishedBefore !== undefined) {
        discoverPublishedBeforeInput =
          patch.discoverPublishedBefore !== null
            ? String(patch.discoverPublishedBefore)
            : "";
      }
      if (patch.savedPublishedAfter !== undefined) {
        savedPublishedAfterInput =
          patch.savedPublishedAfter !== null
            ? String(patch.savedPublishedAfter)
            : "";
      }
      if (patch.savedPublishedBefore !== undefined) {
        savedPublishedBeforeInput =
          patch.savedPublishedBefore !== null
            ? String(patch.savedPublishedBefore)
            : "";
      }
      if (patch.discoverReleaseStatus !== undefined) {
        discoverReleaseStatus = readReleaseStatus(patch.discoverReleaseStatus);
      }
      if (patch.savedReleaseStatus !== undefined) {
        savedReleaseStatus = readReleaseStatus(patch.savedReleaseStatus);
      }
      if (patch.discoverAward !== undefined) {
        discoverAward = patch.discoverAward;
      }
      if (patch.savedAward !== undefined) savedAward = patch.savedAward;
      if (patch.discoverHonorLevel !== undefined) {
        discoverHonorLevel = patch.discoverHonorLevel;
      }
      if (patch.savedHonorLevel !== undefined) {
        savedHonorLevel = patch.savedHonorLevel;
      }
      if (patch.discoverSeriesMode !== undefined) {
        discoverSeriesMode = readSeriesMode(patch.discoverSeriesMode);
      }
      if (patch.savedSeriesMode !== undefined) {
        savedSeriesMode = readSeriesMode(patch.savedSeriesMode);
      }
      if (patch.discoverAuthorFamiliarity !== undefined) {
        discoverAuthorFamiliarity = readAuthorFamiliarity(
          patch.discoverAuthorFamiliarity,
        );
      }
      if (patch.savedAuthorFamiliarity !== undefined) {
        savedAuthorFamiliarity = readAuthorFamiliarity(
          patch.savedAuthorFamiliarity,
        );
      }
      if (patch.discoverLength !== undefined) {
        discoverLength = normalizeBookLength(patch.discoverLength);
      }
      if (patch.savedLength !== undefined) {
        savedLength = normalizeBookLength(patch.savedLength);
      }
      if (
        (patch.similarToRead !== undefined ||
          patch.similarToCandidate !== undefined ||
          patch.similarToList !== undefined ||
          patch.similarToReads !== undefined ||
          patch.similarToCandidates !== undefined ||
          patch.notSimilarToReads !== undefined ||
          patch.notSimilarToCandidates !== undefined) &&
        similarToRead === null &&
        similarToCandidate === null &&
        similarToList === null &&
        similarToReads.length === 0 &&
        similarToCandidates.length === 0 &&
        notSimilarToReads.length === 0 &&
        notSimilarToCandidates.length === 0
      ) {
        discoverSimilarAnchor = null;
        similarAddPickerOpen = false;
      }
    },
    getDigestReviewRequested: () => data.digestReview.requested,
    getCurrentLocationUrl: () =>
      typeof window !== "undefined" ? new URL(window.location.href) : null,
    pushUrl: (nextUrl) => void goto(nextUrl, { shallow: true }),
    scrollToTop: () => {
      resetStickyShellScrollTop();
    },
    onViewEvaluated: (view, meta) => {
      untrack(() => {
        const viewChanged = Boolean(meta?.viewChanged);
        const nextToken = tokenForView(view, revealedApiToken);
        if (!nextToken) apiTokenCopyStatus = null;
        revealedApiToken = nextToken;
        const nextFeedToken = tokenForView(view, revealedFeedToken);
        if (!nextFeedToken) feedTokenCopyStatus = null;
        revealedFeedToken = nextFeedToken;
        if (view !== "settings") {
          pendingSettingsSectionId = null;
          pendingSettingsAnchorId = null;
        }
        if (viewChanged) {
          pendingSliceRetryFocus = null;
          if (view !== "sources") sourcesChunkError = "";
          if (view !== "settings") settingsChunkError = "";
          if (view !== "decisions") readingHistoryChunkError = "";
          authorModalOpenRequestId += 1;
        }
        librarrChunkError = "";
        librarrChunkErrorBook = null;
        markReadChunkError = "";
        markReadChunkErrorRequest = null;
        authorModalChunkError = "";
        authorModalChunkErrorTarget = null;
        authorModalChunkErrorOpener = null;
        if (view === "discover") {
          void actionJobCoordinator.flushDiscoverRefresh();
        }
        if (typeof window !== "undefined") {
          if (view === "sources" && !ResolvedSourcesView) {
            void requestSourcesView({ clearError: viewChanged });
          } else if (view === "settings" && !ResolvedSettingsView) {
            void requestSettingsView({ clearError: viewChanged });
          }
        }
      });
    },
    onResetDiscoverFilters: () => {
      resetDiscoverFilters();
    },
    onViewChange: () => {
      notifications.dismissUndo();
      undoBookSnapshots.clear();
    },
    onResetDecisionPagination: () => {
      readingHistoryVisibleCount = 30;
    },
    onClearDecisionsError: () => {
      decisionsLoadError = "";
    },
    onExitDigestMode: () => {
      clearDigestSelection();
    },
    onRequestReadingHistoryLoad: (meta) => {
      untrack(() => {
        requestReadingHistoryPanel({ clearError: meta?.clearError ?? true });
      });
    },
  });
  function syncFromUrl(url: Parameters<typeof readUrlViewState>[0]) {
    if (restoreFenced) {
      const viewChanged = untrack(() => activeView) !== "settings";
      activeView = "settings";
      if (typeof window !== "undefined" && !untrack(() => ResolvedSettingsView)) {
        untrack(() => void requestSettingsView({ clearError: viewChanged }));
      }
      return;
    }
    const hadConnectedFocus = untrack(() => !isFocusLost());
    const previousState = untrack(() => ({
      view: activeView,
      decisionFilter,
      digestMode,
      discoverSourceId,
      similarKey: activeDiscoverSimilarKey,
    }));
    urlNavigation.syncFromUrl(url);
    const navigationChanged = untrack(
      () =>
        previousState.view !== activeView ||
        previousState.decisionFilter !== decisionFilter ||
        previousState.digestMode !== digestMode ||
        previousState.discoverSourceId !== discoverSourceId ||
        previousState.similarKey !== activeDiscoverSimilarKey,
    );
    if (hadConnectedFocus && navigationChanged && typeof window !== "undefined") {
      void tick().then(() => {
        if (!isFocusLost()) return;
        const targets: FocusTarget[] =
          activeView === "decisions"
            ? [
                '[aria-label="Filter history"] button[aria-pressed="true"]',
                ...resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
              ]
            : resolveCardHandoffTargets(null, { preferPrimaryAction: true });
        resolveFocusTarget(targets)?.focus({ preventScroll: true });
      });
    }
  }
  function selectDecisionFilter(nextFilter: DecisionFilter) {
    const inDecisionsView = activeView === "decisions";
    recommendationsImmediate = inDecisionsView;
    readingHistoryImmediate = inDecisionsView;
    urlNavigation.selectDecisionFilter(nextFilter);
  }
  function selectDiscoverSource(nextSourceId: number | null) {
    const normalized =
      typeof nextSourceId === "number" &&
      Number.isSafeInteger(nextSourceId) &&
      nextSourceId > 0
        ? nextSourceId
        : null;
    discoverSourceNotice = null;
    recommendationsImmediate = activeView === "discover";
    urlNavigation.selectDiscoverSource(normalized);
    ensureDiscoverRunLoaded();
  }
  function rememberSimilarSeedLabel(
    entityType: SimilarBookEntityType,
    entityId: number,
    title?: string,
    author?: string,
  ) {
    const cleanTitle = (title ?? "").trim();
    if (!cleanTitle) return;
    similarSeedLabels.set(`${entityType}:${entityId}`, {
      title: cleanTitle,
      author: (author ?? "").trim(),
    });
  }
  function closeSimilarAddPicker() {
    similarAddPickerOpen = false;
    similarAddQuery = "";
    similarAddRemoteResults = [];
    similarAddRemoteLoading = false;
    similarAddRemoteError = "";
    if (similarAddDebounceTimer) {
      clearTimeout(similarAddDebounceTimer);
      similarAddDebounceTimer = null;
    }
    similarAddAbortController?.abort();
    similarAddAbortController = null;
    similarAddHistoryAbortController?.abort();
    similarAddHistoryAbortController = null;
    similarAddHistory = [];
    similarAddHistoryLoading = false;
    similarAddHistoryError = "";
  }
  async function focusSimilarAddInput() {
    await tick();
    if (!similarAddPickerOpen || typeof document === "undefined") return;
    document
      .querySelector<HTMLInputElement>(
        "[data-similar-add-picker] [data-similar-add-input]",
      )
      ?.focus({ preventScroll: true });
  }
  function shouldRestoreSimilarAddFocus(retrySelector: string): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!active || active === document.body) return true;
    const retryEl = document.querySelector(retrySelector);
    return Boolean(retryEl && (active === retryEl || retryEl.contains(active)));
  }
  async function loadSimilarAddHistory(options?: {
    preserveErrorWhileLoading?: boolean;
    restoreFocusToInput?: boolean;
  }) {
    similarAddHistoryAbortController?.abort();
    const controller = new AbortController();
    similarAddHistoryAbortController = controller;
    similarAddHistoryLoading = true;
    if (!options?.preserveErrorWhileLoading) {
      similarAddHistoryError = "";
    }
    try {
      const response = await fetch("/api/reading-history", {
        headers: profileHeaders,
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("request failed");
      const payload = (await response.json()) as {
        items?: typeof similarAddHistory;
      };
      if (
        controller.signal.aborted ||
        similarAddHistoryAbortController !== controller
      ) {
        return;
      }
      const restoreFocus =
        Boolean(options?.restoreFocusToInput) &&
        shouldRestoreSimilarAddFocus("[data-similar-add-history-retry]");
      similarAddHistory = payload.items ?? [];
      similarAddHistoryError = "";
      if (restoreFocus) {
        await focusSimilarAddInput();
      }
    } catch {
      if (
        controller.signal.aborted ||
        similarAddHistoryAbortController !== controller
      ) {
        return;
      }
      similarAddHistoryError = "Reading history could not be loaded.";
    } finally {
      if (similarAddHistoryAbortController === controller) {
        similarAddHistoryAbortController = null;
        similarAddHistoryLoading = false;
      }
    }
  }
  async function fetchSimilarAddRemoteResults(
    trimmed: string,
    options?: {
      preserveErrorWhileLoading?: boolean;
      restoreFocusToInput?: boolean;
    },
  ) {
    if (similarAddDebounceTimer) {
      clearTimeout(similarAddDebounceTimer);
      similarAddDebounceTimer = null;
    }
    similarAddAbortController?.abort();
    similarAddAbortController = null;
    if (!similarAddPickerOpen || trimmed.length < 2) {
      similarAddRemoteResults = [];
      similarAddRemoteLoading = false;
      similarAddRemoteError = "";
      return;
    }
    const controller = new AbortController();
    similarAddAbortController = controller;
    similarAddRemoteLoading = true;
    if (!options?.preserveErrorWhileLoading) {
      similarAddRemoteError = "";
    }
    const params = new URLSearchParams({
      status: "all",
      search: trimmed,
      limit: "6",
    });
    try {
      const response = await fetch(`/api/recommendations?${params.toString()}`, {
        headers: profileHeaders,
        signal: controller.signal,
      });
      if (!response.ok) throw new Error("request failed");
      const payload = (await response.json()) as {
        items?: Array<{ id?: unknown; title?: unknown; author?: unknown }>;
      };
      if (
        controller.signal.aborted ||
        similarAddAbortController !== controller
      ) {
        return;
      }
      const nextResults: Array<{
        entityType: SimilarBookEntityType;
        entityId: number;
        title: string;
        author: string;
      }> = [];
      for (const item of payload.items ?? []) {
        if (
          typeof item.id === "number" &&
          Number.isSafeInteger(item.id) &&
          item.id > 0 &&
          typeof item.title === "string" &&
          item.title.trim()
        ) {
          nextResults.push({
            entityType: "candidate",
            entityId: item.id,
            title: item.title.trim(),
            author: typeof item.author === "string" ? item.author.trim() : "",
          });
        }
      }
      const restoreFocus =
        Boolean(options?.restoreFocusToInput) &&
        shouldRestoreSimilarAddFocus("[data-similar-add-remote-retry]");
      similarAddRemoteResults = nextResults;
      similarAddRemoteError = "";
      if (restoreFocus) {
        await focusSimilarAddInput();
      }
    } catch {
      if (
        controller.signal.aborted ||
        similarAddAbortController !== controller
      ) {
        return;
      }
      similarAddRemoteResults = [];
      similarAddRemoteError = "Catalog search could not be completed.";
    } finally {
      if (similarAddAbortController === controller) {
        similarAddAbortController = null;
        similarAddRemoteLoading = false;
      }
    }
  }
  function retrySimilarAddRemoteSearch() {
    if (similarAddRemoteLoading) return;
    const trimmed = similarAddQuery.trim();
    if (trimmed.length < 2) return;
    void fetchSimilarAddRemoteResults(trimmed, {
      preserveErrorWhileLoading: true,
      restoreFocusToInput: true,
    });
  }
  function retrySimilarAddHistory() {
    if (similarAddHistoryLoading) return;
    void loadSimilarAddHistory({
      preserveErrorWhileLoading: true,
      restoreFocusToInput: true,
    });
  }
  async function focusSimilarControls() {
    await tick();
    resolveFocusTarget([
      "[data-similar-add-toggle]",
      "[data-active-similar-strip] [data-remove-similar-chip]",
      "[data-clear-similar-filter]",
      "[data-view-heading]",
    ])?.focus({ preventScroll: true });
  }
  $effect(() => {
    void data.user?.profile_id;
    untrack(closeSimilarAddPicker);
  });
  function toggleSimilarAddPicker(preferredMode?: "positive" | "negative") {
    if (similarAddPickerOpen && !preferredMode) {
      closeSimilarAddPicker();
      return;
    }
    const nextMode =
      preferredMode === "negative" && canAddNegativeSimilarSeed
        ? "negative"
        : preferredMode === "positive" && canAddPositiveSimilarSeed
          ? "positive"
          : canAddPositiveSimilarSeed
            ? "positive"
            : "negative";
    if (similarAddDebounceTimer) {
      clearTimeout(similarAddDebounceTimer);
      similarAddDebounceTimer = null;
    }
    similarAddAbortController?.abort();
    similarAddAbortController = null;
    similarAddMode = nextMode;
    similarAddPickerOpen = true;
    similarAddQuery = "";
    similarAddRemoteResults = [];
    similarAddRemoteLoading = false;
    similarAddRemoteError = "";
    void loadSimilarAddHistory();
  }
  function updateSimilarAddQuery(value: string) {
    similarAddQuery = value;
    if (similarAddDebounceTimer) {
      clearTimeout(similarAddDebounceTimer);
      similarAddDebounceTimer = null;
    }
    similarAddAbortController?.abort();
    similarAddAbortController = null;
    similarAddRemoteError = "";
    const trimmed = value.trim();
    if (trimmed.length < 2) {
      similarAddRemoteResults = [];
      similarAddRemoteLoading = false;
      return;
    }
    similarAddRemoteLoading = true;
    similarAddDebounceTimer = setTimeout(() => {
      similarAddDebounceTimer = null;
      void fetchSimilarAddRemoteResults(trimmed);
    }, 180);
  }
  function applyDiscoverSimilarSeeds(nextSeeds: NormalizedSimilarSeeds) {
    const hasSeeds = hasAnySimilarSeeds(nextSeeds);
    if (!hasSeeds) {
      discoverSimilarAnchor = null;
      closeSimilarAddPicker();
      recommendationsImmediate = activeView === "discover";
      urlNavigation.setDiscoverSimilarSeeds(null);
      ensureDiscoverRunLoaded();
      return;
    }
    discoverSearchMode = "literal";
    discoverSemanticSearch = null;
    if (discoverSort === "contrast") {
      discoverSort = "score";
    }
    recommendationsImmediate = activeView === "discover";
    urlNavigation.setDiscoverSimilarSeeds({
      similarToReads: nextSeeds.similarToReads,
      similarToCandidates: nextSeeds.similarToCandidates,
      notSimilarToReads: nextSeeds.notSimilarToReads,
      notSimilarToCandidates: nextSeeds.notSimilarToCandidates,
      similarToList: nextSeeds.similarToList,
    });
    ensureDiscoverRunLoaded();
  }
  function addDiscoverSimilarSeed(
    polarity: "positive" | "negative",
    seed: {
      entityType: SimilarBookEntityType;
      entityId: number;
      title?: string;
      author?: string;
    },
  ) {
    if (
      typeof seed.entityId !== "number" ||
      !Number.isSafeInteger(seed.entityId) ||
      seed.entityId <= 0
    ) {
      return;
    }
    rememberSimilarSeedLabel(seed.entityType, seed.entityId, seed.title, seed.author);
    const base =
      activeSimilarSeeds.similarToList !== null
        ? {
            similarToReads: [] as number[],
            similarToCandidates: [] as number[],
            notSimilarToReads: [] as number[],
            notSimilarToCandidates: [] as number[],
            similarToList: null,
          }
        : {
            similarToReads: [...activeSimilarSeeds.similarToReads],
            similarToCandidates: [...activeSimilarSeeds.similarToCandidates],
            notSimilarToReads: [...activeSimilarSeeds.notSimilarToReads],
            notSimilarToCandidates: [...activeSimilarSeeds.notSimilarToCandidates],
            similarToList: null,
          };
    const posReads = base.similarToReads.filter(
      (id) => !(seed.entityType === "read" && id === seed.entityId),
    );
    const posCandidates = base.similarToCandidates.filter(
      (id) => !(seed.entityType === "candidate" && id === seed.entityId),
    );
    const negReads = base.notSimilarToReads.filter(
      (id) => !(seed.entityType === "read" && id === seed.entityId),
    );
    const negCandidates = base.notSimilarToCandidates.filter(
      (id) => !(seed.entityType === "candidate" && id === seed.entityId),
    );
    if (polarity === "positive") {
      if (posReads.length + posCandidates.length >= MAX_POSITIVE_SIMILAR_SEEDS) {
        notifications.announceError(
          `You can combine up to ${MAX_POSITIVE_SIMILAR_SEEDS} "Like" books at once.`,
        );
        return;
      }
      if (seed.entityType === "read") posReads.push(seed.entityId);
      else posCandidates.push(seed.entityId);
    } else {
      if (posReads.length + posCandidates.length === 0) {
        notifications.announceError(
          'Add at least one "Like" book before adding a "Less like" book.',
        );
        return;
      }
      if (negReads.length + negCandidates.length >= MAX_NEGATIVE_SIMILAR_SEEDS) {
        notifications.announceError(
          `You can add up to ${MAX_NEGATIVE_SIMILAR_SEEDS} "Less like" books at once.`,
        );
        return;
      }
      if (seed.entityType === "read") negReads.push(seed.entityId);
      else negCandidates.push(seed.entityId);
    }
    closeSimilarAddPicker();
    applyDiscoverSimilarSeeds({
      similarToReads: posReads,
      similarToCandidates: posCandidates,
      notSimilarToReads: negReads,
      notSimilarToCandidates: negCandidates,
      similarToList: null,
    });
    void focusSimilarControls();
  }
  function removeDiscoverSimilarSeed(
    polarity: "positive" | "negative",
    entityType: SimilarBookEntityType,
    entityId: number,
  ) {
    const posReads =
      polarity === "positive" && entityType === "read"
        ? activeSimilarSeeds.similarToReads.filter((id) => id !== entityId)
        : [...activeSimilarSeeds.similarToReads];
    const posCandidates =
      polarity === "positive" && entityType === "candidate"
        ? activeSimilarSeeds.similarToCandidates.filter((id) => id !== entityId)
        : [...activeSimilarSeeds.similarToCandidates];
    let negReads =
      polarity === "negative" && entityType === "read"
        ? activeSimilarSeeds.notSimilarToReads.filter((id) => id !== entityId)
        : [...activeSimilarSeeds.notSimilarToReads];
    let negCandidates =
      polarity === "negative" && entityType === "candidate"
        ? activeSimilarSeeds.notSimilarToCandidates.filter((id) => id !== entityId)
        : [...activeSimilarSeeds.notSimilarToCandidates];
    if (posReads.length + posCandidates.length === 0) {
      negReads = [];
      negCandidates = [];
    }
    applyDiscoverSimilarSeeds({
      similarToReads: posReads,
      similarToCandidates: posCandidates,
      notSimilarToReads: negReads,
      notSimilarToCandidates: negCandidates,
      similarToList: null,
    });
    void focusSimilarControls();
  }
  function selectDiscoverSimilar(
    next:
      | {
          entityType: "read" | "candidate" | "list";
          entityId: number;
          title?: string;
          author?: string;
        }
      | null,
  ) {
    closeSimilarAddPicker();
    if (
      next &&
      typeof next.entityId === "number" &&
      Number.isSafeInteger(next.entityId) &&
      next.entityId > 0
    ) {
      if (next.entityType === "read" || next.entityType === "candidate") {
        rememberSimilarSeedLabel(
          next.entityType,
          next.entityId,
          next.title,
          next.author,
        );
      }
      discoverSearchMode = "literal";
      discoverSemanticSearch = null;
      discoverSimilarAnchor = {
        entity_type: next.entityType,
        entity_id: next.entityId,
        title: (next.title ?? "").trim(),
        author: (next.author ?? "").trim(),
        cache_status: "cached",
      };
      recommendationsImmediate = activeView === "discover";
      urlNavigation.selectDiscoverSimilar({
        entityType: next.entityType,
        entityId: next.entityId,
      });
      ensureDiscoverRunLoaded();
      return;
    }
    discoverSimilarAnchor = null;
    recommendationsImmediate = activeView === "discover";
    urlNavigation.selectDiscoverSimilar(null);
    ensureDiscoverRunLoaded();
  }
  function toggleRecommendationDetails(id: number) {
    const next = new Set(expandedRecommendationDetails);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    expandedRecommendationDetails = next;
  }
  // Cards on every view keep a fixed shape; the rest of a book is in its dialog.
  const detailsBooks = $derived(
    activeView === "discover"
      ? discoverViewVisibleBooks
      : activeView === "saved"
        ? shortlistBooks
        : activeView === "decisions" && decisionFilter !== "read"
          ? decisionBooks
          : [],
  );
  let detailsOpener = $state.raw<Element | null>(null);
  let BookDetailsModalComponent = $state.raw<
    typeof import("#lib/components/reader/BookDetailsModal.svelte").default | null
  >(null);
  async function loadBookDetailsModal() {
    BookDetailsModalComponent ??= (
      await import("#lib/components/reader/BookDetailsModal.svelte")
    ).default;
  }
  async function openBookDetails(id: number, opener?: Element | null) {
    expandedRecommendationDetails = new Set(expandedRecommendationDetails).add(id);
    detailsOpener =
      opener ?? (typeof document !== "undefined" ? document.activeElement : null);
    detailsBookIndex = Math.max(0, detailsBooks.findIndex((book) => book.id === id));
    detailsBookId = id;
    try {
      await loadBookDetailsModal();
    } catch {
      detailsBookId = null;
      announceActionError("Book details could not be loaded. Try again.");
    }
  }
  // Fetch the dialog early so the first Details click opens at once.
  $effect(() => {
    if (detailsBooks.length > 0) void loadBookDetailsModal().catch(() => {});
  });
  // Open Library is asked only about the book whose details are open. Results
  // are kept by ISBN, so a late answer never shows on a different book.
  let openLibraryAvailabilityByIsbn = $state<
    Record<string, OpenLibraryAvailabilityItem>
  >({});
  const requestedOpenLibraryIsbns = new Set<string>();
  const detailsIsbn = $derived.by(() => {
    const book = detailsBooks.find((item) => item.id === detailsBookId);
    return book ? resolveBookCanonicalIsbn(book) : "";
  });

  $effect(() => {
    const isbn = detailsIsbn;
    if (!isbn || requestedOpenLibraryIsbns.has(isbn)) return;
    requestedOpenLibraryIsbns.add(isbn);
    const headers = profileHeaders;
    void (async () => {
      try {
        const response = await fetch(
          `/api/books/openlibrary-availability?isbn=${isbn}`,
          { headers },
        );
        if (!response.ok) throw new Error();
        const payload = (await response.json()) as OpenLibraryAvailabilityResponse;
        openLibraryAvailabilityByIsbn = {
          ...openLibraryAvailabilityByIsbn,
          ...payload.items,
        };
      } catch {
        // The link is optional; reopening the details tries again.
        requestedOpenLibraryIsbns.delete(isbn);
      }
    })();
  });
  // The opener leaves with its card, so move on to the card that took its place.
  function focusAfterBookLeft() {
    const view = activeView;
    // Wait for the leaving card, and the dialog inside it, to fade out.
    setTimeout(() => {
      if (activeView !== view || !isDocumentFocusLost(document, document.activeElement)) return;
      const buttons = document.querySelectorAll<HTMLElement>(
        '[data-book-card] [data-card-action="details"]',
      );
      const target =
        buttons[Math.min(detailsBookIndex, buttons.length - 1)] ??
        document.querySelector<HTMLElement>("[data-view-heading]");
      target?.focus();
    }, motionDuration(160) + 80);
  }
  function closeBookDetails() {
    if (detailsBookId === null) return;
    // Leaving a field commits its edit, including when Escape closes the dialog.
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    // Unmount now: a view change would keep the dialog up while the old view fades.
    const closedId = detailsBookId;
    flushSync(() => (detailsBookId = null));
    if (!detailsBooks.some((book) => book.id === closedId)) focusAfterBookLeft();
  }
  function leaveBookDetails(next: () => void) {
    closeBookDetails();
    next();
  }
  $effect(() => {
    if (
      detailsBookId !== null &&
      !detailsBooks.some((book) => book.id === detailsBookId)
    ) {
      detailsBookId = null;
      focusAfterBookLeft();
    }
  });
  function ensureDiscoverRunLoaded() {
    if (
      typeof window !== "undefined" &&
      activeView === "discover" &&
      hydratedSlices.discover &&
      !discoverSeedRunId &&
      !data.recommendation_run_id &&
      workspaceDiscoverBooks.some((book) => book.status === "recommended")
    ) {
      const trackedUrl = new URL(window.location.href);
      trackedUrl.searchParams.set("view", "discover");
      void goto(trackedUrl, { replace: true, reset: false, refreshAll: true });
    }
  }
  function openStartedSeriesInView(
    targetView: "discover" | "saved",
    seriesName: string,
  ) {
    const cleaned = seriesName.trim();
    if (!cleaned) return;
    clearFiltersForView(targetView);
    go(targetView);
    setSearchForView(targetView, cleaned);
  }
  function openUnreadCountriesInDiscover() {
    recommendationsImmediate = false;
    digestMode = false;
    discoverCountry = "";
    discoverCountryFamiliarity = "new_countries";
    go("discover");
    syncViewFilterUrl("discover", {
      country: "",
      countryFamiliarity: "new_countries",
    });
  }
  function handleChallengePromptSearch(
    targetView: "discover" | "saved",
    promptTitle: string,
  ) {
    const cleaned = promptTitle.trim();
    if (!cleaned) return;
    clearFiltersForView(targetView);
    go(targetView);
    setSearchModeForView(targetView, "semantic");
    setSearchForView(targetView, cleaned);
  }
  function go(view: View, nextDecisionFilter?: DecisionFilter) {
    if (restoreFenced && view !== "settings") {
      activeView = "settings";
      if (typeof window !== "undefined" && !ResolvedSettingsView) {
        void requestSettingsView({ clearError: true });
      }
      return;
    }
    urlNavigation.go(view, nextDecisionFilter);
    ensureDiscoverRunLoaded();
  }
  function onHomeClick(event: MouseEvent) {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    event.preventDefault();
    if (restoreFenced) {
      activeView = "settings";
      if (!ResolvedSettingsView) {
        void requestSettingsView({ clearError: true });
      } else {
        backupRecoverySection?.focus();
      }
      return;
    }
    urlNavigation.goHome();
    ensureDiscoverRunLoaded();
  }
  async function jumpToSettingsSection(sectionId: SettingsSectionId) {
    go("settings");
    await requestSettingsView({
      clearError: true,
      focusSectionId: sectionId,
    });
  }
  async function goToLibrarrSettings() {
    await jumpToSettingsSection("librarr-settings");
  }
  async function goToExternalLinksSettings() {
    await jumpToSettingsSection("external-links-settings");
  }
  async function goToCsvImportSettings() {
    await jumpToSettingsSection("csv-import-settings");
  }
  async function goToPersonalTagsSettings() {
    await jumpToSettingsSection("personal-tags-settings");
  }

  let readingHistoryDuplicateOpenVersion = $state(0);

  function openFindDuplicatesInReadingHistory() {
    go("decisions", "read");
    readingHistoryDuplicateOpenVersion += 1;
    requestReadingHistoryPanel({ clearError: true });
  }

  function handlePersonalTagsMutated(
    mutation:
      | { kind: "rename"; result: TagRenameResult }
      | { kind: "delete"; result: TagDeleteResult },
  ) {
    const transformTags = (tags: readonly string[] | undefined | null) =>
      mutation.kind === "rename"
        ? replacePersonalTagInList(
            tags,
            mutation.result.from_tag,
            mutation.result.to_tag,
          )
        : removePersonalTag(tags, mutation.result.tag);

    const mapBookTags = (book: PageBook): PageBook => {
      const current = Array.isArray(book.tags) ? book.tags : [];
      if (current.length === 0) return book;
      const updated = transformTags(current);
      const changed =
        updated.length !== current.length ||
        updated.some((tag, index) => tag !== current[index]);
      return changed ? { ...book, tags: updated } : book;
    };

    workspaceShortlistBooks = workspaceShortlistBooks.map(mapBookTags);
    workspaceDiscoverBooks = workspaceDiscoverBooks.map(mapBookTags);
    workspaceDecisions = workspaceDecisions.map(mapBookTags);
    additionalDiscoverBooks = additionalDiscoverBooks.map(mapBookTags);
    additionalDecisionBooks = additionalDecisionBooks.map(mapBookTags);
    queriedDecisionBooks = queriedDecisionBooks.map(mapBookTags);
    if (detachedBooks.size > 0) {
      const nextDetached = new Map<number, PageBook>();
      for (const [id, book] of detachedBooks.entries()) {
        nextDetached.set(id, mapBookTags(book));
      }
      detachedBooks = nextDetached;
    }
    if (Object.keys(bookTagsOverrides).length > 0) {
      const nextOverrides: Record<number, string[]> = {};
      for (const [key, value] of Object.entries(bookTagsOverrides)) {
        nextOverrides[Number(key)] = transformTags(value);
      }
      bookTagsOverrides = nextOverrides;
    }

    transformCachedReadingHistoryTags(readingHistoryCacheKey, transformTags);

    const nextPresets = normalizeSavedFilterPresets(
      mutation.result.saved_filter_presets,
    );
    workspaceProfile = {
      ...workspaceProfile,
      saved_filter_presets: nextPresets,
    };

    if (savedSelectedTags.length > 0 || savedExcludedTags.length > 0) {
      const nextRawIncluded =
        mutation.kind === "rename"
          ? replacePersonalTagInList(
              savedSelectedTags,
              mutation.result.from_tag,
              mutation.result.to_tag,
            )
          : removePersonalTag(savedSelectedTags, mutation.result.tag);
      const nextRawExcluded =
        mutation.kind === "rename"
          ? replacePersonalTagInList(
              savedExcludedTags,
              mutation.result.from_tag,
              mutation.result.to_tag,
            )
          : removePersonalTag(savedExcludedTags, mutation.result.tag);
      const normalized = normalizePersonalTagFilterLists(
        nextRawIncluded,
        nextRawExcluded,
      );
      if (
        !arePersonalTagListsEqual(savedSelectedTags, normalized.tags) ||
        !arePersonalTagListsEqual(savedExcludedTags, normalized.excludeTags)
      ) {
        savedSelectedTags = normalized.tags;
        savedExcludedTags = normalized.excludeTags;
        syncViewFilterUrl("saved", {
          tags: savedSelectedTags,
          excludeTags: savedExcludedTags,
        });
      }
    }

    if (customListsLoaded || customListsLoading || shortlistPanel === "lists") {
      customListsLoaded = false;
      void loadCustomLists(true);
    }
  }
  async function goToFollowedAuthorsSettings() {
    await jumpToSettingsSection("followed-authors-settings");
  }
  async function goToMutedGenresSettings() {
    await jumpToSettingsSection("muted-genres-settings");
  }
  async function goToEmbeddingSettings() {
    await jumpToSettingsSection("embedding-settings");
  }
  function announceActionError(message: string) {
    notifications.announceError(message);
  }

  function announceActionSuccess(message: string) {
    notifications.announceSuccess(message);
  }

  function positionReadMenu(
    node: HTMLElement,
    initial: { open: boolean; panelId: string },
  ) {
    let current = initial;
    let observer: ResizeObserver | null = null;
    let listening = false;

    const syncPosition = () => {
      if (!current.open || typeof window === "undefined") return;
      const panelEl =
        (document.getElementById(current.panelId) as HTMLElement | null) ??
        node.closest<HTMLElement>('[role="dialog"]');
      if (!panelEl) return;
      const siteHeaderEl = document.querySelector<HTMLElement>(
        '[data-sticky-shell] > header',
      );
      const mobileNavEl = document.querySelector<HTMLElement>(
        '[data-sticky-shell] > nav[aria-label="Mobile navigation"]',
      );
      const triggerEl = Array.from(
        document.querySelectorAll<HTMLElement>(
          "[data-popover-root] > button[aria-controls]",
        ),
      ).find((btn) => btn.getAttribute("aria-controls") === current.panelId);
      if (!triggerEl) return;

      const vw = window.innerWidth;
      const vh = window.innerHeight;
      let headerBottom = 0;
      if (siteHeaderEl) {
        const headerPos = getComputedStyle(siteHeaderEl).position;
        if (headerPos === "sticky" || headerPos === "fixed") {
          headerBottom = Math.max(0, siteHeaderEl.getBoundingClientRect().bottom);
        }
      }
      const minTop = Math.max(8, Math.ceil(headerBottom + 8));

      let bottomLimit = vh;
      if (mobileNavEl) {
        const navStyle = getComputedStyle(mobileNavEl);
        if (navStyle.display !== "none") {
          bottomLimit = Math.min(
            vh,
            Math.max(0, mobileNavEl.getBoundingClientRect().top),
          );
        }
      }
      const maxBottom = Math.max(minTop + 80, Math.floor(bottomLimit - 8));
      panelEl.style.maxHeight = `${Math.max(80, maxBottom - minTop)}px`;

      const triggerRect = triggerEl.getBoundingClientRect();
      const panelRect = panelEl.getBoundingClientRect();
      const panelWidth = panelRect.width || Math.min(224, Math.max(160, vw - 32));
      const panelHeight = panelRect.height || 104;

      const rawLeft = triggerRect.right - panelWidth;
      const clampedLeft = Math.min(
        Math.max(8, Math.round(rawLeft)),
        Math.max(8, Math.floor(vw - panelWidth - 8)),
      );

      const GAP = 8;
      const aboveTop = triggerRect.top - GAP - panelHeight;
      const belowTop = Math.max(minTop, triggerRect.bottom + GAP);
      const spaceAbove = triggerRect.top - GAP - minTop;
      const spaceBelow = maxBottom - (triggerRect.bottom + GAP);

      let nextTop: number;
      if (aboveTop >= minTop) {
        nextTop = Math.round(aboveTop);
      } else if (belowTop + panelHeight <= maxBottom || spaceBelow >= spaceAbove) {
        nextTop = Math.round(
          Math.min(belowTop, Math.max(minTop, maxBottom - panelHeight)),
        );
      } else {
        nextTop = Math.round(
          Math.max(minTop, Math.min(aboveTop, maxBottom - panelHeight)),
        );
      }

      panelEl.style.left = `${clampedLeft}px`;
      panelEl.style.top = `${nextTop}px`;
    };

    const detach = () => {
      observer?.disconnect();
      observer = null;
      if (listening && typeof window !== "undefined") {
        window.removeEventListener("resize", syncPosition);
        window.removeEventListener("scroll", syncPosition, true);
        listening = false;
      }
    };

    const syncLifecycle = () => {
      if (!current.open || typeof window === "undefined") {
        detach();
        return;
      }
      syncPosition();
      queueMicrotask(syncPosition);
      if (!listening) {
        window.addEventListener("resize", syncPosition);
        window.addEventListener("scroll", syncPosition, true);
        listening = true;
      }
      if (!observer && typeof ResizeObserver !== "undefined") {
        observer = new ResizeObserver(syncPosition);
        const panelEl =
          (document.getElementById(current.panelId) as HTMLElement | null) ??
          node.closest<HTMLElement>('[role="dialog"]');
        const siteHeaderEl = document.querySelector<HTMLElement>(
          '[data-sticky-shell] > header',
        );
        const mobileNavEl = document.querySelector<HTMLElement>(
          '[data-sticky-shell] > nav[aria-label="Mobile navigation"]',
        );
        if (panelEl) observer.observe(panelEl);
        if (siteHeaderEl) observer.observe(siteHeaderEl);
        if (mobileNavEl) observer.observe(mobileNavEl);
      }
    };

    syncLifecycle();

    return {
      update(next: { open: boolean; panelId: string }) {
        current = next;
        syncLifecycle();
      },
      destroy() {
        detach();
      },
    };
  }


  function withPending(key: string, add: boolean) {
    const next = new Set(pendingActions);
    if (add) next.add(key);
    else next.delete(key);
    pendingActions = next;
  }

  function getPendingBookOverrideIds(): ReadonlySet<number> {
    if (pendingActions.size === 0) return new Set();
    const ids = new Set<number>();
    for (const rawKey of Object.keys(bookStatusOverrides)) {
      const id = Number(rawKey);
      if (Number.isInteger(id) && id > 0) ids.add(id);
    }
    return ids;
  }

  const TRIAGE_KEY_PATTERN = /^(save|pass|later|restore|import)-(\d+)$/;
  type CardFocusSnapshot = {
    bookId: number | null;
    cardIndex: number;
    action: string | null;
  };
  let markReadFocusSnapshot: CardFocusSnapshot | null = null;
  let librarrFocusSnapshot: CardFocusSnapshot | null = null;
  let lastCardActionFocusSnapshot: CardFocusSnapshot | null = null;

  function isFocusLost(): boolean {
    return typeof document !== "undefined" && isDocumentFocusLost(document);
  }

  function getActiveBookCards(): HTMLElement[] {
    if (typeof document === "undefined") return [];
    return Array.from(
      document.querySelectorAll<HTMLElement>("[data-book-card]"),
    ).filter((card) =>
      Array.from(card.querySelectorAll<HTMLElement>("[data-card-action]")).some(
        (control) => isFocusableTarget(control),
      ),
    );
  }

  function captureCardFocusSnapshot(
    origin?: Element | null,
    fallbackBookId?: number | null,
  ): CardFocusSnapshot | null {
    if (typeof document === "undefined") return null;
    const activeCards = getActiveBookCards();
    const sourceEl =
      origin instanceof Element
        ? origin
        : document.activeElement instanceof Element
          ? document.activeElement
          : null;
    const actionEl = sourceEl?.closest<HTMLElement>("[data-card-action]") ?? null;
    const action =
      actionEl?.dataset.cardAction ??
      (sourceEl?.closest('[id^="read-menu-panel-"]') ? "read-menu" : null);
    const cardEl =
      sourceEl?.closest<HTMLElement>("[data-book-card]") ??
      (fallbackBookId != null
        ? activeCards.find(
            (card) => Number(card.dataset.bookCard) === fallbackBookId,
          ) ?? null
        : null);
    if (!cardEl) return null;
    const parsedId = Number(cardEl.dataset.bookCard);
    const cardIndex = activeCards.indexOf(cardEl);
    return {
      bookId: Number.isInteger(parsedId) ? parsedId : (fallbackBookId ?? null),
      cardIndex: cardIndex >= 0 ? cardIndex : 0,
      action,
    };
  }

  function cardActionTargets(
    card: ParentNode | null | undefined,
    preferredAction?: string | null,
  ): FocusTarget[] {
    if (!card) return [];
    const targets: FocusTarget[] = [];
    if (preferredAction) {
      targets.push(
        card.querySelector<HTMLElement>(`[data-card-action="${preferredAction}"]`),
      );
    }
    for (const primary of ["save", "mark-read", "restore"]) {
      if (primary !== preferredAction) {
        targets.push(
          card.querySelector<HTMLElement>(`[data-card-action="${primary}"]`),
        );
      }
    }
    targets.push(
      ...Array.from(card.querySelectorAll<HTMLElement>("[data-card-action]")),
    );
    return targets;
  }

  function resolveCardHandoffTargets(
    snapshot: CardFocusSnapshot | null,
    options: { includeReadMenuTrigger?: boolean; preferPrimaryAction?: boolean } = {},
  ): FocusTarget[] {
    const targets: FocusTarget[] = [];
    if (typeof document === "undefined") return targets;
    const activeCards = getActiveBookCards();
    const preferredAction = options.preferPrimaryAction
      ? null
      : (snapshot?.action ?? null);

    if (options.includeReadMenuTrigger && snapshot?.bookId != null) {
      targets.push(`button[aria-controls="read-menu-panel-${snapshot.bookId}"]`);
    }

    if (snapshot?.bookId != null) {
      const sameCard = activeCards.find(
        (card) => Number(card.dataset.bookCard) === snapshot.bookId,
      );
      if (sameCard) {
        targets.push(...cardActionTargets(sameCard, preferredAction));
      }
    }

    if (activeCards.length > 0) {
      const clampedIndex = Math.min(
        Math.max(0, snapshot?.cardIndex ?? 0),
        activeCards.length - 1,
      );
      targets.push(...cardActionTargets(activeCards[clampedIndex], preferredAction));
    }

    targets.push("[data-view-heading]");
    return targets;
  }

  function resolveMarkReadFallback(): FocusTarget[] {
    return resolveCardHandoffTargets(markReadFocusSnapshot, {
      includeReadMenuTrigger: true,
      preferPrimaryAction: markReadFocusSnapshot?.action === "read-menu",
    });
  }

  function resolveLibrarrFallback(): FocusTarget[] {
    const targets: FocusTarget[] = [];
    if (typeof document !== "undefined" && librarrFocusSnapshot?.bookId != null) {
      targets.push(
        `[data-book-card="${librarrFocusSnapshot.bookId}"] [data-card-action="librarr"]`,
      );
    }
    targets.push(...resolveCardHandoffTargets(librarrFocusSnapshot));
    return targets;
  }

  function restoreLibrarrTriggerFocus(bookId: number) {
    if (typeof document === "undefined") return;
    resolveFocusTarget([
      librarrOpener,
      `[data-book-card="${bookId}"] [data-card-action="librarr"]`,
      ...resolveLibrarrFallback(),
    ])?.focus({ preventScroll: true });
  }

  function restoreMarkReadTriggerFocus() {
    if (typeof document === "undefined") return;
    resolveFocusTarget([markReadOpener, ...resolveMarkReadFallback()])?.focus({
      preventScroll: true,
    });
  }

  function restoreAuthorModalTriggerFocus(opener: Element | null) {
    if (typeof document === "undefined") return;
    resolveFocusTarget([
      opener,
      "[data-author-modal-chunk-error] button",
      ...resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
      "[data-view-heading]",
    ])?.focus({ preventScroll: true });
  }

  function resolveUndoFocusTargets(
    restoredIds: readonly number[],
    preUndoSnapshot: CardFocusSnapshot | null,
  ): FocusTarget[] {
    const targets: FocusTarget[] = [];
    if (typeof document !== "undefined") {
      const activeCards = getActiveBookCards();
      for (const id of restoredIds) {
        const restoredCard = activeCards.find(
          (card) => Number(card.dataset.bookCard) === id,
        );
        if (restoredCard) {
          targets.push(...cardActionTargets(restoredCard, null));
        }
      }
    }
    targets.push(
      ...resolveCardHandoffTargets(preUndoSnapshot, { preferPrimaryAction: true }),
    );
    return targets;
  }

  function dismissUndoNotification(key?: string) {
    notifications.dismissUndo(key);
    void tick().then(() => {
      if (!isFocusLost()) return;
      resolveFocusTarget(
        resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
      )?.focus({ preventScroll: true });
    });
  }

  type CommitDeltaOptions = {
    skipRefill?: boolean;
    focusSnapshot?: CardFocusSnapshot | null;
    recordBufferedDelta?: boolean;
    sliceRunIds?: ReadonlyMap<number, SliceRecommendationRunIds>;
    reconcileUnknownShortlist?: boolean;
  };

  function countCommittedDiscoverSliceBooks(): number {
    if (digestRequested) return activeDigestReviewBooks.length;
    let items: PageBook[];
    if (hasActiveDiscoverFilter) {
      if (filteredDiscoverLoadedKey !== activeDiscoverFilterKey) {
        return 0;
      }
      items = filteredDiscoverBooks.filter(
        (book) =>
          book.status === "recommended" &&
          !isAuthorMuted(book.author, mutedAuthorKeys) &&
          !isBookSeriesMuted(book, mutedSeriesMap) &&
          !isBookGenreMuted(book, mutedGenreKeys) &&
          !isBookHiddenByContentWarnings(book) &&
          matchesBookFilter(
            book,
            discoverSearch,
            discoverGenres,
            effectiveDiscoverSourceId,
            discoverExcludedGenres,
            discoverPublishedAfter,
            discoverPublishedBefore,
            discoverLength,
            discoverSeriesMode,
            discoverAuthorFamiliarity,
            discoverReleaseStatus,
          ),
      );
    } else {
      const seen = new Set<number>();
      items = [];
      for (const book of [...workspaceDiscoverBooks, ...additionalDiscoverBooks]) {
        if (seen.has(book.id)) continue;
        seen.add(book.id);
        if (
          book.status === "recommended" &&
          !isAuthorMuted(book.author, mutedAuthorKeys) &&
          !isBookSeriesMuted(book, mutedSeriesMap) &&
          !isBookGenreMuted(book, mutedGenreKeys) &&
          !isBookHiddenByContentWarnings(book)
        ) {
          items.push(book);
        }
      }
    }
    return digestVisible
      ? items.filter((book) => book.score >= digestSettings.minimum_score).length
      : items.length;
  }

  function countCommittedDecisionSliceBooks(): number {
    if (decisionFilter === "read") return 0;
    const matchesTab = (book: PageBook) =>
      (decisionFilter === "waiting"
        ? isBookDeferred(book)
        : ["rejected", "maybe_later", "dnf"].includes(book.status) &&
          (decisionFilter === "all" || book.status === decisionFilter)) &&
      matchesBookFilter(book, decisionsSearch, decisionsGenre);
    if (isQueriedDecisionMode) {
      if (queriedDecisionLoadedKey !== activeDecisionQueryKey) {
        return 0;
      }
      return queriedDecisionBooks.filter(matchesTab).length;
    }
    const seen = new Set<number>();
    let count = 0;
    for (const book of [...workspaceDecisions, ...additionalDecisionBooks]) {
      if (seen.has(book.id)) continue;
      seen.add(book.id);
      if (
        book.status === "rejected" ||
        book.status === "maybe_later" ||
        book.status === "dnf"
      ) {
        count += 1;
      }
    }
    return count;
  }

  function refillDrainedActiveSlice(focusSnapshot?: CardFocusSnapshot | null) {
    if (typeof window === "undefined") return;
    if (activeView === "discover" && !digestVisible) {
      const filterReady =
        !hasActiveDiscoverFilter ||
        filteredDiscoverLoadedKey === activeDiscoverFilterKey;
      if (
        filterReady &&
        shouldRefillDrainedSlice({
          loadedCount: countCommittedDiscoverSliceBooks(),
          visibleCount: discoverViewVisibleBooks.length,
          hasMore: effectiveDiscoverHasMore,
          loading: discoverLoading || discoverSessionStarting,
          pending: filteredDiscoverPending,
          loadError: discoverLoadError,
          hydrated: hydratedSlices.discover,
          hasUncommittedOverrides: hasUncommittedBookStatusOverrides,
        })
      ) {
        void loadMoreDiscover({ autoRefill: true, focusSnapshot });
      }
      return;
    }
    if (activeView === "decisions" && decisionFilter !== "read") {
      const queriedReady =
        !isQueriedDecisionMode ||
        queriedDecisionLoadedKey === activeDecisionQueryKey;
      if (
        queriedReady &&
        shouldRefillDrainedSlice({
          loadedCount: countCommittedDecisionSliceBooks(),
          visibleCount: decisionBooks.length,
          hasMore: decisionsHasMore,
          loading: decisionsLoading,
          pending: queriedDecisionPending,
          loadError: decisionsLoadError,
          hydrated: hydratedSlices.decisions,
          hasUncommittedOverrides: hasUncommittedBookStatusOverrides,
        })
      ) {
        void loadMoreDecisions({ autoRefill: true, focusSnapshot });
      }
    }
  }

  function commitBookStatusDeltas(
    updates: readonly BookStatusDelta[],
    fallbackSnapshots?: ReadonlyMap<number, PageBook>,
    commitOptions?: CommitDeltaOptions,
  ): number[] {
    if (!updates.length) return [];
    const nextCheckedOverrides = { ...checkedBookStatusOverrides };
    for (const update of updates) {
      if (typeof update.id === "number" && typeof update.status === "string") {
        nextCheckedOverrides[update.id] = update.status;
      }
    }
    checkedBookStatusOverrides = nextCheckedOverrides;
    const snapshots = new Map<number, PageBook>();
    const sliceRunIds = commitOptions?.sliceRunIds ?? new Map();
    for (const [id, snap] of undoBookSnapshots.entries()) {
      snapshots.set(id, snap.book);
    }
    if (fallbackSnapshots) {
      for (const [id, book] of fallbackSnapshots.entries()) {
        if (!snapshots.has(id)) snapshots.set(id, book);
      }
    }
    const existingBookIds = new Set<number>();
    for (const list of [
      workspaceDiscoverBooks,
      workspaceShortlistBooks,
      workspaceDecisions,
      workspaceDigestBooks ?? [],
      additionalDiscoverBooks,
      additionalDecisionBooks,
      filteredDiscoverBooks,
      queriedDecisionBooks,
    ]) {
      for (const book of list) {
        existingBookIds.add(book.id);
      }
    }
    for (const id of detachedBooks.keys()) {
      existingBookIds.add(id);
    }
    const unknownShortlistWithoutSnapshotIds = new Set<number>();
    for (const update of updates) {
      if (
        (update.status === "saved" || update.status === "imported") &&
        !existingBookIds.has(update.id) &&
        !snapshots.has(update.id)
      ) {
        unknownShortlistWithoutSnapshotIds.add(update.id);
      }
    }
    const currentShortlistTotalBeforeDelta = shortlistTotalCount;
    const beforeUnfilteredRecommended = countDistinctStatusBooks(
      [workspaceDiscoverBooks, additionalDiscoverBooks],
      (status) => status === "recommended",
    );
    const beforeFilteredRecommended = countDistinctStatusBooks(
      [filteredDiscoverBooks],
      (status) => status === "recommended",
    );
    const nonRecommendedUnfilteredCursor = Math.max(
      0,
      unfilteredDiscoverOffset - beforeUnfilteredRecommended,
    );
    const nonRecommendedFilteredCursor = Math.max(
      0,
      filteredDiscoverOffset - beforeFilteredRecommended,
    );
    const hasLoadedActiveFilter =
      hasActiveDiscoverFilter &&
      filteredDiscoverLoadedKey !== "" &&
      filteredDiscoverLoadedKey === activeDiscoverFilterKey;
    const enrichedUpdates = updates.map((update) => {
      if (
        (update.status === "saved" || update.status === "imported") &&
        update.saved_at === undefined &&
        bookSavedAtOverrides[update.id] !== undefined
      ) {
        return { ...update, saved_at: bookSavedAtOverrides[update.id] };
      }
      if (
        update.status !== "saved" &&
        update.status !== "imported" &&
        update.saved_at === undefined &&
        bookSavedAtOverrides[update.id] !== undefined
      ) {
        return { ...update, saved_at: null };
      }
      return update;
    });
    const applied = applyBookStatusDeltas(
      {
        serverBooks: workspaceDiscoverBooks,
        serverShortlistBooks: workspaceShortlistBooks,
        serverDecisions: workspaceDecisions,
        digestReviewBooks: workspaceDigestBooks ?? [],
        additionalDiscoverBooks,
        additionalDecisionBooks,
        filteredDiscoverBooks,
        queriedDecisionBooks,
        detachedBooks,
      },
      enrichedUpdates,
      {
        fallbackSnapshots: snapshots,
        ...(sliceRunIds.size > 0 ? { sliceRunIds } : {}),
        activeFilteredKey: filteredDiscoverLoadedKey,
        hasLoadedActiveFilter,
        activeFilterMatcher: (candidate) =>
          matchesBookFilter(
            candidate,
            discoverSearch,
            discoverGenres,
            effectiveDiscoverSourceId,
            discoverExcludedGenres,
            discoverPublishedAfter,
            discoverPublishedBefore,
            discoverLength,
            discoverSeriesMode,
            discoverAuthorFamiliarity,
            discoverReleaseStatus,
          ),
        queriedDecisionApiStatus: activeDecisionApiStatus,
        hasLoadedQueriedDecisions: queriedDecisionLoadedKey !== "",
        queriedDecisionMatcher: (candidate) =>
          matchesBookFilter(candidate, decisionsSearch, decisionsGenre),
      },
    );
    workspaceDiscoverBooks = applied.serverBooks;
    workspaceShortlistBooks = applied.serverShortlistBooks;
    workspaceDecisions = applied.serverDecisions;
    if (Array.isArray(workspaceDigestBooks)) {
      workspaceDigestBooks = applied.digestReviewBooks;
    }
    additionalDiscoverBooks = applied.additionalDiscoverBooks;
    additionalDecisionBooks = applied.additionalDecisionBooks;
    filteredDiscoverBooks = applied.filteredDiscoverBooks;
    queriedDecisionBooks = applied.queriedDecisionBooks;
    detachedBooks = applied.detachedBooks;
    unfilteredDiscoverOffset =
      applied.unfilteredDiscoverOffset + nonRecommendedUnfilteredCursor;
    unfilteredDecisionOffset = applied.unfilteredDecisionOffset;
    if (filteredDiscoverLoadedKey !== "") {
      filteredDiscoverOffset =
        applied.filteredDiscoverOffset + nonRecommendedFilteredCursor;
    }
    if (queriedDecisionLoadedKey !== "") {
      queriedDecisionOffset = applied.queriedDecisionOffset;
    }
    discoverSession.recordCommittedDeltas(updates, snapshots, sliceRunIds);
    if (
      commitOptions?.reconcileUnknownShortlist !== false &&
      unknownShortlistWithoutSnapshotIds.size > 0
    ) {
      if (hydratedSlices.saved) {
        hydratedSlices = { ...hydratedSlices, saved: false };
        workspaceShortlistCount =
          currentShortlistTotalBeforeDelta +
          unknownShortlistWithoutSnapshotIds.size;
        baselineShortlistIds = collectCommittedShortlistIds();
      } else {
        workspaceShortlistCount += unknownShortlistWithoutSnapshotIds.size;
      }
    }
    const cleanedOverrides = { ...bookStatusOverrides };
    let overridesChanged = false;
    for (const item of updates) {
      if (item.id in cleanedOverrides) {
        delete cleanedOverrides[item.id];
        overridesChanged = true;
      }
    }
    if (overridesChanged) {
      bookStatusOverrides = cleanedOverrides;
    }
    // Committed data replaces the optimistic DNF guess, which would otherwise
    // keep masking later stopping notes and return dates.
    if (updates.some((item) => item.id in bookDnfOverrides)) {
      const cleanedDnf = { ...bookDnfOverrides };
      for (const item of updates) delete cleanedDnf[item.id];
      bookDnfOverrides = cleanedDnf;
    }
    pruneShortlistPositionOverrides(updates.map((item) => item.id));
    if (!commitOptions?.skipRefill) {
      refillDrainedActiveSlice(
        commitOptions?.focusSnapshot ?? lastCardActionFocusSnapshot,
      );
    }
    return applied.unknownBookIds;
  }

  function pruneShortlistPositionOverrides(ids: Iterable<number>) {
    let changed = false;
    let draftsChanged = false;
    const next = { ...bookShortlistPositionOverrides };
    const nextDrafts = { ...shortlistPositionDrafts };
    for (const id of ids) {
      if (id in next) {
        delete next[id];
        changed = true;
      }
      if (id in nextDrafts) {
        delete nextDrafts[id];
        draftsChanged = true;
      }
    }
    if (changed) {
      bookShortlistPositionOverrides = next;
    }
    if (draftsChanged) {
      shortlistPositionDrafts = nextDrafts;
    }
  }

  function applyShortlistPositions(
    positions: ReadonlyArray<{ id: number; shortlist_position: number | null }>,
  ) {
    if (!positions.length) return;
    const posById = new Map<number, number | null>();
    for (const entry of positions) {
      if (Number.isInteger(entry.id) && entry.id > 0) {
        posById.set(entry.id, normalizeShortlistPosition(entry.shortlist_position));
      }
    }
    if (!posById.size) return;
    const patchSlice = (list: PageBook[]): PageBook[] => {
      let changed = false;
      const next = list.map((book) => {
        if (!posById.has(book.id)) return book;
        const nextPos = posById.get(book.id) ?? null;
        if ((book.shortlist_position ?? null) === nextPos) return book;
        changed = true;
        return { ...book, shortlist_position: nextPos };
      });
      return changed ? next : list;
    };
    workspaceDiscoverBooks = patchSlice(workspaceDiscoverBooks);
    workspaceShortlistBooks = patchSlice(workspaceShortlistBooks);
    workspaceDecisions = patchSlice(workspaceDecisions);
    if (Array.isArray(workspaceDigestBooks)) {
      workspaceDigestBooks = patchSlice(workspaceDigestBooks);
    }
    additionalDiscoverBooks = patchSlice(additionalDiscoverBooks);
    additionalDecisionBooks = patchSlice(additionalDecisionBooks);
    filteredDiscoverBooks = patchSlice(filteredDiscoverBooks);
    queriedDecisionBooks = patchSlice(queriedDecisionBooks);
    if (detachedBooks.size > 0) {
      let detachedChanged = false;
      const nextDetached = new Map(detachedBooks);
      for (const [bookId, book] of nextDetached.entries()) {
        if (!posById.has(bookId)) continue;
        const nextPos = posById.get(bookId) ?? null;
        if ((book.shortlist_position ?? null) === nextPos) continue;
        nextDetached.set(bookId, { ...book, shortlist_position: nextPos });
        detachedChanged = true;
      }
      if (detachedChanged) {
        detachedBooks = nextDetached;
      }
    }
    pruneShortlistPositionOverrides(posById.keys());
  }

  function applyActionDelta(
    delta: ActionDeltaPayload | undefined,
    fallbackSnapshots?: ReadonlyMap<number, PageBook>,
    commitOptions?: CommitDeltaOptions,
  ): number[] {
    if (!delta) return [];
    let unknownBookIds: number[] = [];
    if (
      (commitOptions?.recordBufferedDelta ?? true) &&
      workspaceRefreshDepth > 0
    ) {
      bufferedRefreshDeltas.push(delta);
    }
    if (delta.read) {
      const candidateId = delta.read.candidate_id;
      const knownBook =
        (candidateId !== undefined
          ? fallbackSnapshots?.get(candidateId) ??
            allBooks.find((item) => item.id === candidateId)
          : undefined) ?? markReadBook;
      const resolvedRead: ReadHistoryDelta = {
        ...delta.read,
        title: delta.read.title || knownBook?.title || "",
        author: delta.read.author || knownBook?.author || "",
      };
      if (resolvedRead.title) {
        const appliedRead = applyReadHistoryDelta({
          history: workspaceHistory,
          readCount: workspaceReadCount,
          delta: resolvedRead,
        });
        workspaceHistory = appliedRead.history;
        workspaceReadCount = appliedRead.readCount;
      }
      if (customListsLoaded || shortlistPanel === "lists") {
        void loadCustomLists(true);
      }
      void loadBookRelationships();
    }
    if (delta.books?.length) {
      unknownBookIds = commitBookStatusDeltas(delta.books, fallbackSnapshots, {
        ...commitOptions,
        skipRefill: true,
      });
    }
    if (delta.shortlistPositions?.length) {
      applyShortlistPositions(delta.shortlistPositions);
    }
    if (Array.isArray(delta.readingChallenges)) {
      workspaceReadingChallenges = delta.readingChallenges;
    }
    if (Array.isArray(delta.challengeShortlistBooks)) {
      workspaceChallengeShortlistBooks = delta.challengeShortlistBooks;
    }
    if (delta.sourceUpsert && !delta.sourceUpsert.is_default) {
      const upserted = delta.sourceUpsert;
      const exists = workspaceSources.some((source) => source.id === upserted.id);
      workspaceSources = exists
        ? workspaceSources.map((source) =>
            source.id === upserted.id ? upserted : source,
          )
        : [...workspaceSources, upserted];
    }
    if (delta.sourceUpserts?.length) {
      const upsertById = new Map<number, PageSource>();
      for (const upserted of delta.sourceUpserts) {
        if (!upserted.is_default) {
          upsertById.set(upserted.id, upserted);
        }
      }
      if (upsertById.size > 0) {
        const seenIds = new Set<number>();
        const updated = workspaceSources.map((source) => {
          const replacement = upsertById.get(source.id);
          if (replacement) {
            seenIds.add(source.id);
            return replacement;
          }
          return source;
        });
        for (const [id, replacement] of upsertById) {
          if (!seenIds.has(id)) {
            updated.push(replacement);
          }
        }
        workspaceSources = updated;
      }
    }
    if (delta.sourcePatch) {
      const patch = delta.sourcePatch;
      workspaceSources = workspaceSources.map((source) =>
        source.id === patch.id
          ? {
              ...source,
              ...patch,
              ...(typeof patch.name === "string" ? { label: patch.name } : {}),
            }
          : source,
      );
    }
    const toggleDeltas = [
      ...(delta.sourceToggle ? [delta.sourceToggle] : []),
      ...(delta.sourceToggles ?? []),
    ];
    if (toggleDeltas.length > 0) {
      let updatedSlices = {
        serverBooks: workspaceDiscoverBooks,
        serverShortlistBooks: workspaceShortlistBooks,
        serverDecisions: workspaceDecisions,
        digestReviewBooks: workspaceDigestBooks ?? [],
        additionalDiscoverBooks,
        additionalDecisionBooks,
        filteredDiscoverBooks,
        queriedDecisionBooks,
        detachedBooks,
      };
      for (const toggleDelta of toggleDeltas) {
        updatedSlices = applySourceEnabledToBookSlices(updatedSlices, {
          id: toggleDelta.id,
          enabled: Boolean(toggleDelta.enabled),
          isDefault: toggleDelta.isDefault,
        });
      }
      workspaceDiscoverBooks = updatedSlices.serverBooks;
      workspaceShortlistBooks = updatedSlices.serverShortlistBooks;
      workspaceDecisions = updatedSlices.serverDecisions;
      if (Array.isArray(workspaceDigestBooks)) {
        workspaceDigestBooks = updatedSlices.digestReviewBooks;
      }
      additionalDiscoverBooks = updatedSlices.additionalDiscoverBooks;
      additionalDecisionBooks = updatedSlices.additionalDecisionBooks;
      filteredDiscoverBooks = updatedSlices.filteredDiscoverBooks;
      queriedDecisionBooks = updatedSlices.queriedDecisionBooks;
      detachedBooks = updatedSlices.detachedBooks;
    }
    if (delta.candidateEligibility?.length) {
      const updatedSlices = applyCandidateEligibilityToBookSlices(
        {
          serverBooks: workspaceDiscoverBooks,
          serverShortlistBooks: workspaceShortlistBooks,
          serverDecisions: workspaceDecisions,
          digestReviewBooks: workspaceDigestBooks ?? [],
          additionalDiscoverBooks,
          additionalDecisionBooks,
          filteredDiscoverBooks,
          queriedDecisionBooks,
          detachedBooks,
        },
        delta.candidateEligibility,
      );
      workspaceDiscoverBooks = updatedSlices.serverBooks;
      workspaceShortlistBooks = updatedSlices.serverShortlistBooks;
      workspaceDecisions = updatedSlices.serverDecisions;
      if (Array.isArray(workspaceDigestBooks)) {
        workspaceDigestBooks = updatedSlices.digestReviewBooks;
      }
      additionalDiscoverBooks = updatedSlices.additionalDiscoverBooks;
      additionalDecisionBooks = updatedSlices.additionalDecisionBooks;
      filteredDiscoverBooks = updatedSlices.filteredDiscoverBooks;
      queriedDecisionBooks = updatedSlices.queriedDecisionBooks;
      detachedBooks = updatedSlices.detachedBooks;
      for (const patch of delta.candidateEligibility) {
        const snapshotEntry = undoBookSnapshots.get(patch.id);
        if (snapshotEntry) {
          undoBookSnapshots.set(patch.id, {
            ...snapshotEntry,
            book: applyCandidateEligibilityPatchToBook(snapshotEntry.book, patch),
          });
        }
      }
    }
    let prunedMutedDiscover = false;
    let addedMutedAuthor = false;
    let addedMutedSeries = false;
    let addedMutedGenre = false;
    let addedContentWarningHide = false;
    if (delta.profile) {
      const previousMutedKeys = new Set<string>([
        ...committedMutedAuthorKeys,
        ...(workspaceProfile.muted_authors ?? []).map((entry) => entry.key),
      ]);
      const previousCommittedMutedKeys = new Set(committedMutedAuthorKeys);
      const previousMutedSeriesKeys = new Set<string>([
        ...committedMutedSeriesKeys,
        ...(workspaceProfile.muted_series ?? []).map((entry) => entry.key),
      ]);
      const previousCommittedMutedSeriesKeys = new Set(committedMutedSeriesKeys);
      const previousMutedGenreKeys = new Set<string>([
        ...committedMutedGenreKeys,
        ...(workspaceProfile.muted_genres ?? []).map((entry) => entry.key),
      ]);
      const previousCommittedMutedGenreKeys = new Set(committedMutedGenreKeys);
      const previousContentWarningTermKeys = new Set<string>([
        ...committedContentWarningTermKeys,
        ...(workspaceProfile.content_warning_terms ?? []).map(
          (entry) => entry.key,
        ),
      ]);
      const previousCommittedContentWarningTermKeys = new Set(
        committedContentWarningTermKeys,
      );
      const previousCommittedContentWarningMode = committedContentWarningMode;
      workspaceProfile = {
        ...workspaceProfile,
        ...delta.profile,
        ...(Array.isArray(delta.profile.api_tokens)
          ? {
              api_tokens: delta.profile.api_tokens.filter(
                (token) =>
                  !token.revoked_at &&
                  (typeof delta.apiTokenRevokedId !== "number" ||
                    token.id !== delta.apiTokenRevokedId),
              ),
            }
          : {}),
        ...(Array.isArray(delta.profile.feed_tokens)
          ? {
              feed_tokens: delta.profile.feed_tokens.filter(
                (token) =>
                  !token.revoked_at &&
                  (typeof delta.feedTokenRevokedId !== "number" ||
                    token.id !== delta.feedTokenRevokedId),
              ),
            }
          : {}),
      };
      if (Array.isArray(delta.profile.muted_authors)) {
        const nextMutedKeys = new Set(
          delta.profile.muted_authors.map((entry) => entry.key),
        );
        let removedMutedAuthor = false;
        for (const removedKey of previousMutedKeys) {
          if (!nextMutedKeys.has(removedKey)) {
            notifications.clearUndoKey(`undo-mute-${removedKey}`);
            removedMutedAuthor = true;
          }
        }
        committedMutedAuthorKeys = nextMutedKeys;
        for (const nextKey of nextMutedKeys) {
          if (!previousCommittedMutedKeys.has(nextKey)) {
            addedMutedAuthor = true;
            break;
          }
        }
        const reconciledMutedDiscover = reconcileDiscoverMutedAuthors({
          workspaceDiscoverBooks,
          additionalDiscoverBooks,
          filteredDiscoverBooks,
          ...(Array.isArray(workspaceDigestBooks)
            ? { workspaceDigestBooks }
            : {}),
          unfilteredDiscoverOffset,
          filteredDiscoverOffset,
          filteredDiscoverLoadedKey,
          mutedKeys: buildMutedAuthorKeySet(delta.profile.muted_authors),
        });
        if (reconciledMutedDiscover.didPrune) {
          workspaceDiscoverBooks =
            reconciledMutedDiscover.workspaceDiscoverBooks;
          additionalDiscoverBooks =
            reconciledMutedDiscover.additionalDiscoverBooks;
          filteredDiscoverBooks =
            reconciledMutedDiscover.filteredDiscoverBooks;
          if (
            Array.isArray(workspaceDigestBooks) &&
            reconciledMutedDiscover.workspaceDigestBooks
          ) {
            workspaceDigestBooks =
              reconciledMutedDiscover.workspaceDigestBooks;
          }
          unfilteredDiscoverOffset =
            reconciledMutedDiscover.unfilteredDiscoverOffset;
          filteredDiscoverOffset =
            reconciledMutedDiscover.filteredDiscoverOffset;
          prunedMutedDiscover = true;
        }
        if (removedMutedAuthor) {
          filteredDiscoverLoadedKey = "";
          if (sliceHydrationErrors.discover) {
            sliceHydrationErrors = {
              ...sliceHydrationErrors,
              discover: "",
            };
          }
          if (hydratedSlices.discover) {
            hydratedSlices = { ...hydratedSlices, discover: false };
          }
        }
      }
      if (
        Array.isArray(delta.profile.followed_authors) &&
        discoverAuthorFamiliarity === "followed_authors" &&
        (filteredDiscoverLoadedKey === activeDiscoverFilterKey ||
          discoverSession.getInFlightFilterKey() === activeDiscoverFilterKey)
      ) {
        filteredDiscoverLoadedKey = "";
        if (
          activeView === "discover" &&
          hasActiveDiscoverFilter &&
          hydratedSlices.discover &&
          !discoverSessionStarting &&
          discoverRunRetryMode !== "initial" &&
          discoverRunRetryMode !== "refresh"
        ) {
          reloadFilteredDiscover();
        }
      }
      if (Array.isArray(delta.profile.muted_series)) {
        const nextMutedSeriesKeys = new Set(
          delta.profile.muted_series.map((entry) => entry.key),
        );
        for (const removedKey of previousMutedSeriesKeys) {
          if (!nextMutedSeriesKeys.has(removedKey)) {
            notifications.clearUndoKey(`undo-mute-series-${removedKey}`);
          }
        }
        committedMutedSeriesKeys = nextMutedSeriesKeys;
        for (const nextKey of nextMutedSeriesKeys) {
          if (!previousCommittedMutedSeriesKeys.has(nextKey)) {
            addedMutedSeries = true;
            break;
          }
        }
        const reconciledMutedSeriesDiscover = reconcileDiscoverMutedSeries({
          workspaceDiscoverBooks,
          additionalDiscoverBooks,
          filteredDiscoverBooks,
          ...(Array.isArray(workspaceDigestBooks)
            ? { workspaceDigestBooks }
            : {}),
          unfilteredDiscoverOffset,
          filteredDiscoverOffset,
          filteredDiscoverLoadedKey,
          mutedSeriesMap: buildMutedSeriesMap(delta.profile.muted_series),
        });
        if (reconciledMutedSeriesDiscover.didPrune) {
          workspaceDiscoverBooks =
            reconciledMutedSeriesDiscover.workspaceDiscoverBooks;
          additionalDiscoverBooks =
            reconciledMutedSeriesDiscover.additionalDiscoverBooks;
          filteredDiscoverBooks =
            reconciledMutedSeriesDiscover.filteredDiscoverBooks;
          if (
            Array.isArray(workspaceDigestBooks) &&
            reconciledMutedSeriesDiscover.workspaceDigestBooks
          ) {
            workspaceDigestBooks =
              reconciledMutedSeriesDiscover.workspaceDigestBooks;
          }
          unfilteredDiscoverOffset =
            reconciledMutedSeriesDiscover.unfilteredDiscoverOffset;
          filteredDiscoverOffset =
            reconciledMutedSeriesDiscover.filteredDiscoverOffset;
          prunedMutedDiscover = true;
        }
      }
      if (Array.isArray(delta.profile.muted_genres)) {
        const nextMutedGenreKeys = new Set(
          delta.profile.muted_genres.map((entry) => entry.key),
        );
        for (const removedKey of previousMutedGenreKeys) {
          if (!nextMutedGenreKeys.has(removedKey)) {
            notifications.clearUndoKey(`undo-mute-genre-${removedKey}`);
          }
        }
        committedMutedGenreKeys = nextMutedGenreKeys;
        for (const nextKey of nextMutedGenreKeys) {
          if (!previousCommittedMutedGenreKeys.has(nextKey)) {
            addedMutedGenre = true;
            break;
          }
        }
        const reconciledMutedGenresDiscover = reconcileDiscoverMutedGenres({
          workspaceDiscoverBooks,
          additionalDiscoverBooks,
          filteredDiscoverBooks,
          ...(Array.isArray(workspaceDigestBooks)
            ? { workspaceDigestBooks }
            : {}),
          unfilteredDiscoverOffset,
          filteredDiscoverOffset,
          filteredDiscoverLoadedKey,
          mutedGenreKeys: buildMutedGenreKeySet(delta.profile.muted_genres),
        });
        if (reconciledMutedGenresDiscover.didPrune) {
          workspaceDiscoverBooks =
            reconciledMutedGenresDiscover.workspaceDiscoverBooks;
          additionalDiscoverBooks =
            reconciledMutedGenresDiscover.additionalDiscoverBooks;
          filteredDiscoverBooks =
            reconciledMutedGenresDiscover.filteredDiscoverBooks;
          if (
            Array.isArray(workspaceDigestBooks) &&
            reconciledMutedGenresDiscover.workspaceDigestBooks
          ) {
            workspaceDigestBooks =
              reconciledMutedGenresDiscover.workspaceDigestBooks;
          }
          unfilteredDiscoverOffset =
            reconciledMutedGenresDiscover.unfilteredDiscoverOffset;
          filteredDiscoverOffset =
            reconciledMutedGenresDiscover.filteredDiscoverOffset;
          prunedMutedDiscover = true;
        }
      }
      const hasContentWarningTermsDelta = Array.isArray(
        delta.profile.content_warning_terms,
      );
      const hasContentWarningModeDelta =
        delta.profile.content_warning_mode !== undefined;
      if (hasContentWarningTermsDelta || hasContentWarningModeDelta) {
        const nextTerms = hasContentWarningTermsDelta
          ? (delta.profile.content_warning_terms ?? [])
          : (workspaceProfile.content_warning_terms ?? []);
        const nextMode = normalizeContentWarningMode(
          hasContentWarningModeDelta
            ? delta.profile.content_warning_mode
            : workspaceProfile.content_warning_mode,
        );
        const nextTermKeys = new Set(nextTerms.map((entry) => entry.key));
        let removedContentWarningTerm = false;
        for (const prevKey of previousContentWarningTermKeys) {
          if (!nextTermKeys.has(prevKey)) {
            removedContentWarningTerm = true;
            break;
          }
        }
        let addedContentWarningTerm = false;
        for (const nextKey of nextTermKeys) {
          if (!previousCommittedContentWarningTermKeys.has(nextKey)) {
            addedContentWarningTerm = true;
            break;
          }
        }
        const switchedToHide =
          previousCommittedContentWarningMode !== "hide" && nextMode === "hide";
        const relaxedContentWarningHiding =
          previousCommittedContentWarningMode === "hide" &&
          (nextMode !== "hide" || removedContentWarningTerm);

        committedContentWarningTermKeys = nextTermKeys;
        committedContentWarningMode = nextMode;

        const reconciledContentWarnings = reconcileDiscoverContentWarnings({
          workspaceDiscoverBooks,
          additionalDiscoverBooks,
          filteredDiscoverBooks,
          ...(Array.isArray(workspaceDigestBooks)
            ? { workspaceDigestBooks }
            : {}),
          unfilteredDiscoverOffset,
          filteredDiscoverOffset,
          filteredDiscoverLoadedKey,
          contentWarningTerms: nextTerms,
          contentWarningMode: nextMode,
          bookContentWarningsOverrides,
        });
        if (reconciledContentWarnings.didPrune) {
          workspaceDiscoverBooks =
            reconciledContentWarnings.workspaceDiscoverBooks;
          additionalDiscoverBooks =
            reconciledContentWarnings.additionalDiscoverBooks;
          filteredDiscoverBooks =
            reconciledContentWarnings.filteredDiscoverBooks;
          if (
            Array.isArray(workspaceDigestBooks) &&
            reconciledContentWarnings.workspaceDigestBooks
          ) {
            workspaceDigestBooks =
              reconciledContentWarnings.workspaceDigestBooks;
          }
          unfilteredDiscoverOffset =
            reconciledContentWarnings.unfilteredDiscoverOffset;
          filteredDiscoverOffset =
            reconciledContentWarnings.filteredDiscoverOffset;
          prunedMutedDiscover = true;
          if (activeView !== "discover") {
            if (
              filteredDiscoverLoadedKey !== "" &&
              filteredDiscoverHasMore &&
              !filteredDiscoverBooks.some((b) => b.status === "recommended")
            ) {
              filteredDiscoverLoadedKey = "";
            }
            if (
              hydratedSlices.discover &&
              unfilteredDiscoverHasMore &&
              !workspaceDiscoverBooks.some((b) => b.status === "recommended") &&
              !additionalDiscoverBooks.some((b) => b.status === "recommended")
            ) {
              hydratedSlices = { ...hydratedSlices, discover: false };
            }
          }
        }
        if (nextMode === "hide" && (addedContentWarningTerm || switchedToHide)) {
          addedContentWarningHide = true;
        }
        if (relaxedContentWarningHiding) {
          filteredDiscoverLoadedKey = "";
          if (sliceHydrationErrors.discover) {
            sliceHydrationErrors = {
              ...sliceHydrationErrors,
              discover: "",
            };
          }
          if (hydratedSlices.discover) {
            hydratedSlices = { ...hydratedSlices, discover: false };
          }
        }
      }
    }
    if (delta.apiTokenAdded) {
      const added = delta.apiTokenAdded;
      workspaceProfile = {
        ...workspaceProfile,
        api_tokens: [
          added,
          ...workspaceProfile.api_tokens.filter(
            (token) => !token.revoked_at && token.id !== added.id,
          ),
        ],
      };
    }
    if (typeof delta.apiTokenRevokedId === "number") {
      workspaceProfile = {
        ...workspaceProfile,
        api_tokens: workspaceProfile.api_tokens.filter(
          (token) => !token.revoked_at && token.id !== delta.apiTokenRevokedId,
        ),
      };
    }
    if (delta.feedTokenAdded) {
      const added = delta.feedTokenAdded;
      workspaceProfile = {
        ...workspaceProfile,
        feed_tokens: [
          added,
          ...(workspaceProfile.feed_tokens ?? []).filter(
            (token) => !token.revoked_at && token.id !== added.id,
          ),
        ],
      };
    }
    if (typeof delta.feedTokenRevokedId === "number") {
      workspaceProfile = {
        ...workspaceProfile,
        feed_tokens: (workspaceProfile.feed_tokens ?? []).filter(
          (token) => !token.revoked_at && token.id !== delta.feedTokenRevokedId,
        ),
      };
    }
    if (delta.backupStatus) {
      workspaceBackupStatus = {
        ...(workspaceBackupStatus ?? fallbackBackupStatus),
        ...delta.backupStatus,
      };
    }
    if (delta.catalogQuality) {
      workspaceCatalogQuality = delta.catalogQuality;
      hasLoadedCatalogQuality = true;
      catalogPollerControls?.reset();
    } else if (delta.catalogAuditPatch) {
      workspaceCatalogQuality = {
        ...workspaceCatalogQuality,
        audit: {
          ...workspaceCatalogQuality.audit,
          ...delta.catalogAuditPatch,
        },
      };
      catalogPollerControls?.reset();
    }
    if (
      !commitOptions?.skipRefill &&
      (delta.books?.length ||
        delta.sourceToggle ||
        delta.sourceToggles?.length ||
        prunedMutedDiscover ||
        addedMutedAuthor ||
        addedMutedSeries ||
        addedMutedGenre ||
        addedContentWarningHide)
    ) {
      refillDrainedActiveSlice(
        commitOptions?.focusSnapshot ?? lastCardActionFocusSnapshot,
      );
    }
    return unknownBookIds;
  }

  function submitUndoDecision(key: string): SubmitFunction {
    type UndoFocusState = {
      expectedEpoch: number;
      restoredIds: number[];
      preUndoSnapshot: CardFocusSnapshot | null;
      optimisticFocusTarget: HTMLElement | null;
    };
    let capturedEpoch = discoverSession.getEpoch();
    return createUndoDecisionSubmit<ActionResponseData, UndoFocusState>({
      key,
      isPending,
      setPending: withPending,
      startOptimistic: optimisticUndoDecision,
      clearUndoKey: (undoKey) => notifications.clearUndoKey(undoKey),
      clearUndoSnapshots: (ids) => {
        for (const id of ids) {
          undoBookSnapshots.delete(id);
        }
      },
      announceError: announceActionError,
      getView: () => activeView,
      flushTelemetry: () => telemetry.flush(),
      onBeforeOptimistic: ({ ids: restoredIds }) => {
        capturedEpoch = discoverSession.getEpoch();
        const preUndoSnapshot =
          restoredIds
            .map((id) => captureCardFocusSnapshot(undefined, id))
            .find((item): item is CardFocusSnapshot => item !== null) ?? null;
        lastCardActionFocusSnapshot = preUndoSnapshot;
        return {
          expectedEpoch: capturedEpoch,
          restoredIds,
          preUndoSnapshot,
          optimisticFocusTarget: null,
        };
      },
      onAfterOptimistic: (state) => {
        void tick().then(() => {
          if (discoverSession.getEpoch() !== state.expectedEpoch) return;
          if (!isFocusLost()) return;
          const target = resolveFocusTarget(
            resolveUndoFocusTargets(state.restoredIds, state.preUndoSnapshot),
          );
          if (target) {
            state.optimisticFocusTarget = target;
            target.focus({ preventScroll: true });
          }
        });
      },
      onSuccess: (responseData, formData) => {
        if (discoverSession.getEpoch() !== capturedEpoch) return;
        const sliceRunIds = new Map<number, SliceRecommendationRunIds>();
        for (const rawId of formData?.getAll("id") ?? []) {
          const id = Number(rawId);
          if (!Number.isInteger(id)) continue;
          const snapshot = undoBookSnapshots.get(id);
          if (snapshot) sliceRunIds.set(id, snapshot.sliceRunIds);
        }
        const unknownBookIds = applyActionDelta(responseData?.delta, undefined, {
          sliceRunIds,
        });
        if (responseData?.delta?.books?.length) {
          void hydrateReadingChallengesIfNeeded({ force: true });
        }
        if (unknownBookIds.length > 0 && responseData?.delta?.books?.length) {
          const unknownIdSet = new Set(unknownBookIds);
          const unknownDeltas = responseData.delta.books.filter((entry) =>
            unknownIdSet.has(entry.id),
          );
          const unknownShortlistCount = unknownDeltas.filter((entry) =>
            isShortlistBookStatus(entry.status),
          ).length;
          const hasUnknownDiscover = unknownDeltas.some(
            (entry) => entry.status === "recommended",
          );
          const hasUnknownDecisions = unknownDeltas.some(
            (entry) =>
              entry.status === "rejected" ||
              entry.status === "maybe_later" ||
              entry.status === "dnf",
          );
          if (unknownShortlistCount > 0) {
            const currentShortlistTotal = shortlistTotalCount;
            if (hydratedSlices.saved) {
              hydratedSlices = { ...hydratedSlices, saved: false };
              workspaceShortlistCount =
                currentShortlistTotal + unknownShortlistCount;
              baselineShortlistIds = collectCommittedShortlistIds();
            } else {
              workspaceShortlistCount += unknownShortlistCount;
            }
          }
          if (hasUnknownDiscover && hydratedSlices.discover) {
            hydratedSlices = { ...hydratedSlices, discover: false };
          }
          if (hasUnknownDecisions && hydratedSlices.decisions) {
            hydratedSlices = { ...hydratedSlices, decisions: false };
          }
        }
      },
      onFinally: async ({ failed, submitter, state }) => {
        await tick();
        if (failed) {
          if (
            isFocusLost() ||
            (state.optimisticFocusTarget !== null &&
              typeof document !== "undefined" &&
              document.activeElement === state.optimisticFocusTarget)
          ) {
            resolveFocusTarget([
              submitter,
              `[data-undo-button="${key}"]`,
              ...resolveCardHandoffTargets(state.preUndoSnapshot, {
                preferPrimaryAction: true,
              }),
            ])?.focus({ preventScroll: true });
          }
        } else if (isFocusLost()) {
          resolveFocusTarget(
            resolveUndoFocusTargets(state.restoredIds, state.preUndoSnapshot),
          )?.focus({ preventScroll: true });
        }
      },
    });
  }

  async function runCoordinatedWorkspaceRefresh(
    options: { preserveReadingHistory?: boolean } = {},
  ) {
    workspaceRefreshDepth += 1;
    try {
      await reloadActiveWorkspace(options);
      await tick();
    } finally {
      workspaceRefreshDepth = Math.max(0, workspaceRefreshDepth - 1);
      if (workspaceRefreshDepth === 0 && bufferedRefreshDeltas.length > 0) {
        const queued = bufferedRefreshDeltas;
        bufferedRefreshDeltas = [];
        for (const delta of queued) {
          applyActionDelta(delta, undefined, { recordBufferedDelta: false });
        }
      }
    }
  }

  const actionJobCoordinator = createActionJobCoordinator({
    getActiveView: () => activeView,
    getTrackerState: () => jobTracker.getState(),
    isServerPreparingDiscover: () => Boolean(workspacePreparation.active),
    pollActiveJobs: () => jobTracker.pollNow(),
    applyDelta: (delta) => {
      applyActionDelta(delta as unknown as ActionDeltaPayload);
    },
    refreshDiscoverWorkspace: async ({ resetPagination, refreshDecisions }) => {
      if (refreshDecisions) {
        invalidateImportedDnfItems();
      }
      if (!hydratedSlices.discover && !digestRequested) {
        if (
          hydratedSlices.saved ||
          (refreshDecisions && hydratedSlices.decisions)
        ) {
          hydratedSlices = {
            ...hydratedSlices,
            saved: false,
            ...(refreshDecisions ? { decisions: false } : {}),
          };
        }
        if (resetPagination) {
          resetClientPagination({
            retainFilteredDiscover: hasActiveDiscoverFilter,
          });
        }
        if (
          activeView === "discover" &&
          (sliceHydrationAbortController !== null ||
            sliceHydrationErrors.discover !== "")
        ) {
          sliceHydrationGeneration += 1;
          sliceHydrationAbortController?.abort();
          sliceHydrationAbortController = null;
          retrySliceHydration("discover");
        }
        if (hasActiveDiscoverFilter) reloadFilteredDiscover();
        if (refreshDecisions && isQueriedDecisionMode) reloadQueriedDecisions();
        return;
      }
      pendingExplicitDiscoverRefreshCount += 1;
      try {
        await runCoordinatedWorkspaceRefresh();
        if (resetPagination) {
          resetClientPagination({
            retainFilteredDiscover: hasActiveDiscoverFilter,
          });
        }
        if (activeView === "discover" && !digestVisible) {
          await startOrRefreshDiscoverRun(true);
          if (
            hasActiveDiscoverFilter &&
            !discoverLoadError &&
            filteredDiscoverLoadedKey !== activeDiscoverFilterKey &&
            discoverSession.getInFlightFilterKey() !== activeDiscoverFilterKey
          ) {
            reloadFilteredDiscover();
          }
        } else if (hasActiveDiscoverFilter) {
          reloadFilteredDiscover();
        }
        if (refreshDecisions && isQueriedDecisionMode) reloadQueriedDecisions();
      } finally {
        pendingExplicitDiscoverRefreshCount = Math.max(
          0,
          pendingExplicitDiscoverRefreshCount - 1,
        );
      }
    },
    refreshQueriedDecisions: () => {
      if (isQueriedDecisionMode) reloadQueriedDecisions();
    },
    reloadReadingHistoryItems: () => {
      resetReadingHistory();
    },
    invalidateReadingHistoryScores: () => {
      readingHistoryScoreRefreshVersion += 1;
    },
  });

  const jobTracker = createJobTracker({
    enabled: () => typeof window !== "undefined" && !restoreFenced,
    getHeaders: () => profileHeaders,
    onStateChange: (next) => {
      jobTrackerState = next;
    },
    onSettled: async (batch) => {
      await actionJobCoordinator.handleSettledBatch(batch);
    },
    onCompletionNotice: (notice) => {
      announceActionSuccess(notice);
    },
    onFailureNotice: (notice, job) => {
      if (!actionJobCoordinator.isSupersededScoreFailure(job)) {
        announceActionError(notice);
      }
    },
    onPendingCleared: () => {
      notifications.clearPending();
    },
  });

  function actionSourceIdFromKey(key: string): number | null {
    for (const prefix of [
      "source-lifecycle-",
      "source-filters-",
      "refresh-source-",
      "toggle-source-",
      "edit-source-",
    ]) {
      if (key.startsWith(prefix)) {
        const parsed = Number(key.slice(prefix.length));
        if (Number.isSafeInteger(parsed) && parsed > 0) return parsed;
      }
    }
    return null;
  }

  function doesToggleSourceQueueScoreOnly(sourceId: number | null): boolean {
    if (sourceId === null) return false;
    const source = workspaceSources.find((item) => item.id === sourceId);
    if (!source) return false;
    if (source.kind !== "web") return true;
    if (source.lifecycle !== "one_time") return false;
    return isOneTimeSourceCompleted(source);
  }

  function trackActionJobs(
    actionKey: string,
    payload: unknown,
    fallbackSourceId: number | null = null,
    options: {
      trackedSeq?: number;
      recordMutation?: boolean;
      kindHint?: string;
    } = {},
  ): boolean {
    const record =
      payload && typeof payload === "object"
        ? (payload as Record<string, unknown>)
        : {};
    const payloadSourceId =
      typeof record.source_id === "number" &&
      Number.isSafeInteger(record.source_id) &&
      record.source_id > 0
        ? record.source_id
        : null;
    const sourceId =
      payloadSourceId ?? fallbackSourceId ?? actionSourceIdFromKey(actionKey);
    const trackedSeq =
      options.trackedSeq !== undefined
        ? options.trackedSeq
        : options.recordMutation === false
          ? 0
          : actionJobCoordinator.recordAction(actionKey, { sourceId });
    const jobIds = extractQueuedJobIds(payload);
    if (!jobIds.length) return false;
    const pending = Boolean(record.pending);
    jobTracker.track({
      jobIds,
      actionKey,
      kindHint: options.kindHint,
      sourceId: options.kindHint === "score" ? null : sourceId,
      announceCompletion: pending,
      trackedSeq,
    });
    return jobIds.some((id) => isUuidJobId(id));
  }

  function beginReaderScoreMutation(actionKey: string): ScoreMutationFence {
    return actionJobCoordinator.beginScoreMutation(actionKey);
  }

  function handleReaderScoreJobQueued(
    actionKey: string,
    payload: unknown,
    trackedSeq?: number,
  ) {
    trackActionJobs(actionKey, payload, null, {
      trackedSeq,
      recordMutation: false,
    });
  }

  function handleMarkReadSuccess(params: {
    bookId: number;
    bookSnapshot: PageBook | null;
    responseData?: ActionResponseData;
    trackedSeq?: number;
  }) {
    const { bookId, bookSnapshot, responseData, trackedSeq } = params;
    const fallbackBook =
      bookSnapshot ?? allBooks.find((item) => item.id === bookId);
    const fallbackMap = fallbackBook
      ? new Map<number, PageBook>([[bookId, fallbackBook]])
      : undefined;
    const actionKey = `shortlist-read-${bookId}`;
    const markReadRefillFocus: CardFocusSnapshot | null = markReadFocusSnapshot
      ? {
          ...markReadFocusSnapshot,
          action:
            markReadFocusSnapshot.action === "read-menu"
              ? null
              : markReadFocusSnapshot.action,
        }
      : null;
    lastCardActionFocusSnapshot = markReadRefillFocus;
    applyActionDelta(responseData?.delta, fallbackMap, {
      focusSnapshot: markReadRefillFocus,
    });
    trackActionJobs(actionKey, responseData, null, {
      trackedSeq,
      recordMutation: false,
    });
    resetReadingHistory();
    const completedIds = new Set<number>([bookId]);
    if (Array.isArray(responseData?.delta?.books)) {
      for (const entry of responseData.delta.books) {
        if (typeof entry?.id === "number" && Number.isInteger(entry.id) && entry.id > 0) {
          completedIds.add(entry.id);
        }
      }
    }
    for (const id of completedIds) {
      notifications.clearUndoForBook(id);
      undoBookSnapshots.delete(id);
    }
  }

  function handleBeforeLibrarrWaitlistReload() {
    if (activeReloadSeq === null) {
      activeReloadSeq = discoverSession.beginReload();
    }
  }

  function handleLibrarrWaitlistSuccess(
    bookId: number,
    responseData?: ActionResponseData,
  ) {
    const fallbackBook = allBooks.find((item) => item.id === bookId);
    const fallbackMap = fallbackBook
      ? new Map<number, PageBook>([[bookId, fallbackBook]])
      : undefined;
    applyActionDelta(responseData?.delta, fallbackMap, {
      focusSnapshot: librarrFocusSnapshot,
    });
    const updatedStatus = responseData?.delta?.books?.find(
      (entry) => entry.id === bookId,
    )?.status;
    if (
      updatedStatus === "imported" ||
      (!updatedStatus && fallbackBook?.status !== "read")
    ) {
      notifications.clearUndoForBook(bookId);
      undoBookSnapshots.delete(bookId);
    }
  }

  function submitLogout(
    closePopover?: (restoreFocus?: boolean) => void,
  ): SubmitFunction {
    return createLogoutSubmit({
      isPending: () => isPending("logout"),
      setPending: (pending) => withPending("logout", pending),
      closeMenu: (options) => {
        if (closePopover) {
          closePopover(options?.restoreFocus ?? false);
        } else {
          profileMenuOpen = false;
        }
      },
      announceError: announceActionError,
    });
  }

  function clearResolvedUnreadableSecrets(
    actionKey: string,
    formData: FormData,
    responseData?: ActionResponseData,
  ) {
    const current = workspaceProfile.unreadable_secrets ?? [];
    if (current.length === 0) return;
    const resolved = new Set<string>();
    const hasText = (name: string) =>
      String(formData.get(name) ?? "").trim().length > 0;
    if (actionKey === "goodreads-rss") {
      resolved.add("goodreads_rss_url");
    } else if (actionKey === "clear-nyt-key") {
      resolved.add("nyt_api_key");
    } else if (actionKey === "clear-librarything-key") {
      resolved.add("association_librarything_api_key");
    } else if (actionKey === "librarr") {
      if (
        hasText("apiKey") ||
        responseData?.delta?.profile?.librar_connected === 0
      ) {
        resolved.add("librarr_api_key");
      }
    } else if (actionKey === "embeddings") {
      if (
        formData.get("clearApiKey") === "on" ||
        hasText("apiKey") ||
        responseData?.delta?.profile?.embedding_api_key_set === false
      ) {
        resolved.add("embedding_api_key");
      }
    } else if (actionKey === "google-books") {
      if (formData.get("clear") === "on" || hasText("apiKey")) {
        resolved.add("association_google_books_api_key");
      }
    } else if (actionKey === "llm-rerank") {
      if (formData.get("clearApiKey") === "on" || hasText("apiKey")) {
        resolved.add("llm_rerank_api_key");
      }
    } else if (actionKey === "digest-settings") {
      if (formData.get("clearDiscord") === "on" || hasText("discordWebhook")) {
        resolved.add("digest_discord_webhook_url");
      }
      if (formData.get("clearSmtpCredentials") === "on") {
        resolved.add("digest_smtp_username");
        resolved.add("digest_smtp_password");
      } else {
        if (hasText("smtpUsername")) resolved.add("digest_smtp_username");
        if (String(formData.get("smtpPassword") ?? "").length > 0) {
          resolved.add("digest_smtp_password");
        }
      }
      if (formData.get("clearWebhook") === "on" || hasText("webhookUrl")) {
        resolved.add("digest_webhook_url");
      }
      if (
        formData.get("clearWebhookAuthHeader") === "on" ||
        hasText("webhookAuthHeader")
      ) {
        resolved.add("digest_webhook_auth_header");
      }
      if (
        formData.get("clearWebhookSecret") === "on" ||
        String(formData.get("webhookSecret") ?? "").length > 0
      ) {
        resolved.add("digest_webhook_secret");
      }
    }
    if (resolved.size === 0) return;
    const next = current.filter((key) => !resolved.has(key));
    if (next.length !== current.length) {
      workspaceProfile = {
        ...workspaceProfile,
        unreadable_secrets: next,
      };
    }
  }


  type PendingFocusState = {
    expectedEpoch: number;
    doc: Document | undefined;
    hadFocus: boolean;
    formElement: HTMLFormElement | undefined;
    cardSnapshot: CardFocusSnapshot | null;
    optimisticFocusTarget: HTMLElement | null;
    formSourceId: number | null;
    scoreMutationFence: ScoreMutationFence | null;
    toggleQueuesScoreOnly: boolean;
    suppressedAutoDiscoverRun: boolean;
  };
  function setPending(
    key: string,
    optimistic?: OptimisticFactory,
    options?: {
      fallbackSnapshots?: ReadonlyMap<number, PageBook>;
      previousBookStatuses?: ReadonlyMap<number, string>;
      onError?: (message: string) => void;
    },
  ): SubmitFunction {
    let capturedEpoch = discoverSession.getEpoch();
    let currentSubmissionState: PendingFocusState | null = null;
    return createPendingActionSubmit<ActionResponseData, PendingFocusState>({
      key,
      isPending,
      shouldCancel: () => isBlockedByPendingAction(key),
      setPending: withPending,
      startOptimistic: optimistic,
      announceError: announceActionError,
      onError: options?.onError,
      getView: () => activeView,
      flushTelemetry: () => telemetry.flush(),
      onBeforeReload: () => {
        if (activeReloadSeq === null) {
          activeReloadSeq = discoverSession.beginReload();
        }
        if (
          currentSubmissionState &&
          !currentSubmissionState.suppressedAutoDiscoverRun
        ) {
          currentSubmissionState.suppressedAutoDiscoverRun = true;
          pendingExplicitDiscoverRefreshCount += 1;
        }
      },
      onBeforeOptimistic: ({ formData, submitter, formElement }) => {
        if (key === "restore-backup") {
          discoverSession.resetForProfile();
        }
        capturedEpoch = discoverSession.getEpoch();
        if (key.startsWith("catalog-audit-")) {
          catalogPollerControls?.abortInFlight();
        }
        const doc = formElement?.ownerDocument;
        const hadFocus = Boolean(submitter && doc?.activeElement === submitter);
        const rawFormId = Number(formData.get("id"));
        const formSourceId =
          (key.startsWith("source-") ||
            key.startsWith("refresh-source-") ||
            key.startsWith("toggle-source-")) &&
          Number.isSafeInteger(rawFormId) &&
          rawFormId > 0
            ? rawFormId
            : actionSourceIdFromKey(key);
        const toggleQueuesScoreOnly =
          key.startsWith("toggle-source-") &&
          doesToggleSourceQueueScoreOnly(formSourceId);
        const scoreMutationFence =
          key.startsWith("read-") ||
          key.startsWith("shortlist-read-") ||
          key === "llm-rerank" ||
          key === "toggle-default" ||
          toggleQueuesScoreOnly
            ? actionJobCoordinator.beginScoreMutation(key, {
                sourceId: formSourceId,
              })
            : null;
        const triageKeyMatch = TRIAGE_KEY_PATTERN.exec(key);
        const isBulkTriage = key === "shortlist-bulk";
        const keyAction = triageKeyMatch?.[1] ?? (isBulkTriage ? "save" : null);
        const keyBookId = triageKeyMatch ? Number(triageKeyMatch[2]) : null;
        const cardSnapshot =
          triageKeyMatch || isBulkTriage || submitter?.closest?.("[data-book-card]")
            ? (() => {
                const captured = captureCardFocusSnapshot(submitter, keyBookId);
                return {
                  bookId: captured?.bookId ?? keyBookId,
                  cardIndex: captured?.cardIndex ?? 0,
                  action: captured?.action ?? keyAction,
                };
              })()
            : null;
        if (cardSnapshot) {
          lastCardActionFocusSnapshot = cardSnapshot;
        }
        const nextState: PendingFocusState = {
          expectedEpoch: capturedEpoch,
          doc,
          hadFocus,
          formElement,
          cardSnapshot,
          optimisticFocusTarget: null,
          formSourceId,
          scoreMutationFence,
          toggleQueuesScoreOnly,
          suppressedAutoDiscoverRun: false,
        };
        currentSubmissionState = nextState;
        return nextState;
      },
      onAfterOptimistic: (state) => {
        const snapshot = state.cardSnapshot;
        if (!snapshot) return;
        void tick().then(() => {
          if (discoverSession.getEpoch() !== state.expectedEpoch) return;
          if (!isFocusLost()) return;
          const target = resolveFocusTarget(resolveCardHandoffTargets(snapshot));
          if (target) {
            state.optimisticFocusTarget = target;
            target.focus({ preventScroll: true });
          }
        });
      },
      shouldReloadSourceToggle: (resultData) => {
        const typed = resultData as ActionResponseData | undefined;
        const activeBooks = [
          ...workspaceDiscoverBooks,
          ...additionalDiscoverBooks,
          ...filteredDiscoverBooks,
        ];
        if (typed?.delta?.sourceToggles?.length) {
          return (
            typed.reloadWorkspace === true ||
            typed.delta.sourceToggles.some((toggle) =>
              shouldReloadForSourceToggle({
                reloadWorkspace: false,
                toggle,
                activeBooks,
              }),
            )
          );
        }
        return shouldReloadForSourceToggle({
          reloadWorkspace: typed?.reloadWorkspace,
          toggle: typed?.delta?.sourceToggle,
          activeBooks,
        });
      },
      reloadWorkspace: runCoordinatedWorkspaceRefresh,
      onSuccess: ({
        key: actionKey,
        data: responseData,
        formData,
        state,
        reloadedWorkspace,
      }) => {
        if (discoverSession.getEpoch() !== capturedEpoch && actionKey !== "restore-backup") {
          return;
        }
        if (actionKey === "restore-backup") {
          jobTracker.reset();
          actionJobCoordinator.reset();
          notifications.clearPending();
          bufferedRefreshDeltas = [];
          localScanningQueued = false;
        }
        const rawFormId = Number(formData.get("id"));
        const formSourceId =
          (actionKey.startsWith("source-") ||
            actionKey.startsWith("refresh-source-") ||
            actionKey.startsWith("toggle-source-")) &&
          Number.isSafeInteger(rawFormId) &&
          rawFormId > 0
            ? rawFormId
            : state.formSourceId;
        const trackedUuidJob = trackActionJobs(
          actionKey,
          responseData,
          formSourceId,
          {
            ...(state.scoreMutationFence
              ? {
                  trackedSeq: state.scoreMutationFence.seq,
                  recordMutation: false,
                }
              : {}),
            ...(state.toggleQueuesScoreOnly ? { kindHint: "score" } : {}),
          },
        );
        if (!reloadedWorkspace) {
          const unknownBookIds = applyActionDelta(
            responseData?.delta,
            options?.fallbackSnapshots,
          );
          if (unknownBookIds.length > 0 && responseData?.delta?.books?.length) {
            const reconciled = reconcileUnknownBookDeltas({
              unknownBookIds,
              updates: responseData.delta.books,
              previousStatuses: options?.previousBookStatuses,
              hydratedSlices,
              workspaceShortlistCount,
              shortlistTotalCount,
              reconcileShortlistAdditions: false,
            });
            if (reconciled.changed) {
              hydratedSlices = reconciled.hydratedSlices;
              workspaceShortlistCount = reconciled.workspaceShortlistCount;
              if (reconciled.shouldResetBaselineShortlistIds) {
                baselineShortlistIds = collectCommittedShortlistIds();
              }
            }
          }
          if (responseData?.delta?.books?.length) {
            void hydrateReadingChallengesIfNeeded({ force: true });
          }
          clearResolvedUnreadableSecrets(actionKey, formData, responseData);
          if (
            !trackedUuidJob &&
            (actionKey === "source" ||
              actionKey.startsWith("refresh-source-") ||
              (typeof responseData?.message === "string" &&
                /\b(?:scan|refresh)\b.*\bqueued\b/i.test(responseData.message)))
          ) {
            localScanningQueued = true;
          }
        } else {
          localScanningQueued = false;
          if (responseData?.delta?.catalogQuality) {
            workspaceCatalogQuality = responseData.delta.catalogQuality;
            hasLoadedCatalogQuality = true;
            catalogPollerControls?.reset();
          }
          if (responseData?.delta?.backupStatus) {
            workspaceBackupStatus = {
              ...(workspaceBackupStatus ?? fallbackBackupStatus),
              ...responseData.delta.backupStatus,
            };
          }
        }
        if (
          (actionKey === "sync" && reloadedWorkspace) ||
          actionKey === "restore-backup"
        ) {
          resetClientPagination();
        }
        if (shouldResetReadingHistoryAfterAction(actionKey, reloadedWorkspace)) {
          resetReadingHistory();
        }
        if (actionKey === "restore-backup") {
          filteredDiscoverBooks = [];
          filteredDiscoverCommitted = false;
          filteredDiscoverPending = false;
          bookStatusOverrides = {};
          resetBookNoteState();
          sourceEnabledOverrides = {};
          defaultSourceEnabledOverride = null;
          workspaceRecommendationGenres = [];
          getSharedRatingSession(sessionKey).controller.reconcileServerHistory();
        }
        if (reloadedWorkspace) {
          if (actionKey === "restore-backup") {
            discoverSession.resetForProfile();
            bookStatusOverrides = {};
            resetBookNoteState();
          }
          resetClientPagination({
            retainFilteredDiscover: actionKey !== "restore-backup",
          });
          if (activeView === "decisions" && isQueriedDecisionMode) {
            reloadQueriedDecisions();
          }
          if (activeView === "discover" && !digestVisible) {
            void startOrRefreshDiscoverRun(true);
          } else if (hasActiveDiscoverFilter) {
            reloadFilteredDiscover();
          }
        }
      },
      onFailureData: ({ key: actionKey, data: failureData, formData }) => {
        if (discoverSession.getEpoch() !== capturedEpoch) return;
        applyActionDelta(failureData?.delta);
        if (
          actionKey === "goodreads-rss" &&
          failureData?.delta?.profile?.goodreads_url !== undefined
        ) {
          clearResolvedUnreadableSecrets(actionKey, formData, failureData);
        }
      },
      onFinally: async ({ failed, submitter, state }) => {
        if (currentSubmissionState === state) {
          currentSubmissionState = null;
        }
        if (state.suppressedAutoDiscoverRun) {
          state.suppressedAutoDiscoverRun = false;
          pendingExplicitDiscoverRefreshCount = Math.max(
            0,
            pendingExplicitDiscoverRefreshCount - 1,
          );
        }
        state.scoreMutationFence?.finish();
        const snapshot = state.cardSnapshot;
        if (snapshot) {
          await tick();
          if (failed) {
            if (
              isFocusLost() ||
              (state.optimisticFocusTarget !== null &&
                typeof document !== "undefined" &&
                document.activeElement === state.optimisticFocusTarget)
            ) {
              resolveFocusTarget([
                submitter,
                ...resolveCardHandoffTargets(snapshot),
              ])?.focus({ preventScroll: true });
            }
          } else if (isFocusLost()) {
            resolveFocusTarget(resolveCardHandoffTargets(snapshot))?.focus({
              preventScroll: true,
            });
          }
        } else if (state.hadFocus) {
          await tick();
          reconcilePendingFocusAfterUpdate({
            doc: state.doc,
            submitter,
            hadFocus: state.hadFocus,
            fallback: resolvePendingActionFallback(key, state.formElement),
          });
        }
      },
    });
  }

  function setPendingDigestBulk(): SubmitFunction {
    return setPending("shortlist-bulk", optimisticShortlistBulk);
  }

  function inferFormActionKey(state: FormState): string | null {
    if (!state) return null;
    const msg = typeof state.message === "string" ? state.message : "";
    if (msg.startsWith("Refresh is still running")) return "sync";
    if (msg.startsWith("Embedding rebuild is still running"))
      return "rebuild-embeddings";
    if (
      msg.startsWith("Sending Discord test") ||
      msg.startsWith("Discord test is still running")
    )
      return "digest-test-discord";
    if (
      msg.startsWith("Sending email test") ||
      msg.startsWith("Email test is still running")
    )
      return "digest-test-email";
    if (msg.startsWith("Retrying digest") || msg.startsWith("Digest retry is still running"))
      return "digest-retry";
    if (msg.startsWith("Running digest") || msg.startsWith("Digest is still running"))
      return "digest-run";
    if (msg.startsWith("Quarantined book retry"))
      return "catalog-audit-quarantine";
    if (msg.startsWith("Full catalog audit")) return "catalog-audit-full";
    if (msg.startsWith("Catalog audit retry")) return "catalog-audit-retry";
    if (
      msg.startsWith("Catalog audit") ||
      msg.startsWith("Incremental catalog audit")
    )
      return "catalog-audit-incremental";
    if (msg.includes("Recommendation refresh is still running"))
      return "csv-import";
    return null;
  }

  function isPending(key: string) {
    if (
      pendingActions.has(key) ||
      jobTrackerState.pendingActionKeys.has(key) ||
      (key.startsWith("digest-retry-") &&
        jobTrackerState.pendingActionKeys.has("digest-retry"))
    ) {
      return true;
    }
    if (typeof window === "undefined" && formState?.pending) {
      const inferred = inferFormActionKey(formState);
      if (
        inferred === key ||
        (inferred === "digest-retry" && key.startsWith("digest-retry-"))
      ) {
        return true;
      }
    }
    if (key === "sync") {
      return jobTrackerState.syncRunning;
    }
    if (key === "rebuild-embeddings") {
      return jobTrackerState.rebuildEmbeddingsRunning;
    }
    return false;
  }

  function isBlockedByPendingAction(key: string) {
    return (
      (key === "catalog-audit-incremental" ||
        key === "catalog-audit-full" ||
        key === "catalog-audit-retry") &&
      (isPending("catalog-audit-incremental") ||
        isPending("catalog-audit-full") ||
        isPending("catalog-audit-retry"))
    );
  }

  function isBookMutationPending(bookId: number) {
    return (
      pendingActions.has(`save-${bookId}`) ||
      pendingActions.has(`pass-${bookId}`) ||
      pendingActions.has(`later-${bookId}`) ||
      pendingActions.has(`restore-${bookId}`) ||
      pendingActions.has(`import-${bookId}`) ||
      pendingActions.has(`read-${bookId}`) ||
      pendingActions.has(`shortlist-read-${bookId}`) ||
      (pendingActions.has("shortlist-bulk") && selectedDigestIds.has(bookId))
    );
  }

  function handleSourceEditSuccess(
    responseData?: ActionResponseData,
    sourceId?: number,
  ) {
    const key =
      sourceId !== undefined ? `edit-source-${sourceId}` : "edit-source";
    const trackedUuidJob = trackActionJobs(
      key,
      responseData,
      sourceId ?? null,
    );
    applyActionDelta(responseData?.delta);
    if (
      !trackedUuidJob &&
      typeof responseData?.message === "string" &&
      /\bscan\b.*\bqueued\b/i.test(responseData.message)
    ) {
      localScanningQueued = true;
    }
  }

  function handleHistoryItemRated(id: number, rating: number | null) {
    workspaceHistory = workspaceHistory.map((entry) =>
      entry.id === id ? { ...entry, rating } : entry,
    );
  }

  function handleHistoryItemDateChanged(id: number, patch: DateOverridePatch) {
    const currentOrder = new Map(
      workspaceHistory.map((entry, index) => [entry.id, index]),
    );
    workspaceHistory = workspaceHistory
      .map((entry) =>
        entry.id === id
          ? {
              ...entry,
              read_at: patch.read_at,
              ...(patch.source !== undefined && "source" in entry
                ? { source: patch.source }
                : {}),
            }
          : entry,
      )
      .sort((left, right) => {
        const leftDated = Boolean(left.read_at?.trim());
        const rightDated = Boolean(right.read_at?.trim());
        if (leftDated !== rightDated) return leftDated ? -1 : 1;
        if (leftDated) return compareRecentReadsOrder(left, right);
        return (currentOrder.get(left.id) ?? 0) - (currentOrder.get(right.id) ?? 0);
      });
  }

  function handleDuplicatesMerged(result: MergeReadResponse) {
    const absorbedIds = new Set(
      result.absorbed_ids.filter((id) => id !== result.merged.id),
    );
    const applied = applyMergedReadHistory({
      history: workspaceHistory,
      readCount: workspaceReadCount,
      merged: result.merged,
      absorbedIds: [...absorbedIds],
    });
    workspaceHistory = applied.history;
    workspaceReadCount = applied.readCount;
    const ratingSession = getSharedRatingSession(sessionKey);
    for (const id of absorbedIds) {
      ratingSession.notifyItemRemoved(id);
    }
    void hydrateReadingChallengesIfNeeded({ force: true });
  }

  function refreshLocalToday(): string {
    const nextToday = formatLocalIsoDate();
    if (todayIsoDate !== nextToday) todayIsoDate = nextToday;
    const nextTimeZone = resolveBrowserTimeZone();
    if (browserTimeZone !== nextTimeZone) browserTimeZone = nextTimeZone;
    return nextToday;
  }

  async function handleCatalogAuditCompleted() {
    pendingExplicitDiscoverRefreshCount += 1;
    try {
      await runCoordinatedWorkspaceRefresh();
      if (activeView === "discover" && !digestRequested) {
        void startOrRefreshDiscoverRun(true);
      }
      if (activeView === "decisions" && isQueriedDecisionMode) {
        reloadQueriedDecisions();
      }
    } finally {
      pendingExplicitDiscoverRefreshCount = Math.max(
        0,
        pendingExplicitDiscoverRefreshCount - 1,
      );
    }
  }

  function handleLibrarrBookImported(
    candidate?: {
      id?: unknown;
      status?: unknown;
      saved_at?: unknown;
    },
    options?: { detached?: boolean },
  ) {
    const detached = Boolean(options?.detached);
    const reconciliation = resolveLibrarrDownloadReconciliation(
      {
        candidate: detached
          ? undefined
          : {
              id: candidate?.id ?? librarrSearchBook?.id,
              status: candidate?.status,
              saved_at: candidate?.saved_at,
            },
      },
      { detached },
    );
    if (
      reconciliation.candidateId !== undefined &&
      reconciliation.candidateStatus
    ) {
      const existingBook = allBooks.find(
        (book) => book.id === reconciliation.candidateId,
      );
      if (reconciliation.candidateStatus === "imported") {
        notifications.clearUndoForBook(reconciliation.candidateId);
        undoBookSnapshots.delete(reconciliation.candidateId);
      }
      commitBookStatusDeltas(
        [
          {
            id: reconciliation.candidateId,
            status: reconciliation.candidateStatus,
            ...(reconciliation.candidateSavedAt !== undefined
              ? { saved_at: reconciliation.candidateSavedAt }
              : {}),
          },
        ],
        existingBook
          ? new Map([[reconciliation.candidateId, existingBook]])
          : undefined,
        { focusSnapshot: librarrFocusSnapshot },
      );
      // Reload so a book that was sent again stops showing its old problem.
      if (existingBook?.librarr_problem) librarrNeedsInvalidate = true;
    } else if (reconciliation.shouldInvalidate) {
      librarrNeedsInvalidate = true;
    }
  }

  function flushLibrarrInvalidate() {
    if (!librarrNeedsInvalidate) return;
    librarrNeedsInvalidate = false;
    void reloadActiveWorkspace();
  }

  function captureSliceRunIds(id: number): SliceRecommendationRunIds {
    const unfilteredBook =
      workspaceDiscoverBooks.find((item) => item.id === id) ??
      additionalDiscoverBooks.find((item) => item.id === id);
    const filteredBook =
      filteredDiscoverLoadedKey !== ""
        ? filteredDiscoverBooks.find((item) => item.id === id)
        : undefined;
    const digestBook = Array.isArray(workspaceDigestBooks)
      ? workspaceDigestBooks.find((item) => item.id === id)
      : undefined;
    const previous =
      bookStatusOverrides[id] === "recommended"
        ? undoBookSnapshots.get(id)?.sliceRunIds
        : undefined;
    return {
      unfilteredRunId:
        (unfilteredBook?.status === "recommended"
          ? unfilteredBook.recommendation_run_id
          : undefined) ?? previous?.unfilteredRunId,
      filteredRunId:
        filteredDiscoverLoadedKey !== ""
          ? (filteredBook?.status === "recommended"
              ? filteredBook.recommendation_run_id
              : undefined) ??
            (previous?.filteredKey === filteredDiscoverLoadedKey
              ? previous.filteredRunId
              : undefined)
          : previous?.filteredRunId,
      filteredKey:
        filteredDiscoverLoadedKey !== ""
          ? filteredBook
            ? filteredDiscoverLoadedKey
            : previous?.filteredKey === filteredDiscoverLoadedKey
              ? previous.filteredKey
              : undefined
          : previous?.filteredKey,
      digestRunId:
        (digestBook?.status === "recommended"
          ? digestBook.recommendation_run_id
          : undefined) ?? previous?.digestRunId,
    };
  }

  function toggleDnfSelector(bookId: number) {
    if (openDnfSelectorBookId === bookId) {
      openDnfSelectorBookId = null;
      return;
    }
    openDeferBookId = null;
    openDnfSelectorBookId = bookId;
    dnfDraftReason = null;
    dnfDraftAffectsTaste = true;
    dnfDraftDeferUntil = "";
    dnfDraftStoppedAt = "";
  }

  function toggleDeferPicker(book: PageBook) {
    if (openDeferBookId === book.id) {
      openDeferBookId = null;
      return;
    }
    openDnfSelectorBookId = null;
    openDeferBookId = book.id;
    deferDraftDate = book.defer_until ?? addMonthsIso(snoozeMonths);
    deferDraftReason = book.defer_reason ?? "date";
  }

  function selectDnfDraftReason(reason: DnfReason) {
    if (dnfDraftReason === reason) {
      dnfDraftReason = null;
      dnfDraftAffectsTaste = true;
      dnfDraftDeferUntil = "";
      dnfDraftStoppedAt = "";
      return;
    }
    dnfDraftReason = reason;
    dnfDraftAffectsTaste = defaultDnfAffectsTaste(reason);
    if (dnfDraftAffectsTaste) {
      dnfDraftDeferUntil = "";
      dnfDraftStoppedAt = "";
    }
  }

  function toggleDnfDraftAffectsTaste() {
    dnfDraftAffectsTaste = !dnfDraftAffectsTaste;
    if (dnfDraftAffectsTaste) {
      dnfDraftDeferUntil = "";
      dnfDraftStoppedAt = "";
    }
  }

  function dnfRetryPresets() {
    return [
      { key: "2w", label: "2 weeks", deferUntil: localDayIso(14) },
      { key: "1m", label: "1 month", deferUntil: addMonthsIso(1) },
      { key: "3m", label: "3 months", deferUntil: addMonthsIso(3) },
    ];
  }

  async function clearBookDnfStoppedAt(book: PageBook) {
    if (pendingClearDnfStoppedAtIds.has(book.id)) return;
    const capturedEpoch = discoverSession.getEpoch();
    const capturedProfileId = data.user?.profile_id;
    const nextPending = new Set(pendingClearDnfStoppedAtIds);
    nextPending.add(book.id);
    pendingClearDnfStoppedAtIds = nextPending;
    try {
      const response = await fetch(`/api/recommendations/${book.id}/dnf-stopped-at`, {
        method: "DELETE",
        headers: { ...profileHeaders },
      });
      if (
        discoverSession.getEpoch() !== capturedEpoch ||
        data.user?.profile_id !== capturedProfileId
      ) {
        return;
      }
      if (!response.ok) {
        const payload = (await response.json().catch(() => ({}))) as {
          message?: string;
          detail?: string;
        };
        throw new Error(
          payloadErrorMessage(payload, "Stopping note could not be cleared."),
        );
      }
      // Commit into the book data: a lasting override would hide later notes.
      commitBookStatusDeltas(
        [{ id: book.id, status: book.status, dnf_stopped_at: null }],
        new Map([[book.id, book]]),
      );
      announceActionSuccess(`Cleared stopping note for ${book.title}.`);
    } catch (error) {
      if (
        discoverSession.getEpoch() === capturedEpoch &&
        data.user?.profile_id === capturedProfileId
      ) {
        announceActionError(
          error instanceof Error
            ? error.message
            : "Stopping note could not be cleared.",
        );
      }
    } finally {
      const remaining = new Set(pendingClearDnfStoppedAtIds);
      remaining.delete(book.id);
      pendingClearDnfStoppedAtIds = remaining;
    }
  }

  function optimisticBookStatus(
    id: number,
    status: string,
    recordUndo = false,
    optimisticSavedAt?: string | null,
    optimisticDnfMeta?: {
      dnf_reason: DnfReason | null;
      affects_taste: boolean | null;
      dnf_stopped_at?: string | null;
      defer_until?: string | null;
      defer_reason?: DeferReason | null;
      defer_return_status?: DeferReturnStatus | null;
    },
  ): OptimisticChange | void {
    const discoverIndex = additionalDiscoverBooks.findIndex((item) => item.id === id);
    const discoverViewIndex = unfilteredDiscoverBooks.findIndex((item) => item.id === id);
    const filteredDiscoverIndex =
      filteredDiscoverLoadedKey !== "" &&
      filteredDiscoverLoadedKey === activeDiscoverFilterKey
        ? discoverBooks.findIndex((item) => item.id === id)
        : -1;
    const filteredDiscoverKey =
      filteredDiscoverIndex >= 0 ? filteredDiscoverLoadedKey : "";
    const decisionIndex = additionalDecisionBooks.findIndex((item) => item.id === id);
    const decisionViewIndex = unfilteredDecisionBooks.findIndex((item) => item.id === id);
    const queriedDecisionIndex = queriedDecisionBooks.findIndex((item) => item.id === id);
    const queriedDecisionKey = queriedDecisionLoadedKey;
    const book = allBooks.find((item) => item.id === id);
    if (!book) return;
    const previousUndoSnapshot = undoBookSnapshots.get(id);
    let mutatedUndoSnapshot = false;
    if (
      recordUndo &&
      ["saved", "rejected", "maybe_later", "dnf", "recommended", "new"].includes(status) &&
      book.status !== "read"
    ) {
      const sliceRunIds = captureSliceRunIds(id);
      undoBookSnapshots.set(id, {
        book: { ...book, recommendation_run_id: "" },
        previousStatus: book.status,
        sliceRunIds,
        discoverIndex,
        discoverViewIndex,
        filteredDiscoverIndex,
        filteredDiscoverKey,
        decisionIndex,
        decisionViewIndex,
        queriedDecisionIndex,
        queriedDecisionKey,
      });
      mutatedUndoSnapshot = true;
    } else if (status === "read") {
      mutatedUndoSnapshot = undoBookSnapshots.delete(id);
    }
    const expectedEpoch = discoverSession.getEpoch();
    const snapshot = { ...book };
    const previous = bookStatusOverrides[id];
    const previousSavedAt = bookSavedAtOverrides[id];
    const previousShortlistPos = bookShortlistPositionOverrides[id];
    const previousDnfOverride = bookDnfOverrides[id];
    const leavingShortlist = status !== "saved" && status !== "imported";
    bookStatusOverrides = { ...bookStatusOverrides, [id]: status };
    if (optimisticSavedAt !== undefined) {
      bookSavedAtOverrides = { ...bookSavedAtOverrides, [id]: optimisticSavedAt };
    }
    if (optimisticDnfMeta !== undefined) {
      bookDnfOverrides = { ...bookDnfOverrides, [id]: optimisticDnfMeta };
    }
    if (leavingShortlist) {
      bookShortlistPositionOverrides = {
        ...bookShortlistPositionOverrides,
        [id]: null,
      };
    }
    return {
      commit: (result?: ActionResultLike) => {
        if (discoverSession.getEpoch() !== expectedEpoch) return;
        if (bookStatusOverrides[id] !== status) return;
        const serverBooksDelta = (result?.data as ActionResponseData | undefined)
          ?.delta?.books;
        if (Array.isArray(serverBooksDelta)) {
          const next = { ...bookStatusOverrides };
          if (previous === undefined) delete next[id];
          else next[id] = previous;
          bookStatusOverrides = next;
          if (optimisticSavedAt !== undefined) {
            const nextSavedAt = { ...bookSavedAtOverrides };
            if (previousSavedAt === undefined) delete nextSavedAt[id];
            else nextSavedAt[id] = previousSavedAt;
            bookSavedAtOverrides = nextSavedAt;
          }
          if (optimisticDnfMeta !== undefined) {
            const nextDnf = { ...bookDnfOverrides };
            if (previousDnfOverride === undefined) delete nextDnf[id];
            else nextDnf[id] = previousDnfOverride;
            bookDnfOverrides = nextDnf;
          }
          pruneShortlistPositionOverrides([id]);
          return;
        }
        commitBookStatusDeltas(
          [
            {
              id,
              status,
              ...(optimisticSavedAt !== undefined ? { saved_at: optimisticSavedAt } : {}),
              ...(leavingShortlist ? { shortlist_position: null } : {}),
              ...(optimisticDnfMeta !== undefined
                ? {
                    dnf_reason: optimisticDnfMeta.dnf_reason,
                    affects_taste: optimisticDnfMeta.affects_taste,
                    ...(optimisticDnfMeta.dnf_stopped_at !== undefined
                      ? { dnf_stopped_at: optimisticDnfMeta.dnf_stopped_at }
                      : {}),
                    ...(optimisticDnfMeta.defer_until !== undefined
                      ? { defer_until: optimisticDnfMeta.defer_until }
                      : {}),
                    ...(optimisticDnfMeta.defer_reason !== undefined
                      ? { defer_reason: optimisticDnfMeta.defer_reason }
                      : {}),
                    ...(optimisticDnfMeta.defer_return_status !== undefined
                      ? { defer_return_status: optimisticDnfMeta.defer_return_status }
                      : {}),
                  }
                : {}),
            },
          ],
          new Map([[id, snapshot]]),
        );
        if (optimisticSavedAt !== undefined) {
          const nextSavedAt = { ...bookSavedAtOverrides };
          if (previousSavedAt === undefined) delete nextSavedAt[id];
          else nextSavedAt[id] = previousSavedAt;
          bookSavedAtOverrides = nextSavedAt;
        }
        if (optimisticDnfMeta !== undefined) {
          const nextDnf = { ...bookDnfOverrides };
          if (previousDnfOverride === undefined) delete nextDnf[id];
          else nextDnf[id] = previousDnfOverride;
          bookDnfOverrides = nextDnf;
        }
      },
      rollback: () => {
        if (discoverSession.getEpoch() !== expectedEpoch) return;
        if (mutatedUndoSnapshot) {
          if (previousUndoSnapshot !== undefined) {
            undoBookSnapshots.set(id, previousUndoSnapshot);
          } else {
            undoBookSnapshots.delete(id);
          }
        }
        if (bookStatusOverrides[id] !== status) return;
        const next = { ...bookStatusOverrides };
        if (previous === undefined) delete next[id];
        else next[id] = previous;
        bookStatusOverrides = next;
        if (optimisticSavedAt !== undefined) {
          const nextSavedAt = { ...bookSavedAtOverrides };
          if (previousSavedAt === undefined) delete nextSavedAt[id];
          else nextSavedAt[id] = previousSavedAt;
          bookSavedAtOverrides = nextSavedAt;
        }
        if (optimisticDnfMeta !== undefined) {
          const nextDnf = { ...bookDnfOverrides };
          if (previousDnfOverride === undefined) delete nextDnf[id];
          else nextDnf[id] = previousDnfOverride;
          bookDnfOverrides = nextDnf;
        }
        if (leavingShortlist && bookShortlistPositionOverrides[id] === null) {
          const nextShortlistPos = { ...bookShortlistPositionOverrides };
          if (previousShortlistPos === undefined) delete nextShortlistPos[id];
          else nextShortlistPos[id] = previousShortlistPos;
          bookShortlistPositionOverrides = nextShortlistPos;
        }
      },
    };
  }

  function optimisticMuteAuthorByName(authorName: string, closeMenu?: () => void) {
    return () => {
      closeMenu?.();
      const primary = extractPrimaryMutedAuthor(authorName);
      if (!primary) return undefined;
      const previous = [...(workspaceProfile.muted_authors ?? [])];
      const previousFollowed = [...(workspaceProfile.followed_authors ?? [])];
      const wasAlreadyMuted = previous.some((entry) => entry.key === primary.key);
      const nextFollowed = previousFollowed.filter(
        (entry) => entry.key !== primary.key,
      );
      if (!wasAlreadyMuted || nextFollowed.length !== previousFollowed.length) {
        workspaceProfile = {
          ...workspaceProfile,
          ...(!wasAlreadyMuted ? { muted_authors: [...previous, primary] } : {}),
          ...(nextFollowed.length !== previousFollowed.length
            ? { followed_authors: nextFollowed }
            : {}),
        };
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            ...(!wasAlreadyMuted
              ? {
                  muted_authors: (workspaceProfile.muted_authors ?? []).filter(
                    (entry) => entry.key !== primary.key,
                  ),
                }
              : {}),
            ...(nextFollowed.length !== previousFollowed.length
              ? { followed_authors: previousFollowed }
              : {}),
          };
        },
      };
    };
  }

  function optimisticMuteAuthor(book: PageBook, closeMenu?: () => void) {
    return optimisticMuteAuthorByName(book.author, closeMenu);
  }

  function optimisticUnmuteAuthor(key: string, bannerKey?: string) {
    return () => {
      const previous = [...(workspaceProfile.muted_authors ?? [])];
      const next = previous.filter((entry) => entry.key !== key);
      if (next.length !== previous.length) {
        workspaceProfile = {
          ...workspaceProfile,
          muted_authors: next,
        };
      }
      if (bannerKey) {
        notifications.clearUndoKey(bannerKey);
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            muted_authors: previous,
          };
        },
      };
    };
  }

  function optimisticFollowAuthor(
    authorName: string,
    closeMenu?: () => void,
    bannerKey?: string,
  ) {
    return () => {
      closeMenu?.();
      const primary = extractPrimaryFollowedAuthor(authorName);
      if (!primary) return undefined;
      const previousFollowed = [...(workspaceProfile.followed_authors ?? [])];
      const previousMuted = [...(workspaceProfile.muted_authors ?? [])];
      const wasAlreadyFollowed = previousFollowed.some(
        (entry) => entry.key === primary.key,
      );
      const nextMuted = previousMuted.filter(
        (entry) => entry.key !== primary.key,
      );
      if (!wasAlreadyFollowed || nextMuted.length !== previousMuted.length) {
        workspaceProfile = {
          ...workspaceProfile,
          ...(!wasAlreadyFollowed
            ? { followed_authors: [...previousFollowed, primary] }
            : {}),
          ...(nextMuted.length !== previousMuted.length
            ? { muted_authors: nextMuted }
            : {}),
        };
      }
      if (bannerKey) {
        notifications.clearUndoKey(bannerKey);
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            ...(!wasAlreadyFollowed
              ? {
                  followed_authors: (
                    workspaceProfile.followed_authors ?? []
                  ).filter((entry) => entry.key !== primary.key),
                }
              : {}),
            ...(nextMuted.length !== previousMuted.length
              ? { muted_authors: previousMuted }
              : {}),
          };
        },
      };
    };
  }

  function optimisticUnfollowAuthor(
    key: string,
    closeMenu?: () => void,
    bannerKey?: string,
  ) {
    return () => {
      closeMenu?.();
      const previous = [...(workspaceProfile.followed_authors ?? [])];
      const next = previous.filter((entry) => entry.key !== key);
      if (next.length !== previous.length) {
        workspaceProfile = {
          ...workspaceProfile,
          followed_authors: next,
        };
      }
      if (bannerKey) {
        notifications.clearUndoKey(bannerKey);
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            followed_authors: previous,
          };
        },
      };
    };
  }

  function optimisticMuteSeries(
    seriesName: string,
    author?: string | null,
    closeMenu?: () => void,
  ) {
    return () => {
      closeMenu?.();
      const entry = extractMutedSeriesEntry(seriesName, author);
      if (!entry) return undefined;
      const previous = [...(workspaceProfile.muted_series ?? [])];
      const existingIndex = previous.findIndex((item) => item.key === entry.key);
      if (existingIndex === -1) {
        workspaceProfile = {
          ...workspaceProfile,
          muted_series: [...previous, entry],
        };
      } else {
        const existing = previous[existingIndex];
        const mergedAuthors = [
          ...new Set([...(existing.author_keys ?? []), ...(entry.author_keys ?? [])]),
        ].sort();
        const updatedEntry =
          mergedAuthors.length > 0
            ? { ...existing, author_keys: mergedAuthors }
            : existing;
        workspaceProfile = {
          ...workspaceProfile,
          muted_series: [
            ...previous.slice(0, existingIndex),
            updatedEntry,
            ...previous.slice(existingIndex + 1),
          ],
        };
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            muted_series: previous,
          };
        },
      };
    };
  }

  function optimisticUnmuteSeries(key: string, bannerKey?: string) {
    return () => {
      const previous = [...(workspaceProfile.muted_series ?? [])];
      const next = previous.filter((entry) => entry.key !== key);
      if (next.length !== previous.length) {
        workspaceProfile = {
          ...workspaceProfile,
          muted_series: next,
        };
      }
      if (bannerKey) {
        notifications.clearUndoKey(bannerKey);
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            muted_series: previous,
          };
        },
      };
    };
  }

  function optimisticMuteGenre(genreName: string, onApplied?: () => void) {
    return () => {
      onApplied?.();
      const entry = extractMutedGenreEntry(genreName);
      if (!entry) return undefined;
      const previous = [...(workspaceProfile.muted_genres ?? [])];
      if (!previous.some((item) => item.key === entry.key)) {
        workspaceProfile = {
          ...workspaceProfile,
          muted_genres: [...previous, entry],
        };
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            muted_genres: previous,
          };
        },
      };
    };
  }

  function optimisticUnmuteGenre(key: string, bannerKey?: string) {
    return () => {
      const previous = [...(workspaceProfile.muted_genres ?? [])];
      const next = previous.filter((entry) => entry.key !== key);
      if (next.length !== previous.length) {
        workspaceProfile = {
          ...workspaceProfile,
          muted_genres: next,
        };
      }
      if (bannerKey) {
        notifications.clearUndoKey(bannerKey);
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            muted_genres: previous,
          };
        },
      };
    };
  }

  function optimisticAddContentWarning(termName: string, onApplied?: () => void) {
    return () => {
      onApplied?.();
      const entry = extractContentWarningEntry(termName);
      if (!entry) return undefined;
      const previous = [...(workspaceProfile.content_warning_terms ?? [])];
      if (!previous.some((item) => item.key === entry.key)) {
        workspaceProfile = {
          ...workspaceProfile,
          content_warning_terms: [...previous, entry],
        };
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            content_warning_terms: previous,
          };
        },
      };
    };
  }

  function optimisticRemoveContentWarning(key: string) {
    return () => {
      const previous = [...(workspaceProfile.content_warning_terms ?? [])];
      const next = previous.filter((entry) => entry.key !== key);
      if (next.length !== previous.length) {
        workspaceProfile = {
          ...workspaceProfile,
          content_warning_terms: next,
        };
      }
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            content_warning_terms: previous,
          };
        },
      };
    };
  }

  function optimisticSetContentWarningMode(mode: ContentWarningMode) {
    return () => {
      const previous = normalizeContentWarningMode(
        workspaceProfile.content_warning_mode,
      );
      workspaceProfile = {
        ...workspaceProfile,
        content_warning_mode: mode,
      };
      return {
        rollback() {
          workspaceProfile = {
            ...workspaceProfile,
            content_warning_mode: previous,
          };
        },
      };
    };
  }

  function optimisticDecision(formData: FormData) {
    const id = Number(formData.get("id"));
    const status = String(formData.get("status") ?? "");
    if (
      !Number.isInteger(id) ||
      !["saved", "rejected", "maybe_later", "dnf", "recommended"].includes(status)
    ) {
      return undefined;
    }
    const existing = allBooks.find((item) => item.id === id);
    const targetStatus =
      status === "recommended" &&
      existing &&
      (existing.status === "saved" || existing.status === "imported") &&
      !isBookRestorable(existing)
        ? "new"
        : status;
    // Re-saving a book that is already shortlisted keeps its original saved date.
    const optimisticSavedAt =
      targetStatus === "saved"
        ? existing?.status === "saved" && existing.saved_at
          ? existing.saved_at
          : new Date().toISOString()
        : undefined;
    if (openDnfSelectorBookId === id) {
      openDnfSelectorBookId = null;
    }
    if (openDeferBookId === id) {
      openDeferBookId = null;
    }
    let optimisticDnfMeta:
      | {
          dnf_reason: DnfReason | null;
          affects_taste: boolean | null;
          dnf_stopped_at?: string | null;
          defer_until?: string | null;
          defer_reason?: DeferReason | null;
          defer_return_status?: DeferReturnStatus | null;
        }
      | undefined;
    if (targetStatus === "dnf") {
      const parsedReason = normalizeDnfReason(formData.get("dnf_reason"));
      const parsedAffects = normalizeDnfAffectsTaste(
        formData.get("affects_taste"),
      );
      const resolvedAffects =
        parsedAffects !== null
          ? parsedAffects
          : defaultDnfAffectsTaste(parsedReason);
      const parsedStoppedAt = !resolvedAffects
        ? normalizeDnfStoppedAt(formData.get("dnf_stopped_at"))
        : null;
      const parsedDeferUntil = !resolvedAffects
        ? normalizeDeferUntil(formData.get("defer_until"))
        : null;
      const parsedDeferReason =
        parsedDeferUntil !== null
          ? (normalizeDeferReason(formData.get("defer_reason")) ?? "date")
          : null;
      const parsedDeferReturn: DeferReturnStatus | null =
        parsedDeferUntil !== null
          ? existing?.status === "imported" ||
            existing?.defer_return_status === "imported"
            ? "imported"
            : "saved"
          : null;
      optimisticDnfMeta = {
        dnf_reason: parsedReason,
        affects_taste: resolvedAffects,
        dnf_stopped_at: parsedStoppedAt,
        defer_until: parsedDeferUntil,
        defer_reason: parsedDeferReason,
        defer_return_status: parsedDeferReturn,
      };
    } else if (existing?.status === "dnf") {
      optimisticDnfMeta = { dnf_reason: null, affects_taste: null };
    }
    return optimisticBookStatus(
      id,
      targetStatus,
      true,
      optimisticSavedAt,
      optimisticDnfMeta,
    );
  }

  function optimisticUndoDecision(formData: FormData): OptimisticChange | void {
    const ids = [
      ...new Set(
        formData
          .getAll("id")
          .map((value) => Number(value))
          .filter((id) => Number.isInteger(id)),
      ),
    ];
    if (!ids.length) return;
    const entries = ids.map((id) => {
      const undoSnapshot = undoBookSnapshots.get(id);
      const restoredStatus = undoSnapshot?.previousStatus ?? "recommended";
      const fallbackBook = allBooks.find((item) => item.id === id);
      const snapshot =
        undoSnapshot?.book ?? (fallbackBook ? { ...fallbackBook } : undefined);
      const previousOverride = bookStatusOverrides[id];
      return { id, undoSnapshot, restoredStatus, snapshot, previousOverride };
    });
    const expectedEpoch = discoverSession.getEpoch();
    const nextOverrides = { ...bookStatusOverrides };
    for (const entry of entries) {
      nextOverrides[entry.id] = entry.restoredStatus;
    }
    bookStatusOverrides = nextOverrides;
    return {
      commit: (result?: ActionResultLike) => {
        if (discoverSession.getEpoch() !== expectedEpoch) return;
        const serverBooksDelta = (result?.data as ActionResponseData | undefined)
          ?.delta?.books;
        if (Array.isArray(serverBooksDelta)) {
          const next = { ...bookStatusOverrides };
          let changed = false;
          for (const entry of entries) {
            if (next[entry.id] === entry.restoredStatus) {
              if (entry.previousOverride === undefined) delete next[entry.id];
              else next[entry.id] = entry.previousOverride;
              changed = true;
            }
            undoBookSnapshots.delete(entry.id);
          }
          if (changed) bookStatusOverrides = next;
          pruneShortlistPositionOverrides(entries.map((entry) => entry.id));
          // The server delta was already applied via applyActionDelta before
          // this commit, using any stale saved_at override still present at
          // that point. For a book undo returns to the shortlist, explicitly
          // restore its pre-decision saved date in the slices and drop the
          // stale override so it cannot mask that date.
          const serverDeltaById = new Map<number, BookStatusDelta>();
          for (const serverEntry of serverBooksDelta) {
            if (
              Number.isInteger(serverEntry.id) &&
              serverEntry.id > 0 &&
              serverEntry.status
            ) {
              serverDeltaById.set(serverEntry.id, serverEntry);
            }
          }
          const savedAtPatches: BookStatusDelta[] = [];
          const fallbackMap = new Map<number, PageBook>();
          for (const entry of entries) {
            if (entry.snapshot) fallbackMap.set(entry.id, entry.snapshot);
            const keepsSavedAt =
              entry.restoredStatus === "saved" || entry.restoredStatus === "imported";
            if (!keepsSavedAt) continue;
            const serverEntry = serverDeltaById.get(entry.id);
            if (serverEntry?.status !== "saved" && serverEntry?.status !== "imported") {
              continue;
            }
            if (bookSavedAtOverrides[entry.id] !== undefined) {
              const nextSavedAt = { ...bookSavedAtOverrides };
              delete nextSavedAt[entry.id];
              bookSavedAtOverrides = nextSavedAt;
            }
            if (serverEntry.saved_at === undefined && entry.snapshot) {
              savedAtPatches.push({
                id: entry.id,
                status: serverEntry.status,
                saved_at: entry.snapshot.saved_at ?? null,
              });
            }
          }
          if (savedAtPatches.length > 0) {
            const sliceRunIds = new Map<number, SliceRecommendationRunIds>();
            for (const entry of entries) {
              if (entry.undoSnapshot) {
                sliceRunIds.set(entry.id, entry.undoSnapshot.sliceRunIds);
              }
            }
            commitBookStatusDeltas(savedAtPatches, fallbackMap, {
              sliceRunIds,
              skipRefill: true,
            });
          }
          return;
        }
        const pendingCommits: BookStatusDelta[] = [];
        const fallbackMap = new Map<number, PageBook>();
        for (const entry of entries) {
          if (entry.snapshot) fallbackMap.set(entry.id, entry.snapshot);
          if (bookStatusOverrides[entry.id] === entry.restoredStatus) {
            // Undo returns a shortlisted book to its pre-decision saved date.
            const keepsSavedAt =
              entry.restoredStatus === "saved" || entry.restoredStatus === "imported";
            pendingCommits.push({
              id: entry.id,
              status: entry.restoredStatus,
              ...(keepsSavedAt
                ? {
                    saved_at: entry.snapshot?.saved_at ?? null,
                    shortlist_position: entry.snapshot?.shortlist_position ?? null,
                  }
                : { shortlist_position: null }),
            });
            if (keepsSavedAt && bookSavedAtOverrides[entry.id] !== undefined) {
              const nextSavedAt = { ...bookSavedAtOverrides };
              delete nextSavedAt[entry.id];
              bookSavedAtOverrides = nextSavedAt;
            }
          }
        }
        if (pendingCommits.length > 0) {
          const sliceRunIds = new Map<number, SliceRecommendationRunIds>();
          for (const entry of entries) {
            if (entry.undoSnapshot) {
              sliceRunIds.set(entry.id, entry.undoSnapshot.sliceRunIds);
            }
          }
          commitBookStatusDeltas(pendingCommits, fallbackMap, { sliceRunIds });
        }
        for (const entry of entries) {
          undoBookSnapshots.delete(entry.id);
        }
      },
      rollback: () => {
        if (discoverSession.getEpoch() !== expectedEpoch) return;
        const reverted = { ...bookStatusOverrides };
        for (const entry of entries) {
          if (reverted[entry.id] !== entry.restoredStatus) continue;
          if (entry.previousOverride === undefined) delete reverted[entry.id];
          else reverted[entry.id] = entry.previousOverride;
        }
        bookStatusOverrides = reverted;
      },
    };
  }

  function optimisticRead(formData: FormData) {
    const id = Number(formData.get("id"));
    return Number.isInteger(id) ? optimisticBookStatus(id, "read") : undefined;
  }

  function optimisticShortlistRead(formData: FormData) {
    const change = optimisticRead(formData);
    return {
      beforeUpdate: () => closeMarkRead(),
      commit: (result?: ActionResultLike) => {
        change?.commit?.(result);
        closeMarkRead({ force: true });
      },
      rollback: () => change?.rollback?.(),
    };
  }

  function optimisticImport(
    formData: FormData,
    onImported?: (id: number) => void,
  ): OptimisticChange | undefined {
    const id = Number(formData.get("id"));
    if (!Number.isInteger(id)) return undefined;
    if (allBooks.find((item) => item.id === id)?.status === "read") return undefined;
    const expectedEpoch = discoverSession.getEpoch();
    return {
      commit: (result?: ActionResultLike) => {
        if (discoverSession.getEpoch() !== expectedEpoch) return;
        const serverBooksDelta = (result?.data as ActionResponseData | undefined)
          ?.delta?.books;
        const importedByServer = Array.isArray(serverBooksDelta)
          ? serverBooksDelta.some(
              (entry) => entry.id === id && entry.status === "imported",
            )
          : true;
        if (importedByServer) {
          notifications.clearUndoForBook(id);
          undoBookSnapshots.delete(id);
          onImported?.(id);
        }
      },
    };
  }

  function optimisticDetailsImport(formData: FormData): OptimisticChange | undefined {
    return optimisticImport(formData, (id) => {
      if (detailsBookId === id) closeBookDetails();
    });
  }

  function optimisticShortlistBulk(formData: FormData): OptimisticChange | void {
    const ids = [...new Set(
      formData
        .getAll("ids")
        .map((value) => Number(value))
        .filter((id) => Number.isInteger(id)),
    )];
    const changes = ids.map((id) => optimisticBookStatus(id, "saved", true)).filter(Boolean) as OptimisticChange[];
    return {
      commit: (result?: ActionResultLike) => {
        changes.forEach((change) => change.commit?.(result));
        clearDigestSelection();
      },
      rollback: () => changes.forEach((change) => change.rollback?.()),
    };
  }

  function optimisticSourceToggle(formData: FormData) {
    const id = Number(formData.get("id"));
    const source = workspaceSources.find((item) => item.id === id);
    if (!source) return;
    const previous = sourceEnabledOverrides[id];
    const nextValue = !(previous ?? Boolean(source.enabled));
    sourceEnabledOverrides = { ...sourceEnabledOverrides, [id]: nextValue };
    return {
      commit: () => {
        if (sourceEnabledOverrides[id] !== nextValue) return;
        const next = { ...sourceEnabledOverrides };
        delete next[id];
        sourceEnabledOverrides = next;
      },
      rollback: () => {
        if (sourceEnabledOverrides[id] !== nextValue) return;
        const next = { ...sourceEnabledOverrides };
        if (previous === undefined) delete next[id];
        else next[id] = previous;
        sourceEnabledOverrides = next;
      },
    };
  }

  function optimisticBulkSourceToggle(formData: FormData) {
    const rawEnabled = String(formData.get("enabled") ?? "").trim().toLowerCase();
    if (!["0", "1", "true", "false"].includes(rawEnabled)) return;
    const nextValue = rawEnabled === "1" || rawEnabled === "true";
    const rawIds = String(formData.get("sourceIds") ?? "")
      .split(",")
      .map((part) => Number(part.trim()))
      .filter((id) => Number.isInteger(id) && id > 0);
    const ids = [...new Set(rawIds)].filter((id) =>
      workspaceSources.some((item) => item.id === id),
    );
    if (ids.length === 0) return;

    const previousById = new Map<number, boolean | undefined>();
    const updated = { ...sourceEnabledOverrides };
    for (const id of ids) {
      previousById.set(id, sourceEnabledOverrides[id]);
      updated[id] = nextValue;
    }
    sourceEnabledOverrides = updated;
    return {
      commit: () => {
        const next = { ...sourceEnabledOverrides };
        let changed = false;
        for (const id of ids) {
          if (next[id] === nextValue) {
            delete next[id];
            changed = true;
          }
        }
        if (changed) sourceEnabledOverrides = next;
      },
      rollback: () => {
        const next = { ...sourceEnabledOverrides };
        let changed = false;
        for (const id of ids) {
          if (next[id] === nextValue) {
            const previous = previousById.get(id);
            if (previous === undefined) delete next[id];
            else next[id] = previous;
            changed = true;
          }
        }
        if (changed) sourceEnabledOverrides = next;
      },
    };
  }

  function optimisticDefaultToggle() {
    const previous = defaultSourceEnabledOverride;
    const nextValue = !defaultSourceEnabled;
    defaultSourceEnabledOverride = nextValue;
    return {
      commit: () => {
        if (defaultSourceEnabledOverride === nextValue) defaultSourceEnabledOverride = null;
      },
      rollback: () => {
        if (defaultSourceEnabledOverride === nextValue) defaultSourceEnabledOverride = previous;
      },
    };
  }

  function optimisticLibrarr(formData: FormData, context?: OptimisticContext) {
    const isDisconnect =
      context?.action.search.includes("/disconnectLibrar") ||
      context?.submitter?.getAttribute("formaction")?.includes("disconnectLibrar");
    if (isDisconnect) {
      librarrUrlOverride = "";
      librarrConnectedOverride = false;
      return {
        commit: () => {
          if (librarrUrlOverride === "") librarrUrlOverride = null;
          librarrConnectedOverride = null;
        },
        rollback: () => {
          librarrUrlOverride = null;
          librarrConnectedOverride = null;
          librarrMediaTypeOverride = null;
        },
      };
    }
    const nextUrl = String(formData.get("url") ?? "").trim();
    const nextMediaType = String(formData.get("mediaType")) as MediaType;
    librarrUrlOverride = nextUrl;
    librarrMediaTypeOverride = nextMediaType;
    librarrConnectedOverride = Boolean(String(formData.get("apiKey") ?? "").trim()) || librarrConnected;
    return {
      commit: () => {
        if (librarrUrlOverride === nextUrl) librarrUrlOverride = null;
        if (librarrMediaTypeOverride === nextMediaType) librarrMediaTypeOverride = null;
        librarrConnectedOverride = null;
      },
      rollback: () => {
        librarrUrlOverride = null;
        librarrConnectedOverride = null;
        librarrMediaTypeOverride = null;
      },
    };
  }

  function formatRelease(value: string | null, kind: string | null = null) {
    if (!value) return "";
    const parsed = parseReleaseDateParts(value, kind === "source" ? null : kind);
    if (!parsed) return "";
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    if (parsed.month === null) {
      const isPast = parsed.year < today.getFullYear();
      return `${isPast ? "Published" : "Publishes"} ${parsed.year}`;
    }
    if (parsed.day === null) {
      const monthDate = new Date(parsed.year, parsed.month - 1, 1);
      const label = monthDate.toLocaleDateString("en-US", {
        month: "short",
        year: "numeric",
      });
      const currentYear = today.getFullYear();
      const currentMonth = today.getMonth() + 1;
      const isPast =
        parsed.year < currentYear ||
        (parsed.year === currentYear && parsed.month < currentMonth);
      return `${isPast ? "Published" : "Publishes"} ${label}`;
    }
    const date = new Date(parsed.year, parsed.month - 1, parsed.day);
    if (Number.isNaN(date.valueOf())) return "";
    const label = date.toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
    return `${date < today ? "Published" : "Publishes"} ${label}`;
  }

  const discoverSession = createDiscoverSessionController<PageBook>({
    pageSize: DISCOVER_PAGE_SIZE,
    initialLimit: 24,
    fallbackError: "Recommendations could not be loaded.",
    onRefreshReady: () => {
      pruneInactiveUndoBookSnapshots();
      if (hasActiveDiscoverFilter) {
        reloadFilteredDiscover();
      }
    },
    getContext: () => ({
      profileId: data.user?.profile_id ?? "",
      headers: profileHeaders,
      activeView,
      hasActiveFilter: hasActiveDiscoverFilter,
      activeFilterKey: activeDiscoverFilterKey,
      search: discoverSearch,
      searchMode: discoverSearchMode,
      genre: discoverGenres[0] ?? "",
      genres: discoverGenres,
      length: discoverLength,
      excludeGenres: discoverExcludedGenres,
      sourceId: effectiveDiscoverSourceId,
      seriesMode: discoverSeriesMode,
      authorFamiliarity: discoverAuthorFamiliarity,
      similarToRead,
      similarToCandidate,
      similarToList,
      similarToReads,
      similarToCandidates,
      notSimilarToReads,
      notSimilarToCandidates,
      publishedAfter: discoverPublishedAfter,
      publishedBefore: discoverPublishedBefore,
      releaseStatus: discoverReleaseStatus,
      award: discoverAward,
      honorLevel: discoverHonorLevel,
      translatedOnly: discoverTranslatedOnly,
      originalLanguage: discoverOriginalLanguage,
      country: discoverCountry,
      countryFamiliarity: discoverCountryFamiliarity,
      settingPlace: discoverSettingPlace,
      settingPeriod: discoverSettingPeriod,
      moods: discoverMoods,
      pace: discoverPace,
      moodStrictness: discoverEffectiveMoodStrictness,
      sort: discoverSort,
      digestRequested,
      digestVisible,
      ssrRunId: data.recommendation_run_id ?? "",
    }),
    getSlices: () => ({
      workspaceBooks: workspaceDiscoverBooks,
      workspaceShortlistBooks,
      workspaceDecisions,
      workspaceDigestBooks,
      additionalDiscoverBooks,
      additionalDecisionBooks,
      filteredDiscoverBooks,
      queriedDecisionBooks,
      detachedBooks,
      unfilteredDiscoverOffset,
      unfilteredDiscoverHasMore,
      filteredDiscoverOffset,
      filteredDiscoverHasMore,
      filteredDiscoverLoadedKey,
      unfilteredDecisionOffset,
      queriedDecisionOffset,
      discoverVisibleCount,
      discoverViewCount: discoverViewBooks.length,
      discoverVisibleBooksCount: discoverViewVisibleBooks.length,
      activeRunIdOverride,
      discoverSessionInitializedOverride,
      discoverLoading,
      filteredDiscoverPending,
      bookStatusOverrides,
      pendingOverrideIds: getPendingBookOverrideIds(),
      activeFilterMatcher: (candidate) =>
        matchesBookFilter(
          candidate,
          discoverSearchMode === "semantic" ? "" : discoverSearch,
          discoverGenres,
          effectiveDiscoverSourceId,
          discoverExcludedGenres,
          discoverPublishedAfter,
          discoverPublishedBefore,
          discoverEffectiveMoodStrictness &&
            discoverEffectiveMoodStrictness !== "exact"
            ? ""
            : discoverLength,
          discoverSeriesMode,
          discoverAuthorFamiliarity,
          discoverReleaseStatus,
        ) &&
        matchesBookAwardFilter(candidate.awards, {
          award: discoverAward,
          honorLevel: discoverHonorLevel,
        }) &&
        matchesWorldCoverageFilter(candidate, {
          translatedOnly: discoverTranslatedOnly,
          originalLanguage: discoverOriginalLanguage,
          country: discoverCountry,
          countryFamiliarity: discoverCountryFamiliarity,
          readCountries: readCountriesForFilter,
        }) &&
        matchesSettingPlaceFilter(
          candidate.setting_places,
          discoverSettingPlace,
        ) &&
        matchesSettingPeriodFilter(
          candidate.setting_periods,
          discoverSettingPeriod,
        ) &&
        (discoverMoodStrictness === "exact"
          ? matchesMoodsAndPaceFilter(candidate, discoverMoods, discoverPace)
          : true),
      queriedDecisionApiStatus: activeDecisionApiStatus,
      hasLoadedQueriedDecisions: queriedDecisionLoadedKey !== "",
      queriedDecisionMatcher: (candidate) =>
        matchesBookFilter(candidate, decisionsSearch, decisionsGenre),
    }),
    applyState: (patch) => {
      if (patch.workspaceBooks !== undefined) {
        workspaceDiscoverBooks = patch.workspaceBooks;
        if (
          "activeRunIdOverride" in patch ||
          patch.discoverSessionInitializedOverride !== undefined
        ) {
          activeRunBooksSnapshot = patch.workspaceBooks;
        }
      }
      if (patch.workspaceShortlistBooks !== undefined) {
        workspaceShortlistBooks = patch.workspaceShortlistBooks;
      }
      if (patch.workspaceDecisions !== undefined) workspaceDecisions = patch.workspaceDecisions;
      if ("workspaceDigestBooks" in patch) workspaceDigestBooks = patch.workspaceDigestBooks;
      if (patch.additionalDiscoverBooks !== undefined) additionalDiscoverBooks = patch.additionalDiscoverBooks;
      if (patch.additionalDecisionBooks !== undefined) additionalDecisionBooks = patch.additionalDecisionBooks;
      if (patch.filteredDiscoverBooks !== undefined) filteredDiscoverBooks = patch.filteredDiscoverBooks;
      if (patch.queriedDecisionBooks !== undefined) queriedDecisionBooks = patch.queriedDecisionBooks;
      if (patch.detachedBooks !== undefined) detachedBooks = patch.detachedBooks;
      if (patch.bookStatusOverrides !== undefined) bookStatusOverrides = patch.bookStatusOverrides;
      if (patch.unfilteredDiscoverOffset !== undefined) unfilteredDiscoverOffset = patch.unfilteredDiscoverOffset;
      if (patch.unfilteredDiscoverHasMore !== undefined) unfilteredDiscoverHasMore = patch.unfilteredDiscoverHasMore;
      if (patch.filteredDiscoverOffset !== undefined) filteredDiscoverOffset = patch.filteredDiscoverOffset;
      if (patch.filteredDiscoverHasMore !== undefined) filteredDiscoverHasMore = patch.filteredDiscoverHasMore;
      if (patch.filteredDiscoverLoadedKey !== undefined) {
        filteredDiscoverLoadedKey = patch.filteredDiscoverLoadedKey;
        if (patch.filteredDiscoverLoadedKey !== "") {
          filteredDiscoverCommitted = true;
        }
      }
      if (patch.filteredDiscoverPending !== undefined) filteredDiscoverPending = patch.filteredDiscoverPending;
      if ("discoverSimilarAnchor" in patch && patch.discoverSimilarAnchor !== undefined) {
        discoverSimilarAnchor = patch.discoverSimilarAnchor;
      }
      if ("discoverSemanticSearch" in patch && patch.discoverSemanticSearch !== undefined) {
        discoverSemanticSearch = patch.discoverSemanticSearch;
      }
      if (patch.unfilteredDecisionOffset !== undefined) unfilteredDecisionOffset = patch.unfilteredDecisionOffset;
      if (patch.queriedDecisionOffset !== undefined) queriedDecisionOffset = patch.queriedDecisionOffset;
      if (patch.discoverVisibleCount !== undefined) discoverVisibleCount = patch.discoverVisibleCount;
      if ("activeRunIdOverride" in patch) activeRunIdOverride = patch.activeRunIdOverride ?? null;
      if (patch.discoverSessionInitializedOverride !== undefined) {
        discoverSessionInitializedOverride = patch.discoverSessionInitializedOverride;
      }
      if (patch.discoverSessionStarting !== undefined) discoverSessionStarting = patch.discoverSessionStarting;
      if (patch.discoverLoading !== undefined) discoverLoading = patch.discoverLoading;
      if (patch.discoverLoadError !== undefined) discoverLoadError = patch.discoverLoadError;
      if (patch.discoverRunRetryMode !== undefined) discoverRunRetryMode = patch.discoverRunRetryMode;
      if (patch.recommendationsImmediate !== undefined) recommendationsImmediate = patch.recommendationsImmediate;
    },
  });

  async function startOrRefreshDiscoverRun(forceNew = false) {
    await discoverSession.startOrRefreshRun(forceNew);
  }

  async function fetchInitialFilteredDiscover(
    key: string,
    searchQuery: string,
    selectedGenre: string | readonly string[],
    selectedSourceId: number | null = null,
    selectedSimilarToRead: number | null = null,
    selectedSimilarToCandidate: number | null = null,
    selectedSimilarToList: number | null = null,
    selectedExcludeGenres: readonly string[] = [],
    selectedPublishedAfter: number | null = null,
    selectedPublishedBefore: number | null = null,
    selectedLength: BookLengthBucket = "",
    selectedSeriesMode: SeriesMode = "all",
    selectedAuthorFamiliarity: AuthorFamiliarity = "all",
    selectedReleaseStatus: ReleaseStatus = "all",
    selectedSearchMode: SearchMode = "literal",
    selectedSort: DiscoverSort = "score",
    selectedAward = "",
    selectedHonorLevel: HonorLevelFilter = "",
    selectedTranslatedOnly = false,
    selectedOriginalLanguage = "",
    selectedCountry = "",
    selectedCountryFamiliarity: CountryFamiliarity = "all",
    selectedSettingPlace = "",
    selectedSettingPeriod = "",
    selectedMoods: readonly BookMood[] = [],
    selectedPace: BookPaceFilter = "",
    selectedMoodStrictness?: MoodStrictness,
    selectedSimilarToReads: readonly number[] = [],
    selectedSimilarToCandidates: readonly number[] = [],
    selectedNotSimilarToReads: readonly number[] = [],
    selectedNotSimilarToCandidates: readonly number[] = [],
  ) {
    await discoverSession.fetchInitialFiltered(
      key,
      searchQuery,
      selectedGenre,
      selectedSourceId,
      selectedSimilarToRead,
      selectedSimilarToCandidate,
      selectedSimilarToList,
      selectedExcludeGenres,
      selectedPublishedAfter,
      selectedPublishedBefore,
      selectedLength,
      selectedSeriesMode,
      selectedAuthorFamiliarity,
      selectedReleaseStatus,
      selectedSearchMode,
      selectedSort,
      selectedAward,
      selectedHonorLevel,
      selectedTranslatedOnly,
      selectedOriginalLanguage,
      selectedCountry,
      selectedCountryFamiliarity,
      selectedSettingPlace,
      selectedSettingPeriod,
      selectedMoods,
      selectedPace,
      selectedMoodStrictness,
      selectedSimilarToReads,
      selectedSimilarToCandidates,
      selectedNotSimilarToReads,
      selectedNotSimilarToCandidates,
    );
  }

  function reloadFilteredDiscover() {
    void discoverSession.reloadFiltered();
  }

  type PagedLoadOptions = {
    autoRefill?: boolean;
    focusSnapshot?: CardFocusSnapshot | null;
  };

  type PostPaginationFocusContext = PagedLoadOptions & {
    priorActive?: Element | null;
    hadFocusBeforeLoad?: boolean;
    priorCardCount?: number;
  };

  function capturePostPaginationFocusContext(
    options?: PagedLoadOptions,
  ): PostPaginationFocusContext {
    const priorActive =
      typeof document !== "undefined" && document.activeElement instanceof Element
        ? document.activeElement
        : null;
    const hadFocusBeforeLoad =
      typeof document !== "undefined" && !isDocumentFocusLost(document, priorActive);
    return {
      ...options,
      priorActive,
      hadFocusBeforeLoad,
      priorCardCount: getActiveBookCards().length,
    };
  }

  function ensurePaginationFocusVisible(target: HTMLElement | null | undefined) {
    if (!target || typeof window === "undefined") return;
    const rect = target.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const viewportHeight = window.innerHeight || 0;
    if (viewportHeight <= 0) return;
    const rootStyle =
      typeof getComputedStyle === "function"
        ? getComputedStyle(document.documentElement)
        : null;
    const clearTop = Math.max(
      0,
      Number.parseFloat(rootStyle?.scrollPaddingTop ?? "0") || 0,
    );
    const clearBottom = Math.max(
      clearTop,
      viewportHeight -
        Math.max(0, Number.parseFloat(rootStyle?.scrollPaddingBottom ?? "0") || 0),
    );
    if (rect.top < clearTop || rect.bottom > clearBottom) {
      target.scrollIntoView({ behavior: "instant", block: "nearest" });
      syncStickyShell(target);
    }
  }

  async function reconcilePostPaginationFocus(context?: PostPaginationFocusContext) {
    if (typeof document === "undefined") return;
    await tick();
    const activeEl = document.activeElement;
    if (
      activeEl instanceof HTMLElement &&
      activeEl.closest("[data-pagination-footer]") &&
      isFocusableTarget(activeEl)
    ) {
      ensurePaginationFocusVisible(activeEl);
    }
    const autoRefill = Boolean(context?.autoRefill);
    const priorActive = context?.priorActive ?? null;
    if (
      !autoRefill &&
      (!context?.hadFocusBeforeLoad || !priorActive || isFocusableTarget(priorActive))
    ) {
      return;
    }
    const snapshot =
      context?.focusSnapshot ??
      (context?.priorCardCount != null
        ? { bookId: null, cardIndex: context.priorCardCount, action: null }
        : null);
    const parkedOnHeading =
      autoRefill &&
      activeEl instanceof HTMLElement &&
      activeEl.hasAttribute("data-view-heading");
    if (!isFocusLost() && !parkedOnHeading) return;
    const nextTarget = resolveFocusTarget(
      resolveCardHandoffTargets(snapshot, {
        preferPrimaryAction: !snapshot?.action || snapshot.action === "read-menu",
      }),
    );
    if (nextTarget) {
      nextTarget.focus({ preventScroll: true });
      ensurePaginationFocusVisible(nextTarget);
    }
  }

  async function loadMoreDiscover(options?: PagedLoadOptions) {
    if (
      !hydratedSlices.discover ||
      discoverLoading ||
      discoverQueryPending ||
      digestRequested ||
      digestVisible
    ) {
      return;
    }
    if (
      actionJobCoordinator.hasPendingDiscoverRefresh() ||
      jobTrackerState.scoringActive
    ) {
      const focusContext = capturePostPaginationFocusContext(options);
      discoverLoading = true;
      try {
        if (await actionJobCoordinator.flushBeforeDiscoverPagination()) {
          await reconcilePostPaginationFocus(focusContext);
          return;
        }
      } finally {
        discoverLoading = false;
      }
    }
    if (
      discoverVisibleCount >= discoverViewBooks.length &&
      effectiveDiscoverHasMore &&
      (await actionJobCoordinator.flushBeforeDiscoverPagination())
    ) {
      return;
    }
    const focusContext = capturePostPaginationFocusContext(options);
    const outcome = await discoverSession.loadMore();
    if (outcome?.status === "ready" || outcome?.status === "error") {
      await reconcilePostPaginationFocus(focusContext);
    }
  }

  async function retryDiscover() {
    if (discoverSessionStarting || discoverLoading) return;
    const retryFocusContext = captureRetryFocusContext();
    const focusContext = capturePostPaginationFocusContext();
    const outcome = (await discoverSession.retry()) as
      | { status?: string }
      | undefined;
    if (outcome?.status === "error") {
      await tick();
      const restored = reconcileRetryFocusAfterUpdate({
        context: retryFocusContext,
        outcome: "error",
        retryTargets: [
          '[data-empty-view-retry="discover"]',
          "[data-discover-footer-retry]",
          "[data-pagination-footer] button:not(:disabled)",
        ],
        recoveryTargets: ["[data-view-heading]"],
      });
      if (restored) {
        ensurePaginationFocusVisible(restored);
        return;
      }
      await reconcilePostPaginationFocus(focusContext);
    } else if (outcome?.status === "ready") {
      await reconcilePostPaginationFocus(focusContext);
    }
  }

  async function fetchInitialQueriedDecisions(
    key: string,
    apiStatus: RecommendationsStatus,
    searchQuery: string,
    selectedGenre: string,
  ) {
    const capturedProfileId = data.user?.profile_id ?? "";
    const requestSeq = untrack(() => discoverSession.beginReload());
    return runPagedRecommendationsRequest<PageBook>({
      query: {
        status: apiStatus,
        limit: DECISION_PAGE_SIZE,
        offset: 0,
        search: searchQuery,
        genre: selectedGenre,
      },
      headers: profileHeaders,
      fallbackError: "Past decisions could not be loaded.",
      getController: () => decisionQueryAbortController,
      setController: (controller) => {
        decisionQueryAbortController = controller;
      },
      setLoading: (loading) => {
        decisionsLoading = loading;
      },
      setError: (message) => {
        decisionsLoadError = message;
      },
      isCurrent: () =>
        activeView === "decisions" &&
        activeDecisionQueryKey === key &&
        (data.user?.profile_id ?? "") === capturedProfileId,
      onSuccess: (result) => {
        queriedDecisionBooks = result.items;
        queriedDecisionOffset = result.items.length;
        queriedDecisionsHasMore = result.items.length > 0 && result.hasMore;
        queriedDecisionLoadedKey = key;
        queriedDecisionPending = false;
        discoverSession.reapplyCommittedDeltasAfter(requestSeq);
        recommendationsImmediate = true;
      },
      onError: () => {
        queriedDecisionBooks = [];
        queriedDecisionOffset = 0;
        queriedDecisionsHasMore = false;
        queriedDecisionLoadedKey = key;
        queriedDecisionPending = false;
      },
    });
  }

  function reloadQueriedDecisions() {
    if (!isQueriedDecisionMode) return;
    const retryFocusContext = captureRetryFocusContext();
    recommendationsImmediate = true;
    decisionsLoadError = "";
    queriedDecisionPending = true;
    void fetchInitialQueriedDecisions(
      activeDecisionQueryKey,
      activeDecisionApiStatus,
      decisionsSearch.trim(),
      decisionsGenre.trim(),
    ).then(async (outcome) => {
      if (outcome.status !== "ready" && outcome.status !== "error") return;
      await tick();
      const restored = reconcileRetryFocusAfterUpdate({
        context: retryFocusContext,
        outcome: outcome.status,
        retryTargets: '[data-empty-view-retry="decisions"]',
        recoveryTargets: [
          ...resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
          '[data-view="recommendations"] button:not(:disabled)',
          "[data-view-heading]",
        ],
      });
      if (restored) {
        ensurePaginationFocusVisible(restored);
      }
    });
  }

  async function loadMoreDecisions(options?: PagedLoadOptions) {
    const queriedMode = isQueriedDecisionMode;
    if (
      !hydratedSlices.decisions ||
      decisionsLoading ||
      queriedDecisionPending ||
      (queriedMode && queriedDecisionLoadedKey !== activeDecisionQueryKey) ||
      !decisionsHasMore
    ) {
      return;
    }
    const expectedKey = activeDecisionQueryKey;
    const capturedProfileId = data.user?.profile_id ?? "";
    const apiStatus = activeDecisionApiStatus;
    const offset = queriedMode ? queriedDecisionOffset : unfilteredDecisionOffset;
    const requestSeq = untrack(() => discoverSession.beginReload());
    const focusContext = capturePostPaginationFocusContext(options);
    const outcome = await runPagedRecommendationsRequest<PageBook>({
      query: {
        status: apiStatus,
        limit: DECISION_PAGE_SIZE,
        offset,
        ...(queriedMode
          ? {
              search: decisionsSearch.trim(),
              genre: decisionsGenre.trim(),
            }
          : {}),
      },
      headers: profileHeaders,
      fallbackError: "Past decisions could not be loaded.",
      getController: () => decisionQueryAbortController,
      setController: (controller) => {
        decisionQueryAbortController = controller;
      },
      setLoading: (loading) => {
        decisionsLoading = loading;
      },
      setError: (message) => {
        decisionsLoadError = message;
      },
      isCurrent: () =>
        activeView === "decisions" &&
        (data.user?.profile_id ?? "") === capturedProfileId &&
        (!queriedMode || activeDecisionQueryKey === expectedKey),
      onSuccess: (result) => {
        const nextHasMore = result.items.length > 0 && result.hasMore;
        if (queriedMode) {
          const appended = appendPagedBooks({
            current: queriedDecisionBooks,
            incoming: result.items,
            offset,
          });
          queriedDecisionBooks = appended.items;
          queriedDecisionOffset = appended.nextOffset;
          queriedDecisionsHasMore = nextHasMore;
        } else {
          const appended = appendPagedBooks({
            current: additionalDecisionBooks,
            incoming: result.items,
            offset,
            exclude: workspaceDecisions,
          });
          additionalDecisionBooks = appended.items;
          unfilteredDecisionOffset = appended.nextOffset;
          decisionsHasMoreOverride = nextHasMore;
        }
        discoverSession.reapplyCommittedDeltasAfter(requestSeq);
        recommendationsImmediate = true;
      },
    });
    if (outcome.status === "ready" || outcome.status === "error") {
      await reconcilePostPaginationFocus(focusContext);
    }
  }

  type SavedSemanticSnapshot = {
    key: string;
    searchQuery: string;
    genres: string[];
    excludeGenres: string[];
    publishedAfter: number | null;
    publishedBefore: number | null;
    length: BookLengthBucket;
    seriesMode: SeriesMode;
    authorFamiliarity: AuthorFamiliarity;
    releaseStatus: ReleaseStatus;
    ownedOnly: boolean;
    bookFormat: BookFormatFilter;
    challengeFilter: ShortlistChallengeFilter;
    award: string;
    honorLevel: HonorLevelFilter;
    onLoanOnly: boolean;
    onHoldOnly: boolean;
    translatedOnly: boolean;
    originalLanguage: string;
    country: string;
    countryFamiliarity: CountryFamiliarity;
    settingPlace: string;
    settingPeriod: string;
  };

  function buildSavedSemanticSnapshot(key = activeSavedSemanticKey): SavedSemanticSnapshot {
    return {
      key,
      searchQuery: savedSearch.trim(),
      genres: [...savedGenres],
      excludeGenres: [...savedExcludedGenres],
      publishedAfter: savedPublishedAfter,
      publishedBefore: savedPublishedBefore,
      length: savedLength,
      seriesMode: savedSeriesMode,
      authorFamiliarity: savedAuthorFamiliarity,
      releaseStatus: savedReleaseStatus,
      ownedOnly: savedOwnedOnly,
      bookFormat: savedBookFormat,
      challengeFilter: savedChallengeFilter,
      award: savedAward.trim(),
      honorLevel: savedHonorLevel,
      onLoanOnly: savedOnLoanOnly,
      onHoldOnly: savedOnHoldOnly,
      translatedOnly: savedTranslatedOnly,
      originalLanguage: savedOriginalLanguage.trim(),
      country: savedCountry.trim(),
      countryFamiliarity: savedCountryFamiliarity,
      settingPlace: savedSettingPlace.trim(),
      settingPeriod: savedSettingPeriod.trim(),
    };
  }

  function buildSavedSemanticQuery(
    snapshot: SavedSemanticSnapshot,
    offset: number,
  ): PagedRecommendationsQuery {
    const normalizedLength = normalizeBookLength(snapshot.length);
    return {
      status: "saved",
      limit: SAVED_SEMANTIC_PAGE_SIZE,
      offset,
      search: snapshot.searchQuery,
      searchMode: "semantic",
      ...(snapshot.genres.length > 0 ? { genres: snapshot.genres } : {}),
      ...(normalizedLength ? { length: normalizedLength } : {}),
      ...(snapshot.excludeGenres.length > 0
        ? { excludeGenres: snapshot.excludeGenres }
        : {}),
      ...(snapshot.seriesMode !== "all"
        ? { seriesMode: snapshot.seriesMode }
        : {}),
      ...(snapshot.authorFamiliarity !== "all"
        ? { authorFamiliarity: snapshot.authorFamiliarity }
        : {}),
      ...(snapshot.publishedAfter !== null
        ? { publishedAfter: snapshot.publishedAfter }
        : {}),
      ...(snapshot.publishedBefore !== null
        ? { publishedBefore: snapshot.publishedBefore }
        : {}),
      ...(snapshot.releaseStatus !== "all"
        ? { releaseStatus: snapshot.releaseStatus }
        : {}),
      ...(snapshot.ownedOnly ? { ownedOnly: true } : {}),
      ...(snapshot.bookFormat ? { bookFormat: snapshot.bookFormat } : {}),
      ...(snapshot.challengeFilter ? { challenge: snapshot.challengeFilter } : {}),
      ...(snapshot.award ? { award: snapshot.award } : {}),
      ...(snapshot.honorLevel ? { honorLevel: snapshot.honorLevel } : {}),
      ...(snapshot.onLoanOnly ? { onLoanOnly: true } : {}),
      ...(snapshot.onHoldOnly ? { onHoldOnly: true } : {}),
      ...(snapshot.translatedOnly ? { translatedOnly: true } : {}),
      ...(snapshot.originalLanguage
        ? { originalLanguage: snapshot.originalLanguage }
        : {}),
      ...(snapshot.country ? { country: snapshot.country } : {}),
      ...(snapshot.countryFamiliarity !== "all"
        ? { countryFamiliarity: snapshot.countryFamiliarity }
        : {}),
      ...(snapshot.settingPlace ? { settingPlace: snapshot.settingPlace } : {}),
      ...(snapshot.settingPeriod ? { settingPeriod: snapshot.settingPeriod } : {}),
    };
  }

  function fetchInitialSavedSemantic(snapshot: SavedSemanticSnapshot) {
    const capturedProfileId = data.user?.profile_id ?? "";
    return runPagedRecommendationsRequest<PageBook>({
      query: buildSavedSemanticQuery(snapshot, 0),
      headers: profileHeaders,
      fallbackError: "Shortlist search could not be loaded.",
      getController: () => savedSemanticAbortController,
      setController: (controller) => {
        savedSemanticAbortController = controller;
      },
      setLoading: (loading) => {
        savedSemanticLoading = loading;
      },
      setError: (message) => {
        savedSemanticError = message;
      },
      isCurrent: () =>
        activeView === "saved" &&
        activeSavedSemanticKey === snapshot.key &&
        (data.user?.profile_id ?? "") === capturedProfileId,
      onSuccess: (result) => {
        savedSemanticBooks = result.items;
        savedSemanticMeta = result.semanticSearch ?? null;
        savedSemanticOffset = result.items.length;
        savedSemanticHasMore = result.items.length > 0 && result.hasMore;
        savedSemanticLoadedKey = snapshot.key;
        savedSemanticPending = false;
        savedSemanticError = "";
        recommendationsImmediate = true;
      },
      onError: () => {
        savedSemanticBooks = [];
        savedSemanticMeta = null;
        savedSemanticOffset = 0;
        savedSemanticHasMore = false;
        savedSemanticLoadedKey = "";
        savedSemanticPending = false;
      },
    });
  }

  function retrySavedSemantic() {
    const key = activeSavedSemanticKey;
    if (!key || !hydratedSlices.saved || savedSemanticLoading) return;
    if (savedSemanticDebounceTimer) {
      clearTimeout(savedSemanticDebounceTimer);
      savedSemanticDebounceTimer = null;
    }
    const retryFocusContext = captureRetryFocusContext();
    recommendationsImmediate = true;
    savedSemanticError = "";
    savedSemanticPending = true;
    const snapshot = buildSavedSemanticSnapshot(key);
    void fetchInitialSavedSemantic(snapshot).then(async (outcome) => {
      if (outcome.status !== "ready" && outcome.status !== "error") return;
      await tick();
      const restored = reconcileRetryFocusAfterUpdate({
        context: retryFocusContext,
        outcome: outcome.status,
        retryTargets: '[data-empty-view-retry="saved"]',
        recoveryTargets: [
          ...resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
          '[data-view="recommendations"] button:not(:disabled)',
          "[data-view-heading]",
        ],
      });
      if (restored) {
        ensurePaginationFocusVisible(restored);
      }
    });
  }

  async function loadMoreSavedSemantic(options?: PagedLoadOptions) {
    const key = activeSavedSemanticKey;
    if (
      !hydratedSlices.saved ||
      !key ||
      savedSemanticLoading ||
      savedSemanticPending ||
      savedSemanticLoadedKey !== key ||
      !savedSemanticHasMore
    ) {
      return;
    }
    const capturedProfileId = data.user?.profile_id ?? "";
    const offset = savedSemanticOffset;
    const snapshot = buildSavedSemanticSnapshot(key);
    const focusContext = capturePostPaginationFocusContext(options);
    const outcome = await runPagedRecommendationsRequest<PageBook>({
      query: buildSavedSemanticQuery(snapshot, offset),
      headers: profileHeaders,
      fallbackError: "Shortlist search could not be loaded.",
      getController: () => savedSemanticAbortController,
      setController: (controller) => {
        savedSemanticAbortController = controller;
      },
      setLoading: (loading) => {
        savedSemanticLoading = loading;
      },
      setError: (message) => {
        savedSemanticError = message;
      },
      isCurrent: () =>
        activeView === "saved" &&
        activeSavedSemanticKey === key &&
        (data.user?.profile_id ?? "") === capturedProfileId,
      onSuccess: (result) => {
        const appended = appendPagedBooks({
          current: savedSemanticBooks,
          incoming: result.items,
          offset,
        });
        savedSemanticBooks = appended.items;
        savedSemanticOffset = appended.nextOffset;
        savedSemanticHasMore = result.items.length > 0 && result.hasMore;
        savedSemanticMeta = result.semanticSearch ?? savedSemanticMeta;
        savedSemanticError = "";
        recommendationsImmediate = true;
      },
    });
    if (outcome.status === "ready" || outcome.status === "error") {
      await reconcilePostPaginationFocus(focusContext);
    }
  }

  function retryEmptyViewLoad(view: "discover" | "decisions") {
    if (view === "decisions") {
      if (
        isQueriedDecisionMode &&
        (queriedDecisionLoadedKey !== activeDecisionQueryKey || !decisionsHasMore)
      ) {
        reloadQueriedDecisions();
      } else {
        void loadMoreDecisions();
      }
      return;
    }
    if (
      hasActiveDiscoverFilter &&
      (filteredDiscoverLoadedKey !== activeDiscoverFilterKey || !effectiveDiscoverHasMore)
    ) {
      reloadFilteredDiscover();
    } else {
      void loadMoreDiscover();
    }
  }

  function toggleDigestBook(id: number) {
    const next = new Set(selectedDigestIds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    selectedDigestIds = next;
  }

  let digestReviewSectionEl = $state<HTMLElement | null>(null);
  let digestSelectAllButtonEl = $state<HTMLButtonElement | null>(null);
  let digestClearButtonEl = $state<HTMLButtonElement | null>(null);
  let digestViewAllButtonEl = $state<HTMLButtonElement | null>(null);

  function selectVisibleDigestBooks(books: Array<{ id: number; status: string }>) {
    selectedDigestIds = new Set(
      books.filter((book) => book.status === "recommended").map((book) => book.id),
    );
  }

  function clearDigestSelection(options: { restoreFocus?: boolean } = { restoreFocus: true }) {
    const shouldRestoreFocus =
      options.restoreFocus !== false &&
      typeof document !== "undefined" &&
      digestClearButtonEl !== null &&
      document.activeElement === digestClearButtonEl;
    selectedDigestIds = new Set();
    if (shouldRestoreFocus) {
      (digestSelectAllButtonEl ?? digestViewAllButtonEl)?.focus();
    }
  }

  function exitDigestMode() {
    const hadDigestFocus =
      typeof document !== "undefined" &&
      digestReviewSectionEl !== null &&
      document.activeElement instanceof Node &&
      digestReviewSectionEl.contains(document.activeElement);
    if (hadDigestFocus) {
      resolveFocusTarget([
        "#main-content article [data-card-action]",
        "#main-content input[type='search']",
        "[data-view-heading]",
      ])?.focus({ preventScroll: true });
    }
    digestMode = false;
    clearDigestSelection({ restoreFocus: false });
    if (typeof window !== "undefined") {
      const currentLocation = new URL(window.location.href);
      const nextUrl = buildViewUrl(currentLocation, {
        view: activeView,
        decisionFilter,
        digestMode: false,
        searchQuery: activeView === "saved" ? savedSearch : discoverSearch,
        genres: activeView === "saved" ? savedGenres : discoverGenres,
        discoverSort: activeView === "discover" ? discoverSort : "score",
        shortlistSort: activeView === "saved" ? shortlistSort : "score",
        excludeGenres:
          activeView === "saved" ? savedExcludedGenres : discoverExcludedGenres,
        publishedAfter:
          activeView === "saved" ? savedPublishedAfter : discoverPublishedAfter,
        publishedBefore:
          activeView === "saved" ? savedPublishedBefore : discoverPublishedBefore,
        releaseStatus:
          activeView === "saved" ? savedReleaseStatus : discoverReleaseStatus,
        award: activeView === "saved" ? savedAward : discoverAward,
        honorLevel:
          activeView === "saved" ? savedHonorLevel : discoverHonorLevel,
        seriesMode: activeView === "saved" ? savedSeriesMode : discoverSeriesMode,
        authorFamiliarity:
          activeView === "saved"
            ? savedAuthorFamiliarity
            : discoverAuthorFamiliarity,
        length: activeView === "saved" ? savedLength : discoverLength,
        moods: activeView === "saved" ? savedMoods : discoverMoods,
        pace: activeView === "saved" ? savedPace : discoverPace,
        moodStrictness:
          activeView === "saved" ? savedMoodStrictness : discoverMoodStrictness,
        clearDigestPeriod: true,
      });
      void goto(nextUrl, { shallow: true });
      ensureDiscoverRunLoaded();
    }
    if (hadDigestFocus) {
      void tick().then(() => {
        if (
          typeof document === "undefined" ||
          document.activeElement === document.body ||
          document.activeElement?.hasAttribute("data-view-heading")
        ) {
          resolveFocusTarget([
            "#main-content article [data-card-action]",
            "#main-content input[type='search']",
            "[data-view-heading]",
          ])?.focus({ preventScroll: true });
        }
      });
    }
  }

  function isSourceScanning(source: PageSource): boolean {
    if (jobTrackerState.scanningSourceIds.has(source.id)) return true;
    const isSsr = typeof window === "undefined";
    if (isSsr && data.overviewJobs?.source_ids?.includes(source.id)) {
      return true;
    }
    const syncScanning =
      jobTrackerState.syncScanningSources ||
      (isSsr && Boolean(data.overviewJobs?.sync));
    if (!syncScanning) return false;
    if (source.kind !== "web" || !sourceEnabled(source)) return false;
    if (source.lifecycle !== "one_time") return true;
    return !isOneTimeSourceCompleted(source);
  }

  function getBookRunId(bookId: number) {
    const targetBook = resolveActiveSurfaceBook(bookId);
    return activeView === "discover" && targetBook?.status === "recommended"
      ? String(targetBook.recommendation_run_id || "").trim()
      : "";
  }

  function getBookAttributionRunId(bookId: number) {
    const targetBook = resolveActiveSurfaceBook(bookId);
    if (!targetBook) return "";
    if (activeView === "discover" && targetBook.status === "recommended") {
      return String(targetBook.recommendation_run_id || "").trim();
    }
    if (targetBook.status === "saved" || targetBook.status === "imported") {
      return String(targetBook.recommendation_run_id || "").trim();
    }
    return "";
  }


  function openLibrarrSearch(
    book: {
      id: number;
      title: string;
      author: string;
      status?: string;
    },
    options: { preserveOpener?: boolean } = {},
  ) {

    if (!librarrConnected) return;
    if (!options.preserveOpener) {
      const activeBeforeOpen =
        typeof document !== "undefined" ? document.activeElement : null;
      librarrOpener = activeBeforeOpen;
      const snapshot = captureCardFocusSnapshot(activeBeforeOpen, book.id);
      librarrFocusSnapshot = {
        bookId: book.id,
        cardIndex: snapshot?.cardIndex ?? 0,
        action: snapshot?.action ?? "librarr",
      };
    } else if (!isFocusableTarget(librarrOpener)) {
      librarrOpener =
        typeof document !== "undefined"
          ? document.querySelector<HTMLElement>(
              `[data-book-card="${book.id}"] [data-card-action="librarr"]`,
            )
          : null;
    }
    librarrChunkError = "";
    librarrChunkErrorBook = null;
    librarrNeedsInvalidate = false;
    librarrSearchBook = book;
    librarrSearchTrigger += 1;
    const requestId = ++librarrOpenRequestId;
    if (LibrarrModalComponent) {
      librarrChunkLoadingBookId = null;
      librarrSearchOpen = true;
      return;
    }
    librarrSearchOpen = false;
    librarrChunkLoadingBookId = book.id;
    void loadLibrarrModal()
      .then(() => {
        if (requestId !== librarrOpenRequestId) return;
        librarrChunkLoadingBookId = null;
        librarrChunkError = "";
        librarrChunkErrorBook = null;
        if (!librarrConnected) return;
        librarrSearchOpen = true;
      })
      .catch(async () => {
        if (requestId !== librarrOpenRequestId) return;
        librarrChunkLoadingBookId = null;
        librarrSearchOpen = false;
        librarrChunkErrorBook = book;
        librarrChunkError = "Librarr search could not be loaded.";
        await tick();
        restoreLibrarrTriggerFocus(book.id);
      });
  }
  function retryLibrarrSearch() {
    if (!librarrChunkErrorBook) return;
    openLibrarrSearch(librarrChunkErrorBook, { preserveOpener: true });
  }
  function openMarkRead(
    book: PageBook,
    options: { historical?: boolean; preserveOpener?: boolean } = {},
  ) {
    refreshLocalToday();
    if (!options.preserveOpener) {
      const activeBeforeOpen =
        typeof document !== "undefined" ? document.activeElement : null;
      markReadOpener = activeBeforeOpen;
      const snapshot = captureCardFocusSnapshot(activeBeforeOpen, book.id);
      markReadFocusSnapshot = {
        bookId: book.id,
        cardIndex: snapshot?.cardIndex ?? 0,
        action: options.historical ? "read-menu" : (snapshot?.action ?? "mark-read"),
      };
    }
    openReadMenuId = null;
    markReadChunkError = "";
    markReadChunkErrorRequest = null;
    markReadInitialHistorical = Boolean(options.historical);
    markReadError = "";
    markReadFieldErrors = {};
    const requestId = ++markReadOpenRequestId;
    if (MarkReadModalComponent) {
      markReadChunkLoadingBookId = null;
      markReadBook = book;
      return;
    }
    markReadBook = null;
    markReadChunkLoadingBookId = book.id;
    void loadMarkReadModal()
      .then(() => {
        if (requestId !== markReadOpenRequestId) return;
        markReadChunkLoadingBookId = null;
        markReadChunkError = "";
        markReadChunkErrorRequest = null;
        markReadBook = book;
      })
      .catch(async () => {
        if (requestId !== markReadOpenRequestId) return;
        markReadChunkLoadingBookId = null;
        markReadBook = null;
        markReadChunkErrorRequest = {
          book,
          historical: Boolean(options.historical),
        };
        markReadChunkError = "Mark Read dialog could not be loaded.";
        await tick();
        restoreMarkReadTriggerFocus();
      });
  }
  function retryMarkRead() {
    if (!markReadChunkErrorRequest) return;
    openMarkRead(markReadChunkErrorRequest.book, {
      historical: markReadChunkErrorRequest.historical,
      preserveOpener: true,
    });
  }
  function closeMarkRead(options?: { force?: boolean }) {
    if (
      options?.force !== true &&
      markReadBook &&
      isPending(`shortlist-read-${markReadBook.id}`)
    ) {
      return;
    }
    markReadOpenRequestId += 1;
    markReadChunkLoadingBookId = null;
    markReadBook = null;
    markReadInitialHistorical = false;
    markReadError = "";
    markReadFieldErrors = {};
  }
  function closeLibrarrSearch() {
    librarrOpenRequestId += 1;
    librarrChunkLoadingBookId = null;
    librarrSearchOpen = false;
    flushLibrarrInvalidate();
  }

  function openRemoveRead(request: {
    item: RemoveReadBookItem;
    surface: "history" | "recent";
    listIds: number[];
    opener: HTMLElement;
    modalComponent: typeof RemoveReadModalType;
  }) {
    const idx = request.listIds.indexOf(request.item.id);
    const nextFocusId =
      idx >= 0
        ? (request.listIds[idx + 1] ?? request.listIds[idx - 1] ?? null)
        : (request.listIds.find((id) => id !== request.item.id) ?? null);
    RemoveReadModalComponent = request.modalComponent;
    removeReadItem = request.item;
    removeReadSurface = request.surface;
    removeReadTargetStatus = "discover";
    removeReadNextFocusId = nextFocusId;
    removeReadOpener = request.opener;
    removeReadPending = false;
    removeReadError = "";
    removeReadRestoreFocus = true;
  }

  function closeRemoveRead() {
    if (removeReadPending) return;
    removeReadItem = null;
    removeReadError = "";
  }

  function handleRemoveReadDeleted(result: {
    deletedId: number;
    updatedCandidateIds: Set<number>;
    restoredCandidates: RestoredCandidateSummary[];
  }) {
    const { deletedId, updatedCandidateIds, restoredCandidates } = result;
    removeReadItem = null;

    workspaceHistory = workspaceHistory.filter(
      (entry) => entry.id !== deletedId,
    );
    workspaceReadCount = Math.max(0, workspaceReadCount - 1);
    removeCachedReadingHistoryItem(readingHistoryCacheKey, deletedId);
    getSharedRatingSession(sessionKey).notifyItemRemoved(deletedId);

    const knownBookIds = new Set<number>();
    for (const book of allBooks) knownBookIds.add(book.id);
    for (const id of undoBookSnapshots.keys()) knownBookIds.add(id);

    for (const rc of restoredCandidates) {
      undoBookSnapshots.delete(rc.id);
      notifications.clearUndoForBook(rc.id);
    }
    if (restoredCandidates.length > 0) {
      const unknownShortlistRestored = restoredCandidates.filter(
        (rc) =>
          !knownBookIds.has(rc.id) &&
          (rc.status === "saved" || rc.status === "imported"),
      );
      const newlyShortlistedUnknownCount = unknownShortlistRestored.filter(
        (rc) => updatedCandidateIds.has(rc.id),
      ).length;
      const hasUnknownDiscoverRestored = restoredCandidates.some(
        (rc) => !knownBookIds.has(rc.id) && rc.status === "recommended",
      );
      const currentShortlistTotal = shortlistTotalCount;

      commitBookStatusDeltas(restoredCandidates, undefined, {
        reconcileUnknownShortlist: false,
      });
      let detachedChanged = false;
      const cleanedDetached = new Map(detachedBooks);
      for (const rc of restoredCandidates) {
        if (rc.status === "new" && cleanedDetached.delete(rc.id)) {
          detachedChanged = true;
        }
      }
      if (detachedChanged) {
        detachedBooks = cleanedDetached;
      }

      if (unknownShortlistRestored.length > 0) {
        if (hydratedSlices.saved) {
          hydratedSlices = { ...hydratedSlices, saved: false };
          workspaceShortlistCount =
            currentShortlistTotal + newlyShortlistedUnknownCount;
          baselineShortlistIds = collectCommittedShortlistIds();
        } else if (newlyShortlistedUnknownCount > 0) {
          workspaceShortlistCount += newlyShortlistedUnknownCount;
        }
      }
      if (hasUnknownDiscoverRestored && hydratedSlices.discover) {
        hydratedSlices = { ...hydratedSlices, discover: false };
      }
    }
  }

  async function refreshAfterRemoveRead() {
    await runCoordinatedWorkspaceRefresh({ preserveReadingHistory: true });
    await loadBookRelationships();
    if (customListsLoaded || shortlistPanel === "lists") {
      await loadCustomLists(true);
    }
    await hydrateReadingChallengesIfNeeded({ force: true });
    if (activeView === "discover" && hasActiveDiscoverFilter) {
      reloadFilteredDiscover();
    }
    if (activeView === "decisions" && isQueriedDecisionMode) {
      reloadQueriedDecisions();
    }
  }

  function recordBookEvent(
    candidateId: number,
    eventType: "visible" | "detail_open" | "source_open" | "librarr_search",
    metadata: Record<string, unknown> = {},
    explicitRunId?: string,
  ) {
    const book = resolveActiveSurfaceBook(candidateId);
    if (
      eventType === "visible" &&
      (activeView !== "discover" || book?.status !== "recommended")
    ) {
      return;
    }
    const runId =
      explicitRunId !== undefined
        ? explicitRunId.trim()
        : activeView === "discover" && book?.status === "recommended"
          ? String(book.recommendation_run_id || "").trim()
          : "";
    telemetry.enqueue({
      candidate_id: candidateId,
      event_type: eventType,
      ...(runId.length >= 8 ? { run_id: runId } : {}),
      metadata,
    });
  }

  function trackRecommendation(
    node: HTMLElement,
    detail: { candidateId: number; runId: string; enabled: boolean },
  ) {
    const options = (current: typeof detail) => ({
      ...current,
      enabled: current.enabled && current.runId.length >= 8,
      onVisible: (candidateId: number) => {
        if (getBookRunId(candidateId) === current.runId) {
          recordBookEvent(candidateId, "visible");
        }
      },
    });
    const visibility = observeRecommendationVisibility(node, options(detail));
    return {
      update: (next: typeof detail) => visibility.update(options(next)),
      destroy: visibility.destroy,
    };
  }

  $effect(() => {
    if (formState?.token) {
      revealedApiToken = formState.token;
      apiTokenCopyStatus = null;
    } else if (formState) {
      revealedApiToken = null;
      apiTokenCopyStatus = null;
    }
    if (formState?.feedToken) {
      revealedFeedToken = formState.feedToken;
      feedTokenCopyStatus = null;
    } else if (formState) {
      revealedFeedToken = null;
      feedTokenCopyStatus = null;
    }
  });

  const neededHydrationTarget = $derived(
    resolveNeededHydrationTarget({
      activeView,
      decisionFilter,
      hydrated: hydratedSlices,
      restoreFenced,
      digestRequested,
    }),
  );

  $effect(() => {
    if (typeof window === "undefined") return;
    const target = neededHydrationTarget;
    const currentProfileId = data.user?.profile_id ?? "";
    const retrySeq = sliceHydrationRetrySeq;
    void currentProfileId;
    void retrySeq;
    const currentError = target
      ? untrack(() => sliceHydrationErrors[target])
      : "";
    if (!target || currentError) {
      sliceHydrationAbortController?.abort();
      sliceHydrationAbortController = null;
      return;
    }
    const filterHint =
      target === "decisions" ? untrack(() => decisionFilter) : undefined;
    return startOverviewSliceHydration(target, filterHint);
  });

  $effect(() => {
    if (typeof window === "undefined") return;
    const currentForm = formState;
    if (!currentForm || currentForm === lastTrackedFormRef) return;
    lastTrackedFormRef = currentForm;
    const inferredKey = inferFormActionKey(currentForm) ?? "form";
    trackActionJobs(
      inferredKey,
      {
        message: currentForm.message,
        error: currentForm.error,
        pending: currentForm.pending,
        job_id: currentForm.job_id,
        job_ids: currentForm.job_ids,
        source_id: currentForm.source_id,
      },
      null,
      { recordMutation: false },
    );
  });

  function trackPassiveOverviewJobs(rawJobs: unknown) {
    if (typeof window === "undefined" || restoreFenced) return;
    const overviewJobs = normalizeOverviewJobs(rawJobs);
    if (!overviewJobs.active) return;
    if (overviewJobs.entries.length > 0) {
      for (const entry of overviewJobs.entries) {
        if (!isUuidJobId(entry.id) || jobTracker.hasJob(entry.id)) continue;
        jobTracker.track({
          jobIds: [entry.id],
          actionKey: "passive",
          kindHint: entry.kind || undefined,
          announceCompletion: false,
          skipIfSettled: true,
        });
      }
      return;
    }
    for (const jobId of overviewJobs.job_ids) {
      if (!isUuidJobId(jobId) || jobTracker.hasJob(jobId)) continue;
      jobTracker.track({
        jobIds: [jobId],
        actionKey: "passive",
        kindHint: overviewJobs.sync
          ? "sync"
          : overviewJobs.score && overviewJobs.source_ids.length === 0
            ? "score"
            : undefined,
        announceCompletion: false,
        skipIfSettled: true,
      });
    }
  }

  $effect(() => {
    trackPassiveOverviewJobs(data.overviewJobs);
  });

  $effect(() => {
    if (typeof window === "undefined" || restoreFenced) return;
    const audit = workspaceCatalogQuality.audit;
    if (!audit.active || !isUuidJobId(audit.job_id)) return;
    if (jobTracker.hasJob(audit.job_id)) return;
    jobTracker.track({
      jobIds: [audit.job_id],
      actionKey:
        audit.mode === "full"
          ? "catalog-audit-full"
          : "catalog-audit-incremental",
      kindHint: "candidate_quality",
      announceCompletion: false,
      skipIfSettled: true,
    });
  });

  $effect(() => {
    const nextProfileId = data.user?.profile_id;
    notifications.setProfile(nextProfileId);
    if (previousProfileId === nextProfileId) return;
    previousProfileId = nextProfileId;
    discoverSession.resetForProfile();
    activeReloadSeq = null;
    activeRunIdOverride = null;
    jobTracker.reset();
    actionJobCoordinator.reset();
    notifications.clearPending();
    bufferedRefreshDeltas = [];
    const nextHydrated = normalizeHydratedSlices(data.hydrated);
    const split = splitOverviewBooks(data.books);
    hydratedSlices = nextHydrated;
    discoverSessionInitializedOverride =
      (Boolean(data.recommendation_run_id) &&
        !data.discover_exclude_slice &&
        !data.discover_filtered_slice) ||
      (nextHydrated.discover &&
        !data.discover_exclude_slice &&
        !data.discover_filtered_slice &&
        !data.discover_source_slice &&
        !data.discover_similar_slice &&
        !split.discoverBooks.some((book) => book.status === "recommended") &&
        !data.recommendations_has_more &&
        !(
          typeof data.recommendedCandidateCount === "number" &&
          data.recommendedCandidateCount > 0
        ));
    sliceHydrationGeneration += 1;
    sliceHydrationAbortController?.abort();
    sliceHydrationAbortController = null;
    readingChallengesGeneration += 1;
    readingChallengesAbortController?.abort();
    readingChallengesAbortController = null;
    readingChallengesLoading = false;
    previousDataReadingChallenges = data.readingChallenges;
    previousDataChallengeShortlistBooks = data.challengeShortlistBooks;
    workspaceReadingChallenges = data.readingChallenges ?? [];
    workspaceChallengeShortlistBooks = data.challengeShortlistBooks ?? [];
    readingChallengesHydrated = Boolean(data.readingChallengesLoaded);
    sliceHydrationErrors = {
      discover: "",
      saved: "",
      decisions: "",
      settings: "",
    };
    bookStatusOverrides = {};
    resetBookNoteState();
    undoBookSnapshots.clear();
    previousServerData = data;
    previousDataBooks = data.books;
    activeRunBooksSnapshot = nextHydrated.discover ? split.discoverBooks : [];
    previousDataRunId = data.recommendation_run_id ?? "";
    previousDataRecommendationsHasMore = Boolean(data.recommendations_has_more);
    previousDataDecisions = data.decisions;
    previousDataDecisionsHasMore = Boolean(data.decisions_has_more);
    previousDataDecisionSlice = data.decision_slice ?? null;
    previousDataDiscoverSourceSlice = data.discover_source_slice ?? null;
    previousDataDiscoverSimilarSlice = data.discover_similar_slice ?? null;
    previousDataDiscoverFilteredSlice = data.discover_filtered_slice ?? null;
    previousDataDiscoverExcludeSlice = data.discover_exclude_slice ?? null;
    previousDataDiscoverSourceNotice = data.discover_source_notice ?? null;
    discoverSourceNotice = data.discover_source_notice ?? null;
    workspaceDiscoverBooks = nextHydrated.discover ? split.discoverBooks : [];
    workspaceShortlistBooks = nextHydrated.saved ? split.shortlistBooks : [];
    workspaceDecisions = nextHydrated.decisions ? data.decisions : [];
    workspaceRecommendationGenres = nextHydrated.discover
      ? (data.recommendation_genres ?? [])
      : [];
    workspaceDecisionGenres = nextHydrated.decisions
      ? (data.decision_genres ?? [])
      : [];
    workspacePriorDecisionCount = data.priorDecisionCount ?? 0;
    workspacePreparation = data.preparation ?? {
      active: false,
      scanning: false,
      scoring: false,
    };
    workspaceShortlistCount =
      typeof data.shortlistCount === "number"
        ? data.shortlistCount
        : split.shortlistBooks.length;
    baselineShortlistIds = collectShortlistBookIds([
      workspaceShortlistBooks,
      workspaceDiscoverBooks,
      workspaceDecisions,
      resolveServerDigestBooks(data) ?? [],
    ]);
    detachedBooks = new Map();
    librarrNeedsInvalidate = false;
    workspaceBackupStatus = data.backupStatus;
    hasLoadedCatalogQuality = Boolean(data.catalogQuality);
    workspaceCatalogQuality = data.catalogQuality ?? EMPTY_CATALOG_QUALITY;
    workspaceDigestDeliveries = data.digestDeliveries ?? null;
    catalogPollerControls?.reset();
    localScanningQueued = false;
    resetClientPagination({ retainFilteredDiscover: false });
    resetReadingHistory();
    if (!removeReadPending) closeRemoveRead();
  });

  $effect(() => {
    if (typeof window === "undefined") return;
    if (
      activeView === "discover" &&
      !digestVisible &&
      !hasActiveDiscoverFilter &&
      hydratedSlices.discover &&
      !activeRunId &&
      !discoverSessionInitialized &&
      !discoverSessionStarting &&
      pendingExplicitDiscoverRefreshCount === 0 &&
      !discoverLoadError
    ) {
      untrack(() => void startOrRefreshDiscoverRun(false));
    }
  });

  let clientDigestPreviewLoading = false;

  $effect(() => {
    const currentUrl = page.shallow?.url ?? page.url;
    untrack(() => syncFromUrl(currentUrl));
  });

  $effect(() => {
    if (typeof window === "undefined" || restoreFenced) return;
    const currentUrl = page.shallow?.url ?? page.url;
    if (!currentUrl.searchParams.has("digest_period")) return;
    const rawPeriod = currentUrl.searchParams.get("digest_period")?.trim() ?? "";
    if (rawPeriod && data.digestReview.requested) return;
    const cleanedUrl = new URL(window.location.href);
    if (!cleanedUrl.searchParams.has("digest_period")) return;
    cleanedUrl.searchParams.delete("digest_period");
    cleanedUrl.searchParams.delete("digest");
    if (activeView === "discover") {
      cleanedUrl.searchParams.delete("view");
    }
    void goto(cleanedUrl, { replace: true, shallow: true });
  });

  $effect(() => {
    if (typeof window === "undefined" || restoreFenced) return;
    if (
      activeView === "discover" &&
      digestMode &&
      !hasDigestPeriodQuery &&
      data.digestPreview !== undefined &&
      !data.digestPreview.requested &&
      !clientDigestPreviewLoading
    ) {
      clientDigestPreviewLoading = true;
      const targetUrl = new URL(window.location.href);
      targetUrl.searchParams.set("view", "discover");
      targetUrl.searchParams.set("digest", "1");
      void goto(targetUrl, {
        replace: true,
        reset: false,
        refreshAll: true,
      }).finally(() => {
        clientDigestPreviewLoading = false;
      });
    }
  });

  $effect(() => {
    if (typeof window === "undefined") return;
    if (
      activeView === "sources" &&
      !ResolvedSourcesView &&
      !sourcesChunkError &&
      !sourcesChunkLoading
    ) {
      untrack(() => void requestSourcesView());
    } else if (
      activeView === "settings" &&
      !ResolvedSettingsView &&
      !settingsChunkError &&
      !settingsChunkLoading
    ) {
      untrack(() => void requestSettingsView());
    } else if (
      activeView === "decisions" &&
      decisionFilter === "read" &&
      !ReadingHistoryPanelComponent &&
      !readingHistoryChunkError &&
      !readingHistoryChunkLoading
    ) {
      untrack(() => requestReadingHistoryPanel());
    }
  });

  $effect(() => {
    if (!librarrConnected && (librarrChunkError || librarrChunkErrorBook)) {
      librarrChunkError = "";
      librarrChunkErrorBook = null;
    }
  });

  $effect(() => {
    const nextData = data;
    const nextBooks = data.books;
    const nextRunId = data.recommendation_run_id ?? "";
    const nextRecommendationsHasMore = Boolean(data.recommendations_has_more);
    const nextDecisions = data.decisions;
    const nextDecisionsHasMore = Boolean(data.decisions_has_more);
    const nextRecommendationRunId = (data.recommendation_run_id ?? "").trim();
    const nextDecisionSlice = data.decision_slice ?? null;
    const nextDiscoverSourceSlice = data.discover_source_slice ?? null;
    const nextDiscoverSimilarSlice = data.discover_similar_slice ?? null;
    const nextDiscoverFilteredSlice = data.discover_filtered_slice ?? null;
    const nextDiscoverExcludeSlice = data.discover_exclude_slice ?? null;
    const nextDiscoverSourceNotice = data.discover_source_notice ?? null;
    if (
      previousServerData === nextData &&
      previousDataBooks === nextBooks &&
      previousDataRunId === nextRunId &&
      previousDataRecommendationsHasMore === nextRecommendationsHasMore &&
      previousDataDecisions === nextDecisions &&
      previousDataDecisionsHasMore === nextDecisionsHasMore &&
      previousDataRecommendationRunId === nextRecommendationRunId &&
      previousDataDecisionSlice === nextDecisionSlice &&
      previousDataDiscoverSourceSlice === nextDiscoverSourceSlice &&
      previousDataDiscoverSimilarSlice === nextDiscoverSimilarSlice &&
      previousDataDiscoverFilteredSlice === nextDiscoverFilteredSlice &&
      previousDataDiscoverExcludeSlice === nextDiscoverExcludeSlice &&
      previousDataDiscoverSourceNotice === nextDiscoverSourceNotice
    ) {
      return;
    }
    const serverDataChanged = previousServerData !== nextData;
    const previousBooksSnapshot = previousDataBooks;
    const priorRunId = previousDataRunId;
    const prevDecisions = untrack(() => additionalDecisionBooks);
    const prevDecisionsOverride = untrack(() => decisionsHasMoreOverride);
    const activeUndoIds = untrack(() => collectActiveUndoBookIds());
    const prevUndoCandidateSlices =
      activeUndoIds.size > 0
        ? untrack(() => [
            workspaceShortlistBooks,
            workspaceDiscoverBooks,
            workspaceDecisions,
            workspaceDigestBooks ?? [],
            additionalDiscoverBooks,
            filteredDiscoverBooks,
            additionalDecisionBooks,
            queriedDecisionBooks,
            [...detachedBooks.values()],
          ])
        : [];
    const sliceChanged = previousDataDecisionSlice !== nextDecisionSlice;
    const discoverSourceSliceChanged =
      previousDataDiscoverSourceSlice !== nextDiscoverSourceSlice;
    const discoverSimilarSliceChanged =
      previousDataDiscoverSimilarSlice !== nextDiscoverSimilarSlice;
    const discoverFilteredSliceChanged =
      previousDataDiscoverFilteredSlice !== nextDiscoverFilteredSlice;
    const discoverExcludeSliceChanged =
      previousDataDiscoverExcludeSlice !== nextDiscoverExcludeSlice;
    const discoverSourceNoticeChanged =
      previousDataDiscoverSourceNotice !== nextDiscoverSourceNotice;
    const reloadSeq = activeReloadSeq;
    activeReloadSeq = null;
    previousServerData = nextData;
    previousDataBooks = nextBooks;
    previousDataRunId = nextRunId;
    previousDataRecommendationsHasMore = nextRecommendationsHasMore;
    previousDataDecisions = nextDecisions;
    previousDataDecisionsHasMore = nextDecisionsHasMore;
    previousDataRecommendationRunId = nextRecommendationRunId;
    previousDataDecisionSlice = nextDecisionSlice;
    previousDataDiscoverSourceSlice = nextDiscoverSourceSlice;
    previousDataDiscoverSimilarSlice = nextDiscoverSimilarSlice;
    previousDataDiscoverFilteredSlice = nextDiscoverFilteredSlice;
    previousDataDiscoverExcludeSlice = nextDiscoverExcludeSlice;
    previousDataDiscoverSourceNotice = nextDiscoverSourceNotice;
    if (discoverSourceNoticeChanged) {
      discoverSourceNotice = nextDiscoverSourceNotice;
    }

    const nextHydrated = normalizeHydratedSlices(data.hydrated);
    const split = splitOverviewBooks(nextBooks);
    hydratedSlices = nextHydrated;
    sliceHydrationErrors = {
      discover: "",
      saved: "",
      decisions: "",
      settings: "",
    };
    if (serverDataChanged) {
      if (data.backupStatus === null) {
        workspaceBackupStatus = null;
      }
      if (data.catalogQuality === null) {
        hasLoadedCatalogQuality = false;
        workspaceCatalogQuality = EMPTY_CATALOG_QUALITY;
        catalogPollerControls?.reset();
      }
      if (data.digestDeliveries == null) {
        workspaceDigestDeliveries = null;
      }
    }

    if (nextHydrated.discover) {
      if (nextRunId) {
        untrack(() => discoverSession.notifyFreshServerRun());
      }
      const reconciledDiscover = untrack(() =>
        reconcileDiscoverWorkspaceReload({
          previousBooksSnapshot:
            previousBooksSnapshot !== null ? activeRunBooksSnapshot : null,
          priorRunId,
          activeRunIdOverride,
          discoverSessionInitializedOverride,
          workspaceBooks: workspaceDiscoverBooks,
          additionalDiscoverBooks,
          bookStatusOverrides,
          pendingOverrideIds: getPendingBookOverrideIds(),
          unfilteredDiscoverOffset,
          unfilteredDiscoverHasMore,
          nextBooks: split.discoverBooks,
          nextDecisions: [
            ...split.shortlistBooks,
            ...(nextHydrated.decisions ? nextDecisions : []),
          ],
          nextRunId,
          nextRecommendationsHasMore,
          nextRecommendedCandidates: data.recommendedCandidateCount,
        }),
      );
      if (reconciledDiscover) {
        activeRunIdOverride = reconciledDiscover.activeRunIdOverride;
        discoverSessionInitializedOverride =
          reconciledDiscover.discoverSessionInitializedOverride;
        workspaceDiscoverBooks = reconciledDiscover.workspaceBooks;
        if (nextRunId || reconciledDiscover.activeRunIdOverride === null) {
          activeRunBooksSnapshot = reconciledDiscover.workspaceBooks;
        }
        additionalDiscoverBooks = reconciledDiscover.additionalDiscoverBooks;
        bookStatusOverrides = reconciledDiscover.bookStatusOverrides;
        unfilteredDiscoverOffset = reconciledDiscover.unfilteredDiscoverOffset;
        unfilteredDiscoverHasMore = reconciledDiscover.unfilteredDiscoverHasMore;
        if (reconciledDiscover.discoverLoadError !== undefined) {
          discoverLoadError = reconciledDiscover.discoverLoadError;
          if (!reconciledDiscover.discoverLoadError) {
            discoverRunRetryMode = "none";
          }
        }
      } else {
        workspaceDiscoverBooks = split.discoverBooks;
        activeRunBooksSnapshot = split.discoverBooks;
        additionalDiscoverBooks = [];
        unfilteredDiscoverOffset = split.discoverBooks.filter(
          (book) => book.status === "recommended",
        ).length;
        unfilteredDiscoverHasMore = nextRecommendationsHasMore;
      }
      const discoverSimilarSliceKey = nextDiscoverSimilarSlice
        ? buildDiscoverSliceFilterKey(nextDiscoverSimilarSlice)
        : "";
      const discoverSliceKey = nextDiscoverSourceSlice
        ? buildDiscoverSliceFilterKey(nextDiscoverSourceSlice)
        : "";
      const discoverFilteredSliceKey = nextDiscoverFilteredSlice
        ? buildDiscoverSliceFilterKey(nextDiscoverFilteredSlice)
        : "";
      const discoverExcludeSliceKey = nextDiscoverExcludeSlice
        ? buildDiscoverSliceFilterKey(nextDiscoverExcludeSlice)
        : "";
      const currentDiscoverFilterKey = untrack(() => activeDiscoverFilterKey);
      const currentFilteredOffset = untrack(() => filteredDiscoverOffset);
      if (
        nextDiscoverSimilarSlice &&
        currentDiscoverFilterKey === discoverSimilarSliceKey &&
        (discoverSimilarSliceChanged || currentFilteredOffset <= 24)
      ) {
        filteredDiscoverBooks = nextDiscoverSimilarSlice.items;
        filteredDiscoverOffset = nextDiscoverSimilarSlice.items.length;
        filteredDiscoverHasMore = Boolean(nextDiscoverSimilarSlice.has_more);
        filteredDiscoverLoadedKey = discoverSimilarSliceKey;
        filteredDiscoverCommitted = true;
        filteredDiscoverPending = false;
        discoverSimilarAnchor = nextDiscoverSimilarSlice.similar_anchor ?? null;
      } else if (
        nextDiscoverSourceSlice &&
        currentDiscoverFilterKey === discoverSliceKey &&
        (discoverSourceSliceChanged || currentFilteredOffset <= 24)
      ) {
        filteredDiscoverBooks = nextDiscoverSourceSlice.items;
        filteredDiscoverOffset = nextDiscoverSourceSlice.items.length;
        filteredDiscoverHasMore = Boolean(nextDiscoverSourceSlice.has_more);
        filteredDiscoverLoadedKey = discoverSliceKey;
        filteredDiscoverCommitted = true;
        filteredDiscoverPending = false;
      } else if (
        nextDiscoverFilteredSlice &&
        currentDiscoverFilterKey === discoverFilteredSliceKey &&
        (discoverFilteredSliceChanged || currentFilteredOffset <= 24)
      ) {
        filteredDiscoverBooks = nextDiscoverFilteredSlice.items;
        filteredDiscoverOffset = nextDiscoverFilteredSlice.items.length;
        filteredDiscoverHasMore = Boolean(nextDiscoverFilteredSlice.has_more);
        filteredDiscoverLoadedKey = discoverFilteredSliceKey;
        filteredDiscoverCommitted = true;
        filteredDiscoverPending = false;
      } else if (
        nextDiscoverExcludeSlice &&
        currentDiscoverFilterKey === discoverExcludeSliceKey &&
        (discoverExcludeSliceChanged || currentFilteredOffset <= 24)
      ) {
        filteredDiscoverBooks = nextDiscoverExcludeSlice.items;
        filteredDiscoverOffset = nextDiscoverExcludeSlice.items.length;
        filteredDiscoverHasMore = Boolean(nextDiscoverExcludeSlice.has_more);
        filteredDiscoverLoadedKey = discoverExcludeSliceKey;
        filteredDiscoverCommitted = true;
        filteredDiscoverPending = false;
      } else {
        filteredDiscoverLoadedKey = "";
      }
    } else {
      untrack(() => discoverSession.notifyFreshServerRun());
      activeRunIdOverride = null;
      discoverSessionInitializedOverride = false;
      workspaceDiscoverBooks = [];
      activeRunBooksSnapshot = [];
      additionalDiscoverBooks = [];
      unfilteredDiscoverOffset = 0;
      unfilteredDiscoverHasMore = false;
      filteredDiscoverBooks = [];
      filteredDiscoverOffset = 0;
      filteredDiscoverHasMore = false;
      filteredDiscoverLoadedKey = "";
      filteredDiscoverCommitted = false;
      filteredDiscoverPending = false;
      const pendingIds = untrack(() => getPendingBookOverrideIds());
      if (pendingIds.size === 0) {
        bookStatusOverrides = {};
      } else {
        const retained: Record<number, string> = {};
        for (const id of pendingIds) {
          if (bookStatusOverrides[id] !== undefined) {
            retained[id] = bookStatusOverrides[id];
          }
        }
        bookStatusOverrides = retained;
      }
      discoverLoadError = "";
      discoverRunRetryMode = "none";
    }

    workspaceShortlistBooks = nextHydrated.saved ? split.shortlistBooks : [];
    if (serverDataChanged && !untrack(() => pendingShortlistPosition)) {
      bookShortlistPositionOverrides = {};
    }
    workspaceDecisions = nextHydrated.decisions ? nextDecisions : [];
    if (!nextHydrated.discover) {
      workspaceRecommendationGenres = [];
    } else if (nextRunId || (data.recommendation_genres?.length ?? 0) > 0) {
      workspaceRecommendationGenres = data.recommendation_genres ?? [];
    }
    workspaceDecisionGenres = nextHydrated.decisions
      ? (data.decision_genres ?? [])
      : [];
    workspacePriorDecisionCount = data.priorDecisionCount ?? 0;
    workspacePreparation = data.preparation ?? {
      active: false,
      scanning: false,
      scoring: false,
    };

    if (nextHydrated.decisions) {
      const reconciledDecisions = reconcilePagedBooks(
        nextHydrated.discover ? workspaceDiscoverBooks : [],
        nextDecisions,
        [],
        prevDecisions,
      );
      additionalDecisionBooks = reconciledDecisions.additionalDecisionBooks;
      unfilteredDecisionOffset =
        nextDecisions.length + reconciledDecisions.additionalDecisionBooks.length;
      decisionsHasMoreOverride = !nextDecisionsHasMore
        ? false
        : prevDecisions.length > 0 && prevDecisionsOverride === false
          ? false
          : null;
      const sliceKey = nextDecisionSlice
        ? `${nextDecisionSlice.status}\u0000\u0000`
        : "";
      const activeKey = untrack(() => activeDecisionQueryKey);
      const currentOffset = untrack(() => queriedDecisionOffset);
      if (
        nextDecisionSlice &&
        activeKey === sliceKey &&
        (sliceChanged || currentOffset <= DECISION_PAGE_SIZE)
      ) {
        queriedDecisionBooks = nextDecisionSlice.items;
        queriedDecisionOffset = nextDecisionSlice.items.length;
        queriedDecisionsHasMore = Boolean(nextDecisionSlice.has_more);
        queriedDecisionLoadedKey = sliceKey;
        queriedDecisionPending = false;
      } else {
        queriedDecisionLoadedKey = "";
      }
    } else {
      additionalDecisionBooks = [];
      unfilteredDecisionOffset = 0;
      decisionsHasMoreOverride = false;
      queriedDecisionBooks = [];
      queriedDecisionOffset = 0;
      queriedDecisionsHasMore = false;
      queriedDecisionLoadedKey = "";
      queriedDecisionPending = false;
    }

    detachedBooks = retainActiveUndoDetachedBooks({
      activeUndoBookIds: activeUndoIds,
      previousBooks: prevUndoCandidateSlices,
      refreshedBooks: [
        workspaceShortlistBooks,
        workspaceDiscoverBooks,
        workspaceDecisions,
        resolveServerDigestBooks(data) ?? [],
        additionalDiscoverBooks,
        additionalDecisionBooks,
        queriedDecisionBooks,
      ],
      hydratedSaved: nextHydrated.saved,
      hydratedDecisions: nextHydrated.decisions,
    });

    if (
      reloadSeq !== null &&
      (nextHydrated.discover || nextHydrated.saved || nextHydrated.decisions)
    ) {
      untrack(() => discoverSession.reapplyCommittedDeltasAfter(reloadSeq));
    }

    workspaceShortlistCount =
      typeof data.shortlistCount === "number"
        ? data.shortlistCount
        : split.shortlistBooks.length;
    baselineShortlistIds = collectShortlistBookIds([
      workspaceShortlistBooks,
      workspaceDiscoverBooks,
      workspaceDecisions,
      resolveServerDigestBooks(data) ?? [],
      [...detachedBooks.values()],
    ]);
    decisionsLoadError = "";
  });

  $effect(() => {
    const nextDigestBooks = resolveServerDigestBooks(data);
    if (previousDataDigestBooks === nextDigestBooks) return;
    previousDataDigestBooks = nextDigestBooks;
    workspaceDigestBooks = nextDigestBooks;
  });

  $effect(() => {
    const nextDigestDeliveries = data.digestDeliveries ?? null;
    if (previousDataDigestDeliveries === nextDigestDeliveries) return;
    previousDataDigestDeliveries = nextDigestDeliveries;
    workspaceDigestDeliveries = nextDigestDeliveries;
  });

  $effect(() => {
    const nextHistory = data.history;
    const nextReadCount = data.readCount;
    if (
      previousDataHistory === nextHistory &&
      previousDataReadCount === nextReadCount
    ) {
      return;
    }
    previousDataHistory = nextHistory;
    previousDataReadCount = nextReadCount;
    workspaceHistory = nextHistory;
    workspaceReadCount = nextReadCount;
  });

  $effect(() => {
    const nextSources = data.sources;
    if (previousDataSources === nextSources) return;
    previousDataSources = nextSources;
    workspaceSources = nextSources;
  });

  $effect(() => {
    const nextChallenges = data.readingChallenges;
    const nextShortlist = data.challengeShortlistBooks;
    if (!data.readingChallengesLoaded) {
      previousDataReadingChallenges = nextChallenges;
      previousDataChallengeShortlistBooks = nextShortlist;
      return;
    }
    if (previousDataReadingChallenges !== nextChallenges && Array.isArray(nextChallenges)) {
      previousDataReadingChallenges = nextChallenges;
      workspaceReadingChallenges = nextChallenges;
    }
    if (
      previousDataChallengeShortlistBooks !== nextShortlist &&
      Array.isArray(nextShortlist)
    ) {
      previousDataChallengeShortlistBooks = nextShortlist;
      workspaceChallengeShortlistBooks = nextShortlist;
    }
    readingChallengesHydrated = true;
  });

  $effect(() => {
    const viewSliceHydrated =
      (activeView === "saved" && hydratedSlices.saved) ||
      (activeView === "decisions" &&
        // The Read tab shows challenges but never loads the decisions slice.
        (hydratedSlices.decisions || decisionFilter === "read"));
    if (viewSliceHydrated && !readingChallengesHydrated) {
      untrack(() => {
        void hydrateReadingChallengesIfNeeded();
      });
    }
  });

  $effect(() => {
    const nextProfile = data.profile;
    if (previousDataProfile === nextProfile) return;
    previousDataProfile = nextProfile;
    workspaceProfile = nextProfile;
    committedMutedAuthorKeys = new Set(
      (nextProfile.muted_authors ?? []).map((entry) => entry.key),
    );
    committedMutedSeriesKeys = new Set(
      (nextProfile.muted_series ?? []).map((entry) => entry.key),
    );
    committedMutedGenreKeys = new Set(
      (nextProfile.muted_genres ?? []).map((entry) => entry.key),
    );
    committedContentWarningTermKeys = new Set(
      (nextProfile.content_warning_terms ?? []).map((entry) => entry.key),
    );
    committedContentWarningMode = normalizeContentWarningMode(
      nextProfile.content_warning_mode,
    );
  });

  $effect(() => {
    const nextBackupStatus = data.backupStatus;
    if (previousDataBackupStatus === nextBackupStatus) return;
    previousDataBackupStatus = nextBackupStatus;
    workspaceBackupStatus = nextBackupStatus;
  });

  $effect(() => {
    const nextCatalogQuality = data.catalogQuality;
    if (previousDataCatalogQuality === nextCatalogQuality) return;
    previousDataCatalogQuality = nextCatalogQuality;
    hasLoadedCatalogQuality = Boolean(nextCatalogQuality);
    workspaceCatalogQuality = nextCatalogQuality ?? EMPTY_CATALOG_QUALITY;
    catalogPollerControls?.reset();
  });

  $effect(() => {
    const nextPreparation = data.preparation;
    if (previousDataPreparation === nextPreparation) return;
    previousDataPreparation = nextPreparation;
    workspacePreparation = nextPreparation ?? {
      active: false,
      scanning: false,
      scoring: false,
    };
    localScanningQueued = false;
  });

  $effect(() => {
    if (discoverFilterDebounceTimer) {
      clearTimeout(discoverFilterDebounceTimer);
      discoverFilterDebounceTimer = null;
    }
    const inDiscover = activeView === "discover";
    const filtered = hasActiveDiscoverFilter;
    const key = activeDiscoverFilterKey;
    const loadedKey = untrack(() => filteredDiscoverLoadedKey);
    const searchQuery = discoverSearch.trim();
    const selectedSearchMode = discoverSearchMode;
    const selectedGenres = [...discoverGenres];
    const selectedLength = discoverLength;
    const selectedExcludeGenres = [...discoverExcludedGenres];
    const selectedExcludeKey = discoverExcludeKey;
    const selectedPublishedAfter = discoverPublishedAfter;
    const selectedPublishedBefore = discoverPublishedBefore;
    const selectedYearKey = discoverYearKey;
    const selectedSeriesMode = discoverSeriesMode;
    const selectedAuthorFamiliarity = discoverAuthorFamiliarity;
    const selectedReleaseStatus = discoverReleaseStatus;
    const selectedTranslatedOnly = discoverTranslatedOnly;
    const selectedOriginalLanguage = discoverOriginalLanguage.trim();
    const selectedCountry = discoverCountry.trim();
    const selectedCountryFamiliarity = discoverCountryFamiliarity;
    const selectedSettingPlace = discoverSettingPlace.trim();
    const selectedSettingPeriod = discoverSettingPeriod.trim();
    const selectedMoods = [...discoverMoods];
    const selectedMoodsKey = discoverMoodsKey;
    const selectedPace = discoverPace;
    const selectedMoodStrictness = discoverMoodStrictness;
    const effectiveMoodStrictness = discoverEffectiveMoodStrictness;
    const selectedSort = discoverSort;
    const selectedAward = discoverAward;
    const selectedHonorLevel = discoverHonorLevel;
    const selectedSourceId = effectiveDiscoverSourceId;
    const selectedSimilarToRead = similarToRead;
    const selectedSimilarToCandidate = similarToCandidate;
    const selectedSimilarToList = similarToList;
    const selectedSimilarToReads = [...similarToReads];
    const selectedSimilarToCandidates = [...similarToCandidates];
    const selectedNotSimilarToReads = [...notSimilarToReads];
    const selectedNotSimilarToCandidates = [...notSimilarToCandidates];
    const selectedSimilarKey = activeDiscoverSimilarKey;
    if (!filtered) {
      const wasCommitted = untrack(() => filteredDiscoverCommitted);
      const wasFiltered =
        loadedKey !== "" || wasCommitted || untrack(() => filteredDiscoverPending);
      discoverSession.abortFiltered();
      if (loadedKey !== "" || wasCommitted) {
        discoverVisibleCount = DISCOVER_PAGE_SIZE;
      }
      filteredDiscoverPending = false;
      filteredDiscoverBooks = [];
      filteredDiscoverOffset = 0;
      filteredDiscoverHasMore = false;
      filteredDiscoverLoadedKey = "";
      filteredDiscoverCommitted = false;
      discoverSemanticSearch = null;
      previousDiscoverFilterSourceId = selectedSourceId;
      previousDiscoverFilterSimilarKey = selectedSimilarKey;
      previousDiscoverFilterExcludeKey = selectedExcludeKey;
      previousDiscoverFilterYearKey = selectedYearKey;
      previousDiscoverFilterLength = selectedLength;
      previousDiscoverFilterSeriesMode = selectedSeriesMode;
      previousDiscoverFilterAuthorFamiliarity = selectedAuthorFamiliarity;
      previousDiscoverFilterReleaseStatus = selectedReleaseStatus;
      previousDiscoverFilterSearchMode = selectedSearchMode;
      previousDiscoverFilterSort = selectedSort;
      previousDiscoverFilterTranslatedOnly = selectedTranslatedOnly;
      previousDiscoverFilterOriginalLanguage = selectedOriginalLanguage;
      previousDiscoverFilterCountry = selectedCountry;
      previousDiscoverFilterCountryFamiliarity = selectedCountryFamiliarity;
      previousDiscoverFilterSettingPlace = selectedSettingPlace;
      previousDiscoverFilterSettingPeriod = selectedSettingPeriod;
      previousDiscoverFilterMoodsKey = selectedMoodsKey;
      previousDiscoverFilterPace = selectedPace;
      previousDiscoverFilterMoodStrictness = selectedMoodStrictness;
      if (!inDiscover && untrack(() => discoverRunRetryMode) === "pagination") {
        discoverLoading = false;
        discoverLoadError = "";
        discoverRunRetryMode = "none";
      } else if (wasFiltered) {
        discoverLoading = false;
        const currentRetryMode = untrack(() => discoverRunRetryMode);
        if (
          currentRetryMode === "none" ||
          currentRetryMode === "filtered" ||
          currentRetryMode === "filtered-pagination"
        ) {
          discoverLoadError = "";
          discoverRunRetryMode = "none";
        }
      }
      return;
    }
    if (!inDiscover) {
      discoverSession.abortFiltered();
      filteredDiscoverPending = false;
      discoverLoading = false;
      if (untrack(() => discoverRunRetryMode) === "filtered-pagination") {
        discoverLoadError = "";
        discoverRunRetryMode = "none";
      }
      return;
    }
    if (
      !hydratedSlices.discover ||
      discoverRunRetryMode === "initial" ||
      discoverRunRetryMode === "refresh"
    ) {
      filteredDiscoverPending = false;
      return;
    }
    if (discoverSessionStarting) {
      filteredDiscoverPending = true;
      return;
    }
    const sourceChanged = previousDiscoverFilterSourceId !== selectedSourceId;
    const similarChanged =
      previousDiscoverFilterSimilarKey !== selectedSimilarKey;
    const excludeChanged =
      previousDiscoverFilterExcludeKey !== selectedExcludeKey;
    const yearChanged = previousDiscoverFilterYearKey !== selectedYearKey;
    const lengthChanged = previousDiscoverFilterLength !== selectedLength;
    previousDiscoverFilterSourceId = selectedSourceId;
    previousDiscoverFilterSimilarKey = selectedSimilarKey;
    previousDiscoverFilterExcludeKey = selectedExcludeKey;
    previousDiscoverFilterYearKey = selectedYearKey;
    previousDiscoverFilterLength = selectedLength;
    const seriesModeChanged =
      previousDiscoverFilterSeriesMode !== selectedSeriesMode;
    const authorFamiliarityChanged =
      previousDiscoverFilterAuthorFamiliarity !== selectedAuthorFamiliarity;
    const releaseStatusChanged =
      previousDiscoverFilterReleaseStatus !== selectedReleaseStatus;
    const searchModeChanged =
      previousDiscoverFilterSearchMode !== selectedSearchMode;
    const sortChanged = previousDiscoverFilterSort !== selectedSort;
    const translatedOnlyChanged =
      previousDiscoverFilterTranslatedOnly !== selectedTranslatedOnly;
    const originalLanguageChanged =
      previousDiscoverFilterOriginalLanguage !== selectedOriginalLanguage;
    const countryChanged = previousDiscoverFilterCountry !== selectedCountry;
    const countryFamiliarityChanged =
      previousDiscoverFilterCountryFamiliarity !== selectedCountryFamiliarity;
    const settingPlaceChanged =
      previousDiscoverFilterSettingPlace !== selectedSettingPlace;
    const settingPeriodChanged =
      previousDiscoverFilterSettingPeriod !== selectedSettingPeriod;
    const moodsChanged = previousDiscoverFilterMoodsKey !== selectedMoodsKey;
    const paceChanged = previousDiscoverFilterPace !== selectedPace;
    const moodStrictnessChanged =
      previousDiscoverFilterMoodStrictness !== selectedMoodStrictness;
    previousDiscoverFilterSourceId = selectedSourceId;
    previousDiscoverFilterSimilarKey = selectedSimilarKey;
    previousDiscoverFilterExcludeKey = selectedExcludeKey;
    previousDiscoverFilterSeriesMode = selectedSeriesMode;
    previousDiscoverFilterAuthorFamiliarity = selectedAuthorFamiliarity;
    previousDiscoverFilterReleaseStatus = selectedReleaseStatus;
    previousDiscoverFilterSearchMode = selectedSearchMode;
    previousDiscoverFilterSort = selectedSort;
    previousDiscoverFilterTranslatedOnly = selectedTranslatedOnly;
    previousDiscoverFilterOriginalLanguage = selectedOriginalLanguage;
    previousDiscoverFilterCountry = selectedCountry;
    previousDiscoverFilterCountryFamiliarity = selectedCountryFamiliarity;
    previousDiscoverFilterSettingPlace = selectedSettingPlace;
    previousDiscoverFilterSettingPeriod = selectedSettingPeriod;
    previousDiscoverFilterMoodsKey = selectedMoodsKey;
    previousDiscoverFilterPace = selectedPace;
    previousDiscoverFilterMoodStrictness = selectedMoodStrictness;
    if (discoverSession.getInFlightFilterKey() === key) return;
    if (loadedKey === key) {
      filteredDiscoverPending = false;
      return;
    }
    filteredDiscoverPending = true;
    discoverLoadError = "";
    const delay =
      sourceChanged ||
      similarChanged ||
      excludeChanged ||
      lengthChanged ||
      seriesModeChanged ||
      authorFamiliarityChanged ||
      releaseStatusChanged ||
      searchModeChanged ||
      sortChanged ||
      translatedOnlyChanged ||
      countryFamiliarityChanged ||
      settingPlaceChanged ||
      settingPeriodChanged ||
      moodsChanged ||
      paceChanged ||
      moodStrictnessChanged ||
      (loadedKey === "" &&
        !searchQuery &&
        selectedGenres.length === 0 &&
        !originalLanguageChanged &&
        !countryChanged &&
        (selectedSourceId !== null ||
          selectedSimilarKey !== "" ||
          selectedExcludeKey !== "" ||
          selectedPublishedAfter !== null ||
          selectedPublishedBefore !== null ||
          selectedLength !== "" ||
          selectedSeriesMode !== "all" ||
          selectedAuthorFamiliarity !== "all" ||
          selectedReleaseStatus !== "all" ||
          selectedTranslatedOnly ||
          selectedOriginalLanguage !== "" ||
          selectedCountry !== "" ||
          selectedCountryFamiliarity !== "all" ||
          selectedSettingPlace !== "" ||
          selectedSettingPeriod !== "" ||
          selectedMoodsKey !== "" ||
          selectedPace !== "" ||
          selectedSort !== "score"))
        ? 0
        : yearChanged
          ? FILTER_DEBOUNCE_MS
          : FILTER_DEBOUNCE_MS;
    if (delay === 0) {
      void fetchInitialFilteredDiscover(
        key,
        searchQuery,
        selectedGenres,
        selectedSourceId,
        selectedSimilarToRead,
        selectedSimilarToCandidate,
        selectedSimilarToList,
        selectedExcludeGenres,
        selectedPublishedAfter,
        selectedPublishedBefore,
        selectedLength,
        selectedSeriesMode,
        selectedAuthorFamiliarity,
        selectedReleaseStatus,
        selectedSearchMode,
        selectedSort,
        selectedAward,
        selectedHonorLevel,
        selectedTranslatedOnly,
        selectedOriginalLanguage,
        selectedCountry,
        selectedCountryFamiliarity,
        selectedSettingPlace,
        selectedSettingPeriod,
        selectedMoods,
        selectedPace,
        effectiveMoodStrictness,
        selectedSimilarToReads,
        selectedSimilarToCandidates,
        selectedNotSimilarToReads,
        selectedNotSimilarToCandidates,
      );
      return;
    }
    discoverFilterDebounceTimer = setTimeout(() => {
      discoverFilterDebounceTimer = null;
      void fetchInitialFilteredDiscover(
        key,
        searchQuery,
        selectedGenres,
        selectedSourceId,
        selectedSimilarToRead,
        selectedSimilarToCandidate,
        selectedSimilarToList,
        selectedExcludeGenres,
        selectedPublishedAfter,
        selectedPublishedBefore,
        selectedLength,
        selectedSeriesMode,
        selectedAuthorFamiliarity,
        selectedReleaseStatus,
        selectedSearchMode,
        selectedSort,
        selectedAward,
        selectedHonorLevel,
        selectedTranslatedOnly,
        selectedOriginalLanguage,
        selectedCountry,
        selectedCountryFamiliarity,
        selectedSettingPlace,
        selectedSettingPeriod,
        selectedMoods,
        selectedPace,
        effectiveMoodStrictness,
        selectedSimilarToReads,
        selectedSimilarToCandidates,
        selectedNotSimilarToReads,
        selectedNotSimilarToCandidates,
      );
    }, delay);
    return () => {
      if (discoverFilterDebounceTimer) {
        clearTimeout(discoverFilterDebounceTimer);
        discoverFilterDebounceTimer = null;
      }
    };
  });

  $effect(() => {
    if (savedSemanticDebounceTimer) {
      clearTimeout(savedSemanticDebounceTimer);
      savedSemanticDebounceTimer = null;
    }
    const inSaved = activeView === "saved";
    const key = activeSavedSemanticKey;
    const snapshot = buildSavedSemanticSnapshot(key);
    if (!key) {
      savedSemanticAbortController?.abort();
      savedSemanticAbortController = null;
      savedSemanticBooks = [];
      savedSemanticMeta = null;
      savedSemanticLoadedKey = "";
      savedSemanticOffset = 0;
      savedSemanticHasMore = false;
      savedSemanticPending = false;
      savedSemanticLoading = false;
      savedSemanticError = "";
      return;
    }
    if (!inSaved || !hydratedSlices.saved) {
      savedSemanticAbortController?.abort();
      savedSemanticAbortController = null;
      savedSemanticPending = false;
      savedSemanticLoading = false;
      return;
    }
    if (untrack(() => savedSemanticLoadedKey) === key) {
      savedSemanticPending = false;
      return;
    }
    savedSemanticAbortController?.abort();
    savedSemanticAbortController = null;
    savedSemanticLoading = false;
    savedSemanticPending = true;
    savedSemanticError = "";
    savedSemanticOffset = 0;
    savedSemanticHasMore = false;
    savedSemanticDebounceTimer = setTimeout(() => {
      savedSemanticDebounceTimer = null;
      void fetchInitialSavedSemantic(snapshot);
    }, FILTER_DEBOUNCE_MS);
    return () => {
      if (savedSemanticDebounceTimer) {
        clearTimeout(savedSemanticDebounceTimer);
        savedSemanticDebounceTimer = null;
      }
    };
  });

  $effect(() => {
    if (decisionQueryDebounceTimer) {
      clearTimeout(decisionQueryDebounceTimer);
      decisionQueryDebounceTimer = null;
    }
    const inDecisions = activeView === "decisions";
    const decisionsHydrated = hydratedSlices.decisions;
    const queried = isQueriedDecisionMode;
    const key = activeDecisionQueryKey;
    const apiStatus = activeDecisionApiStatus;
    const loadedKey = untrack(() => queriedDecisionLoadedKey);
    const searchQuery = decisionsSearch.trim();
    const selectedGenre = decisionsGenre.trim();
    if (!queried) {
      decisionQueryAbortController?.abort();
      decisionQueryAbortController = null;
      queriedDecisionPending = false;
      queriedDecisionBooks = [];
      queriedDecisionOffset = 0;
      queriedDecisionsHasMore = false;
      queriedDecisionLoadedKey = "";
      previousQueriedDecisionStatus = apiStatus;
      decisionsLoading = false;
      decisionsLoadError = "";
      return;
    }
    if (!inDecisions || !decisionsHydrated) {
      decisionQueryAbortController?.abort();
      decisionQueryAbortController = null;
      queriedDecisionPending = false;
      decisionsLoading = false;
      return;
    }
    const statusChanged = previousQueriedDecisionStatus !== apiStatus;
    previousQueriedDecisionStatus = apiStatus;
    if (loadedKey === key) return;
    queriedDecisionPending = true;
    decisionsLoadError = "";
    const delay = statusChanged || loadedKey === "" && !searchQuery && !selectedGenre
      ? 0
      : FILTER_DEBOUNCE_MS;
    if (delay === 0) {
      void fetchInitialQueriedDecisions(key, apiStatus, searchQuery, selectedGenre);
      return;
    }
    decisionQueryDebounceTimer = setTimeout(() => {
      decisionQueryDebounceTimer = null;
      void fetchInitialQueriedDecisions(key, apiStatus, searchQuery, selectedGenre);
    }, delay);
    return () => {
      if (decisionQueryDebounceTimer) {
        clearTimeout(decisionQueryDebounceTimer);
        decisionQueryDebounceTimer = null;
      }
    };
  });

  $effect(() => {
    const selectedId = discoverSourceId;
    if (selectedId === null) return;
    if (discoverSources.some((source) => source.id === selectedId)) {
      if (untrack(() => discoverSourceNotice !== null)) {
        discoverSourceNotice = null;
      }
      return;
    }
    const matchedWorkspaceSource = workspaceSources.find(
      (source) => source.id === selectedId,
    );
    const defaultId = workspaceProfile.default_source_id ?? null;
    if (matchedWorkspaceSource && !sourceEnabled(matchedWorkspaceSource)) {
      discoverSourceNotice = {
        reason: "paused",
        source_id: selectedId,
        label: matchedWorkspaceSource.label,
      };
    } else if (
      typeof defaultId === "number" &&
      defaultId === selectedId &&
      !defaultSourceEnabled
    ) {
      discoverSourceNotice = {
        reason: "paused",
        source_id: selectedId,
        label: "Bookward demo books",
      };
    } else {
      discoverSourceNotice = {
        reason: "missing",
        source_id: selectedId,
        label: null,
      };
    }
    discoverSourceId = null;
    if (typeof window !== "undefined" && activeView === "discover") {
      const currentLocation = new URL(window.location.href);
      if (currentLocation.searchParams.has("source")) {
        const nextUrl = buildViewUrl(currentLocation, {
          view: activeView,
          decisionFilter,
          digestMode,
          discoverSourceId: null,
          similarToRead,
          similarToCandidate,
          similarToList,
          similarToReads,
          similarToCandidates,
          notSimilarToReads,
          notSimilarToCandidates,
          searchQuery: discoverSearch,
          genres: discoverGenres,
          excludeGenres: discoverExcludedGenres,
          publishedAfter: discoverPublishedAfter,
          publishedBefore: discoverPublishedBefore,
          length: discoverLength,
          releaseStatus: discoverReleaseStatus,
          award: discoverAward,
          honorLevel: discoverHonorLevel,
          discoverSort,
          seriesMode: discoverSeriesMode,
          authorFamiliarity: discoverAuthorFamiliarity,
          countryFamiliarity: discoverCountryFamiliarity,
          moods: discoverMoods,
          pace: discoverPace,
          moodStrictness: discoverMoodStrictness,
          clearDigestPeriod: !digestMode,
        });
        if (nextUrl.href !== currentLocation.href) {
          void goto(nextUrl, { replaceState: true, shallow: true });
        }
      }
    }
  });

  $effect(() => {
    if (!hydratedSlices.saved) return;
    if (savedSelectedTags.length === 0) return;
    const availableKeys = new Set(savedTags.map((tag) => tag.toLowerCase()));
    const nextIncluded = savedSelectedTags.filter((tag) =>
      availableKeys.has(tag.toLowerCase()),
    );
    if (nextIncluded.length !== savedSelectedTags.length) {
      savedSelectedTags = nextIncluded;
      syncViewFilterUrl("saved", {
        tags: nextIncluded,
        excludeTags: savedExcludedTags,
      });
    }
  });


  $effect(() => {
    const anchorId = pendingSettingsAnchorId;
    if (!anchorId || typeof window === "undefined") return;
    if (activeView !== "settings" || restoreFenced) {
      pendingSettingsAnchorId = null;
      return;
    }
    if (workspaceBackupStatus !== null) {
      pendingSettingsAnchorId = null;
      void tick().then(() => {
        if (activeView !== "settings" || restoreFenced) return;
        scrollIntoStickyShellView(document.getElementById(anchorId), {
          behavior: "auto",
          focus: false,
        });
      });
      return;
    }
    const cancelPendingAnchor = () => {
      pendingSettingsAnchorId = null;
    };
    window.addEventListener("wheel", cancelPendingAnchor, { passive: true });
    window.addEventListener("touchmove", cancelPendingAnchor, { passive: true });
    window.addEventListener("pointerdown", cancelPendingAnchor, { passive: true });
    window.addEventListener("keydown", cancelPendingAnchor);
    return () => {
      window.removeEventListener("wheel", cancelPendingAnchor);
      window.removeEventListener("touchmove", cancelPendingAnchor);
      window.removeEventListener("pointerdown", cancelPendingAnchor);
      window.removeEventListener("keydown", cancelPendingAnchor);
    };
  });

  $effect(() => {
    if (restoreFenced) {
      if (activeView !== "settings") {
        activeView = "settings";
      }
      const entering = !wasRestoreFenced;
      wasRestoreFenced = true;
      if (entering) {
        jobTracker.reset();
        actionJobCoordinator.reset();
        notifications.clearPending();
        bufferedRefreshDeltas = [];
        localScanningQueued = false;
      }
      if (typeof window !== "undefined" && !ResolvedSettingsView) {
        if (!settingsChunkError && !settingsChunkLoading) {
          void requestSettingsView();
        }
      } else {
        void tick().then(() => {
          if (
            entering ||
            (typeof document !== "undefined" &&
              document.activeElement === document.body)
          ) {
            backupRecoverySection?.focus();
          }
        });
      }
    } else if (wasRestoreFenced) {
      wasRestoreFenced = false;
      urlNavigation.syncFromUrl(page.shallow?.url ?? page.url);
    }
  });

  onMount(() => {
    if (restoreFenced) {
      if (!ResolvedSettingsView) {
        void requestSettingsView();
      } else {
        backupRecoverySection?.focus();
      }
    }
    const onPopState = () => {
      syncFromUrl(new URL(window.location.href));
    };
    const onKeydown = (event: KeyboardEvent) => {
      if (
        canOpenQuickJumpShortcut(event, {
          restoreFenced,
          isOpen: librarySearchOpen,
        })
      ) {
        event.preventDefault();
        openLibrarySearch(document.activeElement);
        return;
      }
      if (!event.defaultPrevented && canDismissNotificationsOnEscape(event, { openReadMenuId })) {
        const focusWasInToast = Boolean(
          document.activeElement?.closest?.("[data-sticky-toast-stack]"),
        );
        if (notifications.dismissAll() && focusWasInToast) {
          void tick().then(() => {
            if (!isFocusLost()) return;
            resolveFocusTarget(
              resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
            )?.focus({ preventScroll: true });
          });
        }
      }
    };
    window.addEventListener("popstate", onPopState);
    window.addEventListener("keydown", onKeydown);
    const unsubscribeRatingSource = getSharedRatingSession(
      sessionKey,
    ).subscribeItemSource((id, source) => {
      workspaceHistory = workspaceHistory.map((entry) =>
        entry.id === id ? { ...entry, source } : entry,
      );
    });
    const context = (
      document as Document & {
        modelContext?: {
          registerTool: (
            tool: unknown,
            options?: { signal?: AbortSignal },
          ) => void | Promise<void>;
        };
      }
    ).modelContext;
    const lifecycle = new AbortController();
    if (context?.registerTool) {
      void Promise.resolve(
        context.registerTool(
          {
            name: "shortlist_book",
            title: "Shortlist a recommendation",
            description:
              "Save one currently recommended book to the Bookward shortlist using its numeric recommendation ID.",
            inputSchema: {
              type: "object",
              properties: { id: { type: "integer", minimum: 1 } },
              required: ["id"],
              additionalProperties: false,
            },
            annotations: { readOnlyHint: false, untrustedContentHint: false },
            async execute(input: unknown) {
              const id = Number((input as { id?: unknown })?.id);
              const targetBook = allBooks.find(
                (book) => book.id === id && book.status === "recommended",
              );
              if (!Number.isInteger(id) || !targetBook)
                throw new Error("Choose a current recommendation ID.");
              const runId = String(targetBook.recommendation_run_id || "").trim();
              const body = new URLSearchParams({
                id: String(id),
                status: "saved",
                view: activeView,
                ...(runId ? { run_id: runId } : {}),
                ...(data.user?.profile_id
                  ? { __profile_id: data.user.profile_id }
                  : {}),
              });
              const expectedEpoch = discoverSession.getEpoch();
              const snapshot = { ...targetBook };
              const mcpKey = `mcp-save-${id}`;
              withPending(mcpKey, true);
              const change = optimisticBookStatus(id, "saved");
              try {
                await telemetry.flush();
                const actionUrl = new URL("?/decide", window.location.href);
                actionUrl.searchParams.set("view", activeView);
                const response = await fetch(actionUrl, {
                  method: "POST",
                  headers: {
                    accept: "application/json",
                    "content-type": "application/x-www-form-urlencoded",
                    "x-sveltekit-action": "true",
                    ...profileHeaders,
                  },
                  body,
                });
                const rawText = await response.text();
                if (!response.ok) {
                  let parsedPayload: unknown = {};
                  try {
                    parsedPayload = JSON.parse(rawText);
                  } catch {
                    parsedPayload = {};
                  }
                  const maybeAction = (() => {
                    try {
                      return deserialize(rawText);
                    } catch {
                      return null;
                    }
                  })();
                  if (
                    maybeAction &&
                    (maybeAction.type === "failure" || maybeAction.type === "error")
                  ) {
                    throw new Error(
                      actionResultMessage(maybeAction, "Could not shortlist that book."),
                    );
                  }
                  throw new Error(
                    payloadErrorMessage(parsedPayload, "Could not shortlist that book."),
                  );
                }
                const actionResult = deserialize(rawText);
                if (actionResult.type === "failure" || actionResult.type === "error") {
                  throw new Error(
                    actionResultMessage(actionResult, "Could not shortlist that book."),
                  );
                }
                if (discoverSession.getEpoch() !== expectedEpoch) {
                  return { id, status: "saved" };
                }
                await applyAction(actionResult);
                const resultData =
                  actionResult.type === "success"
                    ? (actionResult.data as ActionResponseData | undefined)
                    : undefined;
                if (resultData?.delta) {
                  applyActionDelta(
                    resultData.delta,
                    new Map([[id, snapshot]]),
                    { skipRefill: true },
                  );
                } else {
                  commitBookStatusDeltas(
                    [{ id, status: "saved" }],
                    new Map([[id, snapshot]]),
                    { skipRefill: true },
                  );
                }
                change?.commit?.(actionResult);
                go("saved");
                return { id, status: "saved" };
              } catch (error) {
                change?.rollback?.();
                announceActionError(
                  error instanceof Error ? error.message : "Could not shortlist that book.",
                );
                throw error;
              } finally {
                withPending(mcpKey, false);
              }
            },
          },
          { signal: lifecycle.signal },
        ),
      ).catch(() => undefined);
    }
    return () => {
      lifecycle.abort();
      unsubscribeRatingSource();
      jobTracker.destroy();
      notifications.destroy();
      if (discoverFilterDebounceTimer) clearTimeout(discoverFilterDebounceTimer);
      if (decisionQueryDebounceTimer) clearTimeout(decisionQueryDebounceTimer);
      discoverSession.destroy();
      sliceHydrationAbortController?.abort();
      decisionQueryAbortController?.abort();
      catalogPollerControls?.abortInFlight();
      void telemetry.flush({ beacon: true });
      telemetry.destroy();
      window.removeEventListener("popstate", onPopState);
      window.removeEventListener("keydown", onKeydown);
    };
  });

  function hasActiveFilterForView(view: FilterableView): boolean {
    const supportsAdvancedFilters =
      (view === "discover" && !digestVisible) || view === "saved";
    const hasYearFilter =
      view === "discover" && !digestVisible
        ? discoverPublishedAfter !== null || discoverPublishedBefore !== null
        : view === "saved"
          ? savedPublishedAfter !== null || savedPublishedBefore !== null
          : false;
    return Boolean(
      searchForView(view).trim() ||
        includedGenresForView(view).length > 0 ||
        (view === "saved" &&
          (savedSelectedTags.length > 0 ||
            savedExcludedTags.length > 0 ||
            savedOwnedOnly ||
            savedBookFormat !== "" ||
            savedChallengeFilter !== "" ||
            savedOnLoanOnly ||
            savedOnHoldOnly ||
            savedMoods.length > 0 ||
            savedPace !== "" ||
            savedMoodStrictness !== DEFAULT_MOOD_STRICTNESS ||
            savedShelfLocationFilter.trim() ||
            savedInventoryStatusFilter !== "all" ||
            savedCopyConditionFilter !== "" ||
            savedAcquisitionSourceFilter.trim() ||
            savedRecommendedByFilter.trim() ||
            savedAgeBucket !== "" ||
            savedTimeBudget !== "" ||
            savedTranslatedOnly ||
            savedOriginalLanguage.trim() !== "" ||
            savedCountry.trim() !== "" ||
            savedCountryFamiliarity !== "all" ||
            savedMissingMetadata !== "" ||
            savedSettingPlace.trim() !== "" ||
            savedSettingPeriod.trim() !== "")) ||
        (view === "decisions" &&
          decisionFilter === "dnf" &&
          dnfRevisitLaterOnly) ||
        (supportsAdvancedFilters &&
          (lengthForView(view) !== "" ||
            excludedGenresForView(view).length > 0 ||
            hasYearFilter ||
            seriesModeForView(view) !== "all" ||
            authorFamiliarityForView(view) !== "all" ||
            releaseStatusForView(view) !== "all" ||
            awardForView(view).trim() !== "" ||
            honorLevelForView(view) !== "")) ||
        (view === "discover" &&
          (effectiveDiscoverSourceId !== null ||
            hasActiveDiscoverSimilar ||
            discoverTranslatedOnly ||
            discoverOriginalLanguage.trim() !== "" ||
            discoverCountry.trim() !== "" ||
            discoverCountryFamiliarity !== "all" ||
            discoverSettingPlace.trim() !== "" ||
            discoverSettingPeriod.trim() !== "" ||
            discoverMoods.length > 0 ||
            discoverPace !== "" ||
            discoverMoodStrictness !== DEFAULT_MOOD_STRICTNESS)),
    );
  }

  const activeSemanticMeta = $derived.by(() => {
    if (activeView !== "discover" && activeView !== "saved") return null;
    if (searchModeForView(activeView) !== "semantic" || !searchForView(activeView).trim()) return null;
    if (activeView === "saved") return savedSemanticMeta;
    return digestVisible ? null : discoverSemanticSearch;
  });

  const semanticSearchNotice = $derived.by(() => {
    const meta = activeSemanticMeta;
    if (!meta) return "";
    if (meta.literal_candidates === 1) {
      return "Semantic search is on. We searched 1 book by text because its index wasn’t ready.";
    }
    if (meta.literal_candidates) {
      return `Semantic search is on. We searched ${meta.literal_candidates} books by text because their indexes weren’t ready.`;
    }
    if (meta.status !== "fallback") return "";
    if (meta.reason === "unsupported_backend") {
      return "Semantic search requires a dense embedding provider (such as FastEmbed, Ollama, or an OpenAI-compatible endpoint). Showing literal text matches instead.";
    }
    if (meta.reason === "missing_embeddings") {
      return "Semantic search embeddings for the active model are not ready yet. Showing literal text matches instead.";
    }
    return "Semantic search is temporarily unavailable from your embedding provider. Showing literal text matches instead.";
  });

  const shellRecommendationStatus = $derived.by(() => {
    if (
      activeView !== "discover" &&
      activeView !== "saved" &&
      activeView !== "decisions"
    ) {
      return { message: "", loading: false };
    }
    const view = activeView;
    if (view === "decisions" && decisionFilter === "read") {
      return { message: "", loading: false };
    }
    const viewHasFilter = hasActiveFilterForView(view);
    const viewSliceHydrated =
      view === "discover"
        ? digestRequested || hydratedSlices.discover
        : view === "saved"
          ? hydratedSlices.saved
          : decisionFilter === "read" || hydratedSlices.decisions;
    const viewHydrationError = !viewSliceHydrated
      ? sliceHydrationErrors[view]
      : "";
    const viewUnhydratedLoading = !viewSliceHydrated && !viewHydrationError;
    const rawViewBooks =
      view === "discover"
        ? discoverViewBooks
        : view === "saved"
          ? shortlistBooks
          : decisionBooks;
    const viewBooks = viewSliceHydrated ? rawViewBooks : [];
    const viewVisibleBooks = !viewSliceHydrated
      ? []
      : view === "discover"
        ? discoverViewVisibleBooks
        : viewBooks;
    const viewPaginationError = !viewSliceHydrated
      ? ""
      : view === "discover"
        ? discoverLoadError
        : view === "decisions" && decisionFilter !== "read"
          ? decisionsLoadError
          : "";
    const viewEmptyRefillLoading =
      viewSliceHydrated &&
      viewVisibleBooks.length === 0 &&
      ((view === "discover" &&
        !digestRequested &&
        (discoverLoading ||
          discoverSessionStarting ||
          (effectiveDiscoverHasMore &&
            hasUncommittedBookStatusOverrides &&
            !discoverLoadError))) ||
        (view === "decisions" &&
          decisionFilter !== "read" &&
          (decisionsLoading ||
            (decisionsHasMore &&
              hasUncommittedBookStatusOverrides &&
              !decisionsLoadError))));
    const viewInitialLoading =
      viewSliceHydrated &&
      ((view === "discover" &&
        hasActiveDiscoverFilter &&
        (filteredDiscoverPending ||
          (discoverLoading &&
            filteredDiscoverLoadedKey !== activeDiscoverFilterKey) ||
          (filteredDiscoverLoadedKey !== activeDiscoverFilterKey &&
            !discoverLoadError))) ||
        (view === "decisions" &&
          isQueriedDecisionMode &&
          (queriedDecisionPending ||
            (decisionsLoading &&
              queriedDecisionLoadedKey !== activeDecisionQueryKey))) ||
        (view === "saved" &&
          activeSavedSemanticKey !== "" &&
          (savedSemanticPending ||
            (savedSemanticLoading &&
              savedSemanticLoadedKey !== activeSavedSemanticKey) ||
            (savedSemanticLoadedKey !== activeSavedSemanticKey &&
              !savedSemanticError))) ||
        viewEmptyRefillLoading);
    const viewHasSavedSemanticError =
      viewSliceHydrated &&
      view === "saved" &&
      activeSavedSemanticKey !== "" &&
      Boolean(savedSemanticError);
    const loading =
      viewUnhydratedLoading ||
      viewInitialLoading ||
      (view === "decisions" &&
        decisionFilter === "dnf" &&
        viewBooks.length === 0 &&
        importedDnfLoading);
    const message = formatRecommendationStatus({
      view,
      visibleCount: viewVisibleBooks.length,
      matchedCount: viewBooks.length,
      shortlistTotalCount,
      totalDecisionCount: unfilteredDecisionBooks.length,
      hasActiveFilter: viewHasFilter,
      decisionFilter,
      digestVisible,
      digestRequested,
      discoverHasMore: effectiveDiscoverHasMore,
      decisionsHasMore,
      hydrating: viewUnhydratedLoading,
      loading: viewInitialLoading,
      hasError: Boolean(
        viewHydrationError || viewPaginationError || viewHasSavedSemanticError,
      ),
      emptyDiscoverState,
      importedDnfCount: filteredImportedDnfItems.length,
      importedDnfLoading,
      importedDnfError: Boolean(importedDnfError),
    });
    return {
      message: !loading && message && semanticSearchNotice
        ? `${message} ${semanticSearchNotice}`
        : message,
      loading,
    };
  });
</script>

<svelte:window onfocus={refreshLocalToday} />
<svelte:document
  onvisibilitychange={() => {
    if (document.visibilityState === "visible") refreshLocalToday();
  }}
/>

<svelte:head>
  <title>{activeView === "saved" ? "Shortlist · Bookward" : activeView === "decisions" && decisionFilter === "read" ? "Reading history · Bookward" : activeView === "decisions" ? "History · Bookward" : activeView === "sources" ? "Sources · Bookward" : activeView === "settings" ? "Settings · Bookward" : "Discover · Bookward"}</title>
  <meta
    name="description"
    content="Personal book recommendations from your Goodreads history and trusted upcoming-book lists."
  />
</svelte:head>

<a
  href="#main-content"
  class="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-50 focus:btn focus:preset-filled-primary-500"
  >Skip to content</a
>

<div
  data-sticky-shell
  {@attach fromAction(stickyShell, () => ({
    toastActive: Boolean(undoBanner || transientNotice),
    toastKey: `${undoBanner?.key ?? ""}:${transientNotice?.id ?? ""}`,
    viewKey: activeView,
  }))}
  class="relative isolate flex min-h-screen flex-col overflow-x-clip text-surface-900-100 before:pointer-events-none before:fixed before:inset-0 before:-z-10 before:content-[''] before:bg-[radial-gradient(circle_at_14%_2%,_color-mix(in_oklab,_var(--glow-primary)_72%,_transparent)_0%,_transparent_36%),radial-gradient(circle_at_86%_8%,_color-mix(in_oklab,_var(--glow-secondary)_60%,_transparent)_0%,_transparent_32%),radial-gradient(circle_at_52%_100%,_color-mix(in_oklab,_var(--glow-tertiary)_64%,_transparent)_0%,_transparent_44%)] before:opacity-70 after:pointer-events-none after:fixed after:inset-0 after:-z-10 after:content-[''] after:bg-[linear-gradient(118deg,_transparent_0%,_color-mix(in_oklab,_var(--glow-primary)_22%,_transparent)_42%,_transparent_68%),linear-gradient(180deg,_transparent_50%,_color-mix(in_oklab,_var(--glow-secondary)_18%,_transparent)_100%)] after:opacity-90 dark:before:opacity-90 dark:after:opacity-100"
>
  <header
    class="sticky top-0 z-40 bg-surface-50-950/70 text-surface-950-50 backdrop-blur-xl"
  >
    <div
      class="header-reflow relative mx-auto flex min-h-16 max-w-7xl flex-wrap items-center gap-x-3 gap-y-2 px-4 py-2 sm:px-6 lg:gap-x-6 lg:px-8"
    >
      <a
        href="/"
        class="flex min-h-11 shrink-0 items-center gap-3 text-surface-950-50 no-underline"
        aria-label="Bookward home"
        onclick={onHomeClick}
        ><span class="grid size-10 overflow-hidden rounded-2xl shadow-lg shadow-primary-500/20"
          ><img src={bookwardMark} alt="" width="128" height="128" class="size-full object-cover" aria-hidden="true" /></span
        ><span class="hidden text-lg font-semibold tracking-tight sm:inline md:hidden lg:inline"
          >Bookward</span
        ></a
      >
      <nav
        class="hidden min-w-0 flex-1 basis-[15rem] flex-wrap items-center gap-1.5 py-1 md:flex"
        aria-label="Primary navigation"
      >
        {#each navItems as item}{const Icon = $derived(item.icon)}<button
            type="button"
            class={`btn btn-sm min-h-11 disabled:pointer-events-none disabled:opacity-45 ${activeView === item.id ? "preset-filled-secondary-500" : "text-surface-800-200 hover:bg-surface-500/20"}`}
            aria-current={activeView === item.id ? "page" : undefined}
            disabled={restoreFenced && item.id !== "settings"}
            onclick={() => go(item.id)}
            ><Icon size={16} strokeWidth={1.8} /><span>{item.label}</span>{#if item.id === "saved"}<span class="badge badge-sm preset-tonal-secondary">{shortlistTotalCount}</span>{/if}</button
      >{/each}
      </nav>
      <div class="ml-auto flex shrink-0 items-center gap-2">
        {#if !restoreFenced}
          <button
            type="button"
            data-library-search-trigger
            class="btn min-h-11 min-w-11 shrink-0 items-center gap-2 rounded-full border border-surface-300-700/70 bg-surface-100-900/70 px-3 text-surface-800-200 transition-colors hover:border-surface-400-600 hover:bg-surface-200-800/80 hover:text-surface-950-50"
            aria-keyshortcuts="Meta+K Control+K"
            title="Search library (⌘K / Ctrl+K)"
            onclick={(event) => openLibrarySearch(event.currentTarget)}
          >
            <Search size={17} strokeWidth={1.9} aria-hidden="true" /><span class="sr-only text-xs font-medium sm:not-sr-only sm:inline">Search library</span><kbd
              aria-hidden="true"
              class="hidden rounded border border-surface-300-700/70 bg-surface-200-800/90 px-1.5 py-0.5 font-sans text-[11px] font-medium text-surface-600-400 sm:inline"
              >⌘K</kbd
            >
          </button>
        {/if}
        {#if !restoreFenced && (activeView === "discover" || activeView === "saved" || activeView === "sources")}<form
            method="POST"
            action="?/runSync"
            {@attach enhance(setPending("sync"))}
            in:fade={{ duration: motionDuration(180) }}
            out:fade={{ duration: motionDuration(120) }}
          >
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
            <button
              class="btn btn-icon min-h-11 min-w-11 preset-tonal-primary"
              type="submit"
              aria-disabled={isPending("sync")}
              aria-label="Refresh recommendations"
              aria-busy={isPending("sync")}
              title={isPending("sync")
                ? "Refreshing active feeds and recommendations…"
                : "Refresh all active feeds and recommendations"}
              ><RefreshCw
                size={17}
                class={isPending("sync") ? "animate-spin" : ""}
              /></button
            >
          </form>{/if}
        <PopoverDialog
          bind:open={profileMenuOpen}
          topLayer
          panelId="profile-menu-panel"
          triggerLabel="Open profile menu"
          triggerTitle="Profile"
          dialogLabel="Profile"
          panelClass="fixed right-4 top-[4.25rem] left-auto bottom-auto z-50 m-0 max-h-[calc(100dvh-4.5rem)] min-w-0 w-[min(20rem,calc(100vw-2rem))] overflow-y-auto rounded-container border border-surface-200-800 preset-filled-surface-50-950 p-3 shadow-xl"
        >
          {#snippet trigger()}
            <CircleUserRound size={19} strokeWidth={1.8} aria-hidden="true" />
          {/snippet}
          {#snippet children({ close })}
            <div class="border-b border-surface-300-700/40 px-2 pb-3">
              <p class="text-reflow text-sm font-semibold text-surface-950-50">{data.user?.display_name?.trim() || (data.user?.has_local_username !== false && !data.user?.username?.trim().toLowerCase().startsWith("oidc:") ? data.user?.username : data.user ? "SSO user" : "") || "Account"}</p>
              {#if data.user?.role}<p class="mt-0.5 text-xs capitalize text-surface-700-300">{data.user.role}</p>{/if}
            </div>
            <div class="grid min-w-0 gap-1 py-2">
              <a href="/account" class="flex min-h-11 items-center gap-3 rounded-container px-3 text-sm text-surface-800-200 no-underline hover:preset-tonal-surface"><CircleUserRound size={17} aria-hidden="true" />Account settings</a>
              {#if data.user?.role === "admin"}<a href="/admin" class="flex min-h-11 items-center gap-3 rounded-container px-3 text-sm text-surface-800-200 no-underline hover:preset-tonal-surface"><KeyRound size={17} aria-hidden="true" />Manage accounts</a>{/if}
              <ThemePicker compact />
            </div>
            <LogoutMenuForm
              profileId={data.user?.profile_id}
              pending={isPending("logout")}
              onSubmit={submitLogout(close)}
            />
          {/snippet}
        </PopoverDialog>
      </div>
    </div>
  </header>

  <main
    id="main-content"
    tabindex="-1"
    class="min-h-0 min-w-0 w-full flex-1 overflow-y-auto md:overflow-y-visible"
  >
    <div
      class="mx-auto min-w-0 w-full max-w-7xl px-4 pb-10 pt-8 sm:px-6 lg:px-8 lg:pb-14 lg:pt-12"
    >
      <StatusRegion
        role="alert"
        message={transientNotice && formIsError ? transientNotice.message : ""}
        contextKey={transientNotice && formIsError ? String(transientNotice.id) : undefined}
        immediate
        announceOnMount
      />
      <StatusRegion
        message={formatUndoBannerStatus(undoBanner)}
        contextKey={undoBanner?.key}
        immediate
        announceOnMount
      />
      <StatusRegion
        message={transientNotice && !formIsError ? transientNotice.message : ""}
        contextKey={transientNotice && !formIsError ? String(transientNotice.id) : undefined}
        immediate
        announceOnMount
      />
      {#if undoBanners.length > 0 || transientNotice}
        <div
          data-sticky-toast-stack
          {@attach fromAction(stickyShellToast)}
          inert={Boolean(
            (markReadBook && MarkReadModalComponent) ||
              (authorModalTarget && AuthorBacklistModalComponent) ||
              (detailsBookId !== null && BookDetailsModalComponent) ||
              (librarrSearchOpen && LibrarrModalComponent) ||
              (removeReadItem && RemoveReadModalComponent),
          )}
          class="pointer-events-none fixed right-4 z-50 w-[min(22rem,calc(100vw-2rem))]"
        >
          <div
            class="pointer-events-auto flex max-h-[calc(100dvh-env(safe-area-inset-top)-5.25rem)] w-full flex-col gap-1.5 overflow-x-hidden overflow-y-auto overscroll-contain"
          >
            {#each undoBanners as banner (banner.key)}
              {const bannerTitle = $derived(undoBannerBookTitle(banner))}
              <div
                in:fly={{ x: 24, y: 8, duration: motionDuration(240) }}
                out:fly={{ x: 16, duration: motionDuration(170) }}
                class="relative w-full shrink-0 overflow-hidden rounded-lg border border-success-500/25 bg-surface-50-950/90 py-1.5 pr-1.5 pl-3 text-xs shadow-lg backdrop-blur-xl"
                role="group"
                aria-label={bannerTitle ? `Decision undo notification for ${bannerTitle}` : "Decision undo notification"}
              >
                <span
                  aria-hidden="true"
                  class="absolute inset-y-0 left-0 w-1 bg-success-500"
                ></span>
                <div class="flex items-center gap-2">
                  <span
                    class="shrink-0 text-success-700-300"
                    aria-hidden="true"
                  >
                    <Check size={16} />
                  </span>
                  <div class="flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1">
                    <div class="min-w-0 flex-[1_1_8rem] leading-snug wrap-anywhere">
                      {#if bannerTitle}
                        <p class="line-clamp-1 font-semibold text-surface-950-50">
                          {bannerTitle}
                        </p>
                      {/if}
                      <p class="text-surface-900-100">
                        {banner.message}
                      </p>
                    </div>
                    {#if banner.mutedAuthor}
                      {const mutedAuthor = $derived(banner.mutedAuthor)}
                      <form
                        method="POST"
                        action="?/unmuteAuthor"
                        {@attach enhance(setPending(
                          banner.key,
                          optimisticUnmuteAuthor(mutedAuthor.key, banner.key),
                        ))}
                      >
                        <ProfileField profileId={banner.profileId ?? data.user?.profile_id} view={activeView} />
                        <input type="hidden" name="key" value={mutedAuthor.key} />
                        <input type="hidden" name="name" value={mutedAuthor.name} />
                        <button
                          type="submit"
                          class="btn btn-sm min-h-8 px-2 text-xs preset-tonal-primary"
                          data-undo-button={banner.key}
                          disabled={isPending(banner.key)}
                          aria-busy={isPending(banner.key)}
                          aria-label={`Undo muting ${mutedAuthor.name}`}
                        >
                          {#if isPending(banner.key)}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} />{/if}
                          Undo
                        </button>
                      </form>
                    {:else if banner.followedAuthor}
                      {const followedAuthor = $derived(banner.followedAuthor)}
                      {#if followedAuthor.action === "follow"}
                        <form
                          method="POST"
                          action="?/unfollowAuthor"
                          {@attach enhance(setPending(
                            banner.key,
                            optimisticUnfollowAuthor(followedAuthor.key, undefined, banner.key),
                          ))}
                        >
                          <ProfileField profileId={banner.profileId ?? data.user?.profile_id} view={activeView} />
                          <input type="hidden" name="key" value={followedAuthor.key} />
                          <input type="hidden" name="name" value={followedAuthor.name} />
                          <button
                            type="submit"
                            class="btn btn-sm min-h-8 px-2 text-xs preset-tonal-primary"
                            data-undo-button={banner.key}
                            aria-disabled={isPending(banner.key) || undefined}
                            aria-busy={isPending(banner.key)}
                            aria-label={`Undo following ${followedAuthor.name}`}
                          >
                            {#if isPending(banner.key)}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} />{/if}
                            Undo
                          </button>
                        </form>
                      {:else}
                        <form
                          method="POST"
                          action="?/followAuthor"
                          {@attach enhance(setPending(
                            banner.key,
                            optimisticFollowAuthor(followedAuthor.name, undefined, banner.key),
                          ))}
                        >
                          <ProfileField profileId={banner.profileId ?? data.user?.profile_id} view={activeView} />
                          <input type="hidden" name="author" value={followedAuthor.name} />
                          <button
                            type="submit"
                            class="btn btn-sm min-h-8 px-2 text-xs preset-tonal-primary"
                            data-undo-button={banner.key}
                            aria-disabled={isPending(banner.key) || undefined}
                            aria-busy={isPending(banner.key)}
                            aria-label={`Undo unfollowing ${followedAuthor.name}`}
                          >
                            {#if isPending(banner.key)}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} />{/if}
                            Undo
                          </button>
                        </form>
                      {/if}
                    {:else if banner.mutedSeries}
                      {const mutedSeries = $derived(banner.mutedSeries)}
                      <form
                        method="POST"
                        action="?/unmuteSeries"
                        {@attach enhance(setPending(
                          banner.key,
                          optimisticUnmuteSeries(mutedSeries.key, banner.key),
                        ))}
                      >
                        <ProfileField profileId={banner.profileId ?? data.user?.profile_id} view={activeView} />
                        <input type="hidden" name="key" value={mutedSeries.key} />
                        <input type="hidden" name="name" value={mutedSeries.name} />
                        <button
                          type="submit"
                          class="btn btn-sm min-h-8 px-2 text-xs preset-tonal-primary"
                          data-undo-button={banner.key}
                          disabled={isPending(banner.key)}
                          aria-busy={isPending(banner.key)}
                          aria-label={`Undo muting ${mutedSeries.name}`}
                        >
                          {#if isPending(banner.key)}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} />{/if}
                          Undo
                        </button>
                      </form>
                    {:else if banner.mutedGenre}
                      {const mutedGenre = $derived(banner.mutedGenre)}
                      <form
                        method="POST"
                        action="?/unmuteGenre"
                        {@attach enhance(setPending(
                          banner.key,
                          optimisticUnmuteGenre(mutedGenre.key, banner.key),
                        ))}
                      >
                        <ProfileField profileId={banner.profileId ?? data.user?.profile_id} view={activeView} />
                        <input type="hidden" name="key" value={mutedGenre.key} />
                        <input type="hidden" name="name" value={mutedGenre.name} />
                        <button
                          type="submit"
                          class="btn btn-sm min-h-8 px-2 text-xs preset-tonal-primary"
                          data-undo-button={banner.key}
                          disabled={isPending(banner.key)}
                          aria-busy={isPending(banner.key)}
                          aria-label={`Undo muting ${mutedGenre.name}`}
                        >
                          {#if isPending(banner.key)}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} />{/if}
                          Undo
                        </button>
                      </form>
                    {:else}
                      <form
                        method="POST"
                        action="?/undoDecision"
                        {@attach enhance(submitUndoDecision(banner.key))}
                      >
                        <ProfileField profileId={banner.profileId ?? data.user?.profile_id} view={activeView} />
                        {#each banner.decisions as item (`${item.id}-${item.decision_id}`)}
                          <input type="hidden" name="id" value={item.id} />
                          <input type="hidden" name="decision_id" value={item.decision_id} />
                        {/each}
                        <button
                          type="submit"
                          class="btn btn-sm min-h-8 px-2 text-xs preset-tonal-primary"
                          data-undo-button={banner.key}
                          disabled={
                            isPending(banner.key) ||
                            banner.decisions.some((item) => isBookMutationPending(item.id))
                          }
                          aria-busy={isPending(banner.key)}
                          aria-label={
                            bannerTitle
                              ? `Undo ${banner.undo_label ?? "this decision"} for ${bannerTitle}`
                              : `Undo ${banner.undo_label ?? "this decision"}`
                          }
                        >
                          {#if isPending(banner.key)}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} />{/if}
                          Undo
                        </button>
                      </form>
                    {/if}
                  </div>
                  <button
                    type="button"
                    class="btn btn-icon btn-sm min-h-8 min-w-8 shrink-0 hover:preset-tonal-surface"
                    aria-label={bannerTitle ? `Dismiss undo notification for ${bannerTitle}` : "Dismiss undo notification"}
                    onclick={() => dismissUndoNotification(banner.key)}
                  >
                    <X size={15} />
                  </button>
                </div>
              </div>
            {/each}
            {#if transientNotice}
              <div
                class="grid w-full shrink-0 grid-cols-1"
                role="group"
                aria-label={formIsError
                  ? "Action error notification"
                  : formIsPending
                    ? "Action in progress notification"
                    : "Action success notification"}
                onpointerenter={() => notifications.setPointerInside(true)}
                onpointerleave={() => notifications.setPointerInside(false)}
                onfocusin={() => notifications.setFocusInside(true)}
                onfocusout={onNotificationFocusOut}
              >
                {#key transientNotice.id}
                  <div
                    in:fly={{ x: 24, y: 8, duration: motionDuration(240) }}
                    out:fly={{ x: 16, duration: motionDuration(170) }}
                    class={`relative col-start-1 row-start-1 w-full overflow-hidden rounded-lg border bg-surface-50-950/90 py-1.5 pr-1.5 pl-3 text-xs shadow-lg backdrop-blur-xl ${formIsError ? "border-error-500/25" : formIsPending ? "border-secondary-500/25" : "border-success-500/25"}`}
                  >
                    <span
                      aria-hidden="true"
                      class={`absolute inset-y-0 left-0 w-1 ${formIsError ? "bg-error-500" : formIsPending ? "bg-secondary-500" : "bg-success-500"}`}
                    ></span>
                    <div class="flex items-center gap-2">
                      <span
                        class={`shrink-0 ${formIsError ? "text-error-700-300" : formIsPending ? "text-secondary-700-300" : "text-success-700-300"}`}
                        aria-hidden="true"
                      >
                        {#if formIsError}<CircleQuestionMark size={16} />{:else if formIsPending}<RefreshCw size={16} class="animate-spin" />{:else}<Check size={16} />{/if}
                      </span>
                      <div class="min-w-0 flex-1">
                        <p class="leading-snug wrap-anywhere text-surface-900-100">
                          <span class="sr-only">{transientNotice.heading}:</span>
                          {transientNotice.message}
                        </p>
                      </div>
                      <button
                        type="button"
                        class="btn btn-icon btn-sm min-h-8 min-w-8 shrink-0 hover:preset-tonal-surface"
                        aria-label="Dismiss notification"
                        onclick={() => notifications.dismissTransient()}
                      >
                        <X size={15} />
                      </button>
                    </div>
                  </div>
                {/key}
              </div>
            {/if}
          </div>
        </div>
      {/if}

      {#snippet recommendationView(view: "discover" | "saved" | "decisions")}
        {const viewSearch = $derived(searchForView(view))}
        {const viewGenre = $derived(genreForView(view))}
        {const viewGenres = $derived(genresForView(view))}
        {const viewGenreOptions =
          $derived(!viewGenre || viewGenres.some((genre) => genre.toLowerCase() === viewGenre.toLowerCase())
            ? viewGenres
            : [viewGenre, ...viewGenres])}
        {const viewSupportsGenreExclusion =
          $derived((view === "discover" && !digestVisible) || view === "saved")}
        {const viewSupportsYearFilter =
          $derived((view === "discover" && !digestVisible) || view === "saved")}
        {const viewPublishedAfterInput =
          $derived(view === "saved"
            ? savedPublishedAfterInput
            : view === "discover"
              ? discoverPublishedAfterInput
              : "")}
        {const viewPublishedBeforeInput =
          $derived(view === "saved"
            ? savedPublishedBeforeInput
            : view === "discover"
              ? discoverPublishedBeforeInput
              : "")}
        {const viewPublicationYearRange = $derived(viewSupportsYearFilter
          ? view === "saved"
            ? savedPublicationYearRange
            : discoverPublicationYearRange
          : { publishedAfter: null, publishedBefore: null, error: "" })}
        {const viewHasYearFilter =
          $derived(viewPublicationYearRange.publishedAfter !== null ||
          viewPublicationYearRange.publishedBefore !== null)}
        {const viewYearSummaryText = $derived(formatPublicationYearRangeSummary(
          viewPublicationYearRange.publishedAfter,
          viewPublicationYearRange.publishedBefore,
        ))}
        {const viewIncludedGenres = $derived(viewSupportsGenreExclusion
          ? includedGenresForView(view)
          : [])}
        {const viewAvailableIncludeGenres = $derived(viewSupportsGenreExclusion
          ? viewGenres.filter(
              (genre) =>
                !viewIncludedGenres.some(
                  (included) => included.trim().toLowerCase() === genre.toLowerCase(),
                ),
            )
          : [])}
        {const viewExcludedGenres = $derived(viewSupportsGenreExclusion
          ? excludedGenresForView(view)
          : [])}
        {const viewAvailableExcludeGenres = $derived(viewSupportsGenreExclusion
          ? viewGenres.filter(
              (genre) =>
                !viewExcludedGenres.some(
                  (excluded) => excluded.trim().toLowerCase() === genre.toLowerCase(),
                ),
            )
          : [])}
        {const viewSupportsLengthFilter =
          $derived((view === "discover" && !digestVisible) || view === "saved")}
        {const viewLength = $derived(viewSupportsLengthFilter ? lengthForView(view) : "")}
        {const viewSupportsSeriesFilter =
          $derived((view === "discover" && !digestVisible) || view === "saved")}
        {const viewSeriesMode = $derived(viewSupportsSeriesFilter
          ? seriesModeForView(view)
          : "all")}
        {const viewAuthorFamiliarity = $derived(viewSupportsSeriesFilter
          ? authorFamiliarityForView(view)
          : "all")}
        {const viewCountryFamiliarity = $derived(viewSupportsSeriesFilter
          ? countryFamiliarityForView(view)
          : "all")}
        {const viewSupportsReleaseFilter =
          $derived((view === "discover" && !digestVisible) || view === "saved")}
        {const viewReleaseStatus = $derived(viewSupportsReleaseFilter
          ? releaseStatusForView(view)
          : "all")}
        {const viewAward = $derived(viewSupportsReleaseFilter ? awardForView(view) : "")}
        {const viewHonorLevel = $derived(viewSupportsReleaseFilter
          ? honorLevelForView(view)
          : "")}
        {const viewHasFilter = $derived(hasActiveFilterForView(view))}
        {const viewSliceHydrated =
          $derived(view === "discover"
            ? digestRequested || hydratedSlices.discover
            : view === "saved"
              ? hydratedSlices.saved
              : decisionFilter === "read" || hydratedSlices.decisions)}
        {const viewHydrationTarget =
          $derived(view === "discover"
            ? ("discover" as const)
            : view === "saved"
              ? ("saved" as const)
              : ("decisions" as const))}
        {const viewHydrationError = $derived(!viewSliceHydrated
          ? sliceHydrationErrors[viewHydrationTarget]
          : "")}
        {const viewUnhydratedLoading = $derived(!viewSliceHydrated && !viewHydrationError)}
        {const rawViewBooks =
          $derived(view === "discover"
            ? discoverViewBooks
            : view === "saved"
              ? shortlistBooks
              : decisionBooks)}
        {const viewBooks = $derived(viewSliceHydrated ? rawViewBooks : [])}
        {const viewVisibleBooks =
          $derived(!viewSliceHydrated
            ? []
            : view === "discover"
              ? discoverViewVisibleBooks
              : viewBooks)}
        {const viewHasMoreDiscoverBooks =
          $derived(view === "discover" &&
          !digestVisible &&
          viewSliceHydrated &&
          (viewVisibleBooks.length < viewBooks.length || effectiveDiscoverHasMore))}
        {const viewHasMoreDecisions =
          $derived(view === "decisions" &&
          decisionFilter !== "read" &&
          viewSliceHydrated &&
          decisionsHasMore)}
        {const viewHasMoreSavedSemantic =
          $derived(view === "saved" &&
          viewSliceHydrated &&
          activeSavedSemanticKey !== "" &&
          savedSemanticLoadedKey === activeSavedSemanticKey &&
          savedSemanticHasMore)}
        {const viewHasMoreBooks =
          $derived(viewHasMoreDiscoverBooks ||
          viewHasMoreDecisions ||
          viewHasMoreSavedSemantic)}
        {const viewPaginationError =
          $derived(!viewSliceHydrated
            ? ""
            : view === "discover"
              ? discoverLoadError
              : view === "decisions" && decisionFilter !== "read"
                ? decisionsLoadError
                : view === "saved" && activeSavedSemanticKey !== ""
                  ? savedSemanticError
                  : "")}
        {const viewEmptyRefillLoading =
          $derived(viewSliceHydrated &&
          viewVisibleBooks.length === 0 &&
          ((view === "discover" &&
            !digestVisible &&
            (discoverLoading ||
              discoverSessionStarting ||
              (effectiveDiscoverHasMore &&
                hasUncommittedBookStatusOverrides &&
                !discoverLoadError))) ||
            (view === "decisions" &&
              decisionFilter !== "read" &&
              (decisionsLoading ||
                (decisionsHasMore &&
                  hasUncommittedBookStatusOverrides &&
                  !decisionsLoadError)))))}
        {const viewInitialLoading =
          $derived(viewSliceHydrated &&
          ((view === "discover" &&
            hasActiveDiscoverFilter &&
            (filteredDiscoverPending ||
              (discoverLoading &&
                filteredDiscoverLoadedKey !== activeDiscoverFilterKey) ||
              (filteredDiscoverLoadedKey !== activeDiscoverFilterKey &&
                !discoverLoadError))) ||
            (view === "decisions" &&
              isQueriedDecisionMode &&
              (queriedDecisionPending ||
                (decisionsLoading &&
                  queriedDecisionLoadedKey !== activeDecisionQueryKey))) ||
            (view === "saved" &&
              activeSavedSemanticKey !== "" &&
              (savedSemanticPending ||
                (savedSemanticLoading &&
                  savedSemanticLoadedKey !== activeSavedSemanticKey) ||
                (savedSemanticLoadedKey !== activeSavedSemanticKey &&
                  !savedSemanticError))) ||
            viewEmptyRefillLoading))}
        {const viewEmptyError =
          $derived(!viewSliceHydrated
            ? ""
            : view === "discover"
              ? discoverLoadError
              : view === "decisions" && isQueriedDecisionMode
                ? decisionsLoadError
                : view === "saved" && activeSavedSemanticKey !== ""
                  ? savedSemanticError
                  : "")}
        {const viewShowDiscoverFooter =
          $derived(!digestVisible && viewHasMoreDiscoverBooks && !viewEmptyRefillLoading)}
        {const viewShowDecisionFooter =
          $derived(viewHasMoreDecisions && !viewEmptyRefillLoading)}
        {const viewShowSavedSemanticFooter =
          $derived(viewHasMoreSavedSemantic && !viewEmptyRefillLoading)}
        {const totalDecisionBooks = $derived(unfilteredDecisionBooks.length)}
        {const recommendationStatusMessage = $derived(formatRecommendationStatus({
          view,
          visibleCount: viewVisibleBooks.length,
          matchedCount: viewBooks.length,
          shortlistTotalCount,
          totalDecisionCount: totalDecisionBooks,
          hasActiveFilter: viewHasFilter,
          decisionFilter,
          digestVisible,
          digestRequested: digestPeriodRequested,
          discoverHasMore: effectiveDiscoverHasMore,
          decisionsHasMore,
          hydrating: viewUnhydratedLoading,
          loading: viewInitialLoading,
          hasError: Boolean(viewHydrationError || viewPaginationError),
          emptyDiscoverState,
          importedDnfCount: filteredImportedDnfItems.length,
          importedDnfLoading,
          importedDnfError: Boolean(importedDnfError),
        }))}
        {#snippet searchBox()}
              <div class="input flex min-h-11 w-full min-w-0 items-center gap-1 px-0! py-0! sm:min-w-44 sm:flex-1">
                <label class="flex min-h-11 min-w-0 flex-1 cursor-text items-center gap-2 self-stretch pl-3 pr-2">
                  <Search size={17} class="shrink-0 text-surface-700-300" />
                  <input
                    value={viewSearch}
                    oninput={(event) => setSearchForView(view, event.currentTarget.value)}
                    class="input-ghost min-h-11 min-w-0 flex-1 self-stretch"
                    aria-label={view === "saved" ? "Search shortlist" : view === "decisions" && decisionFilter === "read" ? "Search reading history" : view === "decisions" ? "Search past decisions" : "Search recommendations"}
                    placeholder={(view === "discover" && !digestVisible || view === "saved") && searchModeForView(view) === "semantic" ? "Describe a mood, theme, or vibe" : view === "saved" ? "Search shortlist or notes" : view === "decisions" ? "Search history or notes" : "Search books"}
                  />
                </label>
                {#if viewSearch}<button type="button" class="btn-icon btn-icon-sm mr-1 min-h-8 min-w-8 shrink-0 preset-tonal-surface" aria-label="Clear book search" onclick={() => setSearchForView(view, "")}><X size={15} /></button>{/if}
                {#if (view === "discover" && !digestVisible) || view === "saved"}
                  {const isSemanticSearch = $derived(searchModeForView(view) === "semantic")}
                  <button
                    type="button"
                    data-semantic-search-toggle
                    aria-pressed={isSemanticSearch}
                    aria-label={isSemanticSearch ? "Semantic mood search enabled; switch to literal text search" : "Switch to semantic mood search"}
                    class={`focus-ring btn mr-1.5 min-h-8 shrink-0 gap-1.5 px-2.5 text-xs font-medium ${isSemanticSearch ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                    onclick={() => toggleSearchModeForView(view)}
                  >
                    <Sparkles size={14} aria-hidden="true" />
                    <span>Semantic</span>
                  </button>
                {/if}
              </div>
        {/snippet}
        {#snippet genreFilter()}
              {#if viewSupportsGenreExclusion && viewGenres.length}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Genre"
                  srLabel={view === "saved" ? "for shortlist" : "for books"}
                  disabled={viewAvailableIncludeGenres.length === 0 || viewIncludedGenres.length >= MAX_INCLUDE_GENRES}
                  bind:value={() => includeGenreSelectValue(view), (next) => addGenreForView(view, next)}
                >
                  <option value="">{viewAvailableIncludeGenres.length === 0 ? "All genres selected" : viewIncludedGenres.length >= MAX_INCLUDE_GENRES ? "Genre limit reached" : viewIncludedGenres.length > 0 ? "Add another genre…" : "All genres"}</option>
                  {#each viewAvailableIncludeGenres as genre (genre)}<option value={genre}>{genreLabel(genre)}</option>{/each}
                </LabeledSelect>
              {:else if viewGenreOptions.length && !(view === "decisions" && decisionFilter === "read")}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Genre"
                  srLabel={view === "saved" ? "for shortlist" : view === "decisions" ? "for past decisions" : "for books"}
                  bind:value={() => viewGenre, (next) => setGenreForView(view, next)}
                >
                  <option value="">All genres</option>
                  {#each viewGenreOptions as genre (genre)}<option value={genre} selected={viewGenre.toLowerCase() === genre.toLowerCase()}>{genreLabel(genre)}</option>{/each}
                </LabeledSelect>
              {/if}
        {/snippet}
        {#snippet excludeGenreFilter()}
              {#if viewSupportsGenreExclusion && viewGenres.length}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Exclude genre"
                  srLabel={view === "saved" ? "from shortlist" : "from books"}
                  disabled={viewAvailableExcludeGenres.length === 0 || viewExcludedGenres.length >= MAX_EXCLUDE_GENRES}
                  bind:value={() => excludeGenreSelectValue(view), (next) => addExcludedGenreForView(view, next)}
                >
                  <option value="">{viewAvailableExcludeGenres.length === 0 ? "All genres excluded" : viewExcludedGenres.length >= MAX_EXCLUDE_GENRES ? "Exclusion limit reached" : "Exclude a genre…"}</option>
                  {#each viewAvailableExcludeGenres as genre (genre)}<option value={genre}>{genreLabel(genre)}</option>{/each}
                </LabeledSelect>
              {/if}
        {/snippet}
        {#snippet yearFilter()}
              {#if viewSupportsYearFilter}
                <div class="flex min-w-0 items-end gap-1.5">
                  <label class="block min-w-0 flex-1 text-xs font-medium text-surface-700-300 sm:w-24 sm:flex-none">
                    <span>From year<span class="sr-only"> {view === "saved" ? "for shortlist" : "for books"}</span></span>
                    <input
                      type="number"
                      inputmode="numeric"
                      min={MIN_PUBLICATION_YEAR}
                      max={MAX_PUBLICATION_YEAR}
                      step="1"
                      placeholder="YYYY"
                      data-year-filter="after"
                      aria-invalid={viewPublicationYearRange.error ? "true" : undefined}
                      value={viewPublishedAfterInput}
                      oninput={(event) => setPublicationYearForView(view, "after", event.currentTarget.value)}
                      class="input mt-1 min-h-11 w-full px-2.5 text-center preset-tonal-surface"
                    />
                  </label>
                  <span class="flex min-h-11 items-center text-xs text-surface-700-300" aria-hidden="true">–</span>
                  <label class="block min-w-0 flex-1 text-xs font-medium text-surface-700-300 sm:w-24 sm:flex-none">
                    <span>To year<span class="sr-only"> {view === "saved" ? "for shortlist" : "for books"}</span></span>
                    <input
                      type="number"
                      inputmode="numeric"
                      min={MIN_PUBLICATION_YEAR}
                      max={MAX_PUBLICATION_YEAR}
                      step="1"
                      placeholder="YYYY"
                      data-year-filter="before"
                      aria-invalid={viewPublicationYearRange.error ? "true" : undefined}
                      value={viewPublishedBeforeInput}
                      oninput={(event) => setPublicationYearForView(view, "before", event.currentTarget.value)}
                      class="input mt-1 min-h-11 w-full px-2.5 text-center preset-tonal-surface"
                    />
                  </label>
                </div>
              {/if}
        {/snippet}
        {#snippet lengthFilter()}
              {#if viewSupportsLengthFilter}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-56"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Length"
                  srLabel={view === "saved" ? "for shortlist" : "for books"}
                  bind:value={() => lengthForView(view), (next) => setLengthForView(view, next)}
                >
                  <option value="">Any length</option>
                  <option value="short">Short (&lt;300 pages)</option>
                  <option value="medium">Medium (300-499 pages)</option>
                  <option value="long">Long (500+ pages)</option>
                </LabeledSelect>
              {/if}
        {/snippet}
        {#snippet seriesFilter()}
              {#if viewSupportsSeriesFilter}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-56"
                  selectClass={`select mt-1 min-h-11 w-full ${viewSeriesMode !== "all" ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Series"
                  srLabel={view === "saved" ? "for shortlist" : "for books"}
                  bind:value={() => viewSeriesMode, (next) => setSeriesModeForView(view, next)}
                >
                  <option value="all">All books</option>
                  <option value="standalone">Standalone only</option>
                  <option value="started_series">Started series</option>
                  <option value="series_starter">Book 1 (series starters)</option>
                </LabeledSelect>
              {/if}
        {/snippet}
        {#snippet authorFilter()}
              {#if viewSupportsSeriesFilter}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass={`select mt-1 min-h-11 w-full ${viewAuthorFamiliarity !== "all" ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Author"
                  srLabel={view === "saved" ? "for shortlist" : "for books"}
                  bind:value={() => viewAuthorFamiliarity, (next) => setAuthorFamiliarityForView(view, next)}
                >
                  <option value="all">All authors</option>
                  <option value="followed_authors">Followed authors</option>
                  <option value="read_authors">Read authors</option>
                  <option value="new_authors">New authors</option>
                </LabeledSelect>
              {/if}
        {/snippet}
        {#snippet releaseFilter()}
              {#if viewSupportsReleaseFilter}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass={`select mt-1 min-h-11 w-full ${viewReleaseStatus !== "all" ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Release"
                  srLabel={view === "saved" ? "for shortlist" : "for books"}
                  bind:value={() => viewReleaseStatus, (next) => setReleaseStatusForView(view, next)}
                >
                  <option value="all">All releases</option>
                  <option value="published">Published now</option>
                  <option value="upcoming">Upcoming</option>
                </LabeledSelect>
                {#if viewReleaseStatus === "upcoming"}
                  <button
                    type="button"
                    data-upcoming-calendar-export
                    class="btn btn-sm btn-reflow min-h-11 shrink-0 gap-1.5 preset-tonal-surface"
                    aria-disabled={upcomingCalendarExporting || undefined}
                    aria-busy={upcomingCalendarExporting}
                    onclick={() =>
                      void downloadUpcomingCalendar(
                        view === "saved" ? "shortlist" : "discover",
                        viewAuthorFamiliarity,
                      )}
                  >
                    {#if upcomingCalendarExporting}
                      <RefreshCw size={15} class="animate-spin" aria-hidden="true" /> Exporting .ics…
                    {:else}
                      <Download size={15} aria-hidden="true" /> Download .ics
                    {/if}
                  </button>
                {/if}
              {/if}
        {/snippet}
        {#snippet awardFilters()}
              {#if viewSupportsReleaseFilter}
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Award</span>
                  <span class="sr-only">{view === "saved" ? " for shortlist" : " for books"}</span>
                  <input
                    type="search"
                    data-award-filter={view}
                    maxlength={MAX_AWARD_NAME_LENGTH}
                    placeholder="Booker, Hugo, Pulitzer…"
                    value={viewAward}
                    oninput={(event) =>
                      setAwardForView(view, (event.currentTarget as HTMLInputElement).value)}
                    class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${viewAward.trim() ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  />
                </label>
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-40"
                  selectClass={`select mt-1 min-h-11 w-full ${viewHonorLevel ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Honor"
                  srLabel={view === "saved" ? "for shortlist" : "for books"}
                  bind:value={() => viewHonorLevel, (next) => setHonorLevelForView(view, next)}
                >
                  <option value="">All honors</option>
                  {#each HONOR_LEVEL_OPTIONS as opt (opt.value)}
                    <option value={opt.value}>{opt.label}</option>
                  {/each}
                </LabeledSelect>
              {/if}
        {/snippet}
        {#snippet originFilters()}
              {#if (view === "discover" && !digestVisible) || view === "saved"}
                {const viewTranslatedOnly = $derived(view === "saved" ? savedTranslatedOnly : discoverTranslatedOnly)}
                <button
                  type="button"
                  data-translated-only-filter
                  aria-pressed={viewTranslatedOnly}
                  class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${
                    viewTranslatedOnly
                      ? "preset-tonal-primary"
                      : "preset-tonal-surface"
                  }`}
                  onclick={() => {
                    if (view === "saved") {
                      savedTranslatedOnly = !savedTranslatedOnly;
                    } else {
                      discoverTranslatedOnly = !discoverTranslatedOnly;
                    }
                    syncViewFilterUrl(view);
                  }}
                >
                  Translated
                </button>
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Language</span>
                  <input
                    type="search"
                    data-language-filter
                    list="bookward-languages"
                    aria-label={view === "saved" ? "Filter shortlist by original language" : "Filter recommendations by original language"}
                    placeholder="Language…"
                    value={view === "saved" ? savedOriginalLanguage : discoverOriginalLanguage}
                    oninput={(event) => {
                      const nextVal = (event.currentTarget as HTMLInputElement).value;
                      if (view === "saved") {
                        savedOriginalLanguage = nextVal;
                      } else {
                        discoverOriginalLanguage = nextVal;
                      }
                      syncViewFilterUrl(view);
                    }}
                    class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      (view === "saved" ? savedOriginalLanguage : discoverOriginalLanguage).trim()
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  />
                </label>
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Country</span>
                  <input
                    type="search"
                    data-country-filter
                    list="bookward-countries"
                    aria-label={view === "saved" ? "Filter shortlist by country" : "Filter recommendations by country"}
                    placeholder="Country…"
                    value={view === "saved" ? savedCountry : discoverCountry}
                    oninput={(event) => {
                      const nextVal = (event.currentTarget as HTMLInputElement).value;
                      if (view === "saved") {
                        savedCountry = nextVal;
                      } else {
                        discoverCountry = nextVal;
                      }
                      syncViewFilterUrl(view);
                    }}
                    class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      (view === "saved" ? savedCountry : discoverCountry).trim()
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  />
                </label>
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass={`select mt-1 min-h-11 w-full ${viewCountryFamiliarity !== "all" ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Country history"
                  srLabel={view === "saved" ? "for shortlist" : "for books"}
                  bind:value={() => viewCountryFamiliarity, (next) => setCountryFamiliarityForView(view, next)}
                >
                  <option value="all">All countries</option>
                  <option value="new_countries">New countries</option>
                  <option value="read_countries">Read countries</option>
                </LabeledSelect>
              {/if}
        {/snippet}
        {#snippet settingFilters()}
              {#if (view === "discover" && !digestVisible) || view === "saved"}
                {const activeSettingPlace =
                  $derived(view === "saved" ? savedSettingPlace : discoverSettingPlace)}
                {const activeSettingPeriod =
                  $derived(view === "saved" ? savedSettingPeriod : discoverSettingPeriod)}
                {const settingPlaceOptions =
                  $derived(view === "saved"
                    ? savedSettingPlaceOptions
                    : discoverSettingPlaceOptions)}
                {const settingPeriodOptions =
                  $derived(view === "saved"
                    ? savedSettingPeriodOptions
                    : discoverSettingPeriodOptions)}
                {#if settingPlaceOptions.length > 0 || activeSettingPlace.trim() !== ""}
                  <div
                    role="group"
                    aria-label={view === "saved"
                      ? "Filter shortlist by setting place"
                      : "Filter recommendations by setting place"}
                    data-setting-place-filters
                    class="flex flex-wrap items-center gap-1.5"
                  >
                    <span class="text-xs font-medium text-surface-700-300">Setting:</span>
                    {#each settingPlaceOptions as opt (opt.value)}
                      {const active =
                        $derived(activeSettingPlace.trim().toLowerCase() ===
                        opt.value.toLowerCase())}
                      <button
                        type="button"
                        data-setting-place-pill={opt.value}
                        aria-pressed={active}
                        class={`btn btn-xs btn-reflow min-h-9 ${
                          active
                            ? "border-secondary-500/70 preset-filled-secondary-500"
                            : "preset-tonal-surface"
                        }`}
                        onclick={() => toggleSettingPlaceForView(view, opt.value)}
                      >
                        {opt.value}
                      </button>
                    {/each}
                    {#if activeSettingPlace.trim() && !settingPlaceOptions.some((opt) => opt.value.toLowerCase() === activeSettingPlace.trim().toLowerCase())}
                      <button
                        type="button"
                        data-setting-place-pill={activeSettingPlace.trim()}
                        aria-pressed={true}
                        class="btn btn-xs btn-reflow min-h-9 border-secondary-500/70 preset-filled-secondary-500"
                        onclick={() =>
                          toggleSettingPlaceForView(view, activeSettingPlace.trim())}
                      >
                        {activeSettingPlace.trim()}
                      </button>
                    {/if}
                  </div>
                {/if}
                {#if settingPeriodOptions.length > 0 || activeSettingPeriod.trim() !== ""}
                  <div
                    role="group"
                    aria-label={view === "saved"
                      ? "Filter shortlist by historical period"
                      : "Filter recommendations by historical period"}
                    data-setting-period-filters
                    class="flex flex-wrap items-center gap-1.5"
                  >
                    <span class="text-xs font-medium text-surface-700-300">Era:</span>
                    {#each settingPeriodOptions as opt (opt.value)}
                      {const active =
                        $derived(activeSettingPeriod.trim().toLowerCase() ===
                        opt.value.toLowerCase())}
                      <button
                        type="button"
                        data-setting-period-pill={opt.value}
                        aria-pressed={active}
                        class={`btn btn-xs btn-reflow min-h-9 ${
                          active
                            ? "border-secondary-500/70 preset-filled-secondary-500"
                            : "preset-tonal-surface"
                        }`}
                        onclick={() => toggleSettingPeriodForView(view, opt.value)}
                      >
                        {opt.value}
                      </button>
                    {/each}
                    {#if activeSettingPeriod.trim() && !settingPeriodOptions.some((opt) => opt.value.toLowerCase() === activeSettingPeriod.trim().toLowerCase())}
                      <button
                        type="button"
                        data-setting-period-pill={activeSettingPeriod.trim()}
                        aria-pressed={true}
                        class="btn btn-xs btn-reflow min-h-9 border-secondary-500/70 preset-filled-secondary-500"
                        onclick={() =>
                          toggleSettingPeriodForView(view, activeSettingPeriod.trim())}
                      >
                        {activeSettingPeriod.trim()}
                      </button>
                    {/if}
                  </div>
                {/if}
              {/if}
        {/snippet}
        {#snippet originSuggestions()}
                <datalist id="bookward-languages">
                  {#each COMMON_LANGUAGE_OPTIONS as language (language)}
                    <option value={language}></option>
                  {/each}
                </datalist>
                <datalist id="bookward-countries">
                  {#each COMMON_COUNTRY_OPTIONS as country (country)}
                    <option value={country}></option>
                  {/each}
                </datalist>
        {/snippet}
        {#snippet moodStrictnessSlider(
          id: string,
          value: MoodStrictness,
          onChange: (next: MoodStrictness) => void,
          scope: "discover" | "shortlist",
        )}
          {const activeOption =
            $derived(MOOD_STRICTNESS_OPTIONS.find((opt) => opt.value === value) ??
            MOOD_STRICTNESS_OPTIONS[0])}
          <div
            data-mood-strictness-control={scope}
            class="flex flex-col gap-1 text-xs text-surface-700-300 sm:min-w-56"
          >
            <div class="flex items-center justify-between gap-2">
              <label for={id} class="font-medium text-surface-800-200">
                Strictness: <span class="text-secondary-700-300">{activeOption.label}</span>
              </label>
              <span class="text-xs text-surface-700-300">
                {activeOption.description}
              </span>
            </div>
            <input
              {id}
              type="range"
              min="0"
              max="2"
              step="1"
              data-mood-strictness-slider={scope}
              value={moodStrictnessToSliderValue(value)}
              aria-valuetext={`${activeOption.label} — ${activeOption.description}`}
              class="w-full cursor-pointer accent-secondary-500"
              oninput={(event) =>
                onChange(
                  sliderValueToMoodStrictness(
                    Number(event.currentTarget.value),
                  ),
                )}
            />
            <div
              class="flex items-center justify-between text-xs text-surface-700-300"
              aria-hidden="true"
            >
              {#each MOOD_STRICTNESS_OPTIONS as opt (opt.value)}
                <span class={opt.value === value ? "font-semibold text-secondary-700-300" : ""}>
                  {opt.label}
                </span>
              {/each}
            </div>
          </div>
        {/snippet}
        {#snippet searchControls()}
          <div class={`flex min-w-0 w-full flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end ${view === "discover" ? "" : "xl:max-w-md"}`}>
                {@render searchBox()}
                {@render genreFilter()}
                {@render excludeGenreFilter()}
                {@render yearFilter()}
              {#if view === "discover" && !digestVisible && discoverSources.length > 0}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Source"
                  srLabel="for books"
                  bind:value={() => (effectiveDiscoverSourceId !== null ? String(effectiveDiscoverSourceId) : ""), (next) => selectDiscoverSource(next ? Number(next) : null)}
                >
                  <option value="">All sources</option>
                  {#each discoverSources as source (source.id)}<option value={String(source.id)} selected={effectiveDiscoverSourceId === source.id}>{source.label}</option>{/each}
                </LabeledSelect>
              {/if}
                {@render lengthFilter()}
                {@render seriesFilter()}
                {@render authorFilter()}
                {@render releaseFilter()}
                {@render awardFilters()}
                {@render originFilters()}
                {@render originSuggestions()}
                {@render settingFilters()}
              {#if view === "discover" && !digestVisible}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-64"
                  selectClass={`select mt-1 min-h-11 w-full ${discoverSort !== "score" ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Sort by"
                  srLabel="for recommendations"
                  bind:value={() => discoverSort, (next) => setDiscoverSort(next)}
                >
                  <option value="score">Best match</option>
                  <option value="release_asc">Soonest release</option>
                  <option value="contrast">Outside your comfort zone</option>
                  <option value="neutral">Neutral (ignore taste)</option>
                </LabeledSelect>
                {const activeDiscoverMoodPaceCount =
                  $derived(discoverMoods.length + (discoverPace !== "" ? 1 : 0))}
                <details
                  data-discover-mood-pace-disclosure
                  class="w-full rounded-container bg-surface-50-950/60 px-3 py-1.5"
                >
                  <summary
                    data-discover-mood-pace-summary
                    class="focus-ring flex min-h-8 cursor-pointer list-none items-center justify-between gap-2 text-xs font-medium text-surface-800-200"
                  >
                    <span class="flex items-center gap-2">
                      <span>Mood &amp; Pace</span>
                      {#if activeDiscoverMoodPaceCount > 0}
                        <span class="badge badge-sm preset-filled-secondary-500 tabular-nums">
                          {activeDiscoverMoodPaceCount} active
                        </span>
                      {/if}
                    </span>
                    <ChevronDown size={15} aria-hidden="true" class="shrink-0 opacity-75" />
                  </summary>
                  <div class="mt-3 flex flex-col gap-3">
                    <div
                      role="group"
                      aria-label="Filter recommendations by pace"
                      data-discover-pace-filters
                      class="flex flex-wrap items-center gap-1.5"
                    >
                      <span class="text-xs font-medium text-surface-700-300">Pace:</span>
                      {#each PACE_OPTIONS as opt (opt.value)}
                        <button
                          type="button"
                          data-discover-pace-pill={opt.value}
                          aria-pressed={discoverPace === opt.value}
                          class={`btn btn-xs btn-reflow min-h-9 ${
                            discoverPace === opt.value
                              ? "border-secondary-500/70 preset-filled-secondary-500"
                              : "preset-tonal-surface"
                          }`}
                          onclick={() => toggleDiscoverPace(opt.value)}
                        >
                          {opt.label}
                        </button>
                      {/each}
                    </div>
                    <div
                      role="group"
                      aria-label="Filter recommendations by mood"
                      data-discover-mood-filters
                      class="flex flex-wrap items-center gap-1.5"
                    >
                      <span class="text-xs font-medium text-surface-700-300">Moods:</span>
                      {#each MOOD_OPTIONS as opt (opt.value)}
                        {const active = $derived(discoverMoods.includes(opt.value))}
                        <button
                          type="button"
                          data-discover-mood-pill={opt.value}
                          aria-pressed={active}
                          class={`btn btn-xs btn-reflow min-h-9 ${
                            active
                              ? "border-secondary-500/70 preset-filled-secondary-500"
                              : "preset-tonal-surface"
                          }`}
                          onclick={() => toggleDiscoverMood(opt.value)}
                        >
                          {opt.label}
                        </button>
                      {/each}
                    </div>
                    {@render moodStrictnessSlider(
                      "discover-mood-strictness",
                      discoverMoodStrictness,
                      setDiscoverMoodStrictness,
                      "discover",
                    )}
                  </div>
                </details>
              {/if}
          </div>
        {/snippet}
        {#snippet panelToggle(panel: ShortlistPanel, Icon: typeof Printer, label: string)}
          {const open = $derived(shortlistPanel === panel)}
          <button
            type="button"
            data-shortlist-panel-toggle={panel}
            aria-expanded={open}
            aria-controls={open ? `shortlist-panel-${panel}` : undefined}
            class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${open ? "preset-tonal-primary" : "preset-tonal-surface"}`}
            onclick={() => toggleShortlistPanel(panel)}
          >
            <Icon size={15} aria-hidden="true" /> {label}
            <ChevronDown
              size={15}
              aria-hidden="true"
              class={`transition-transform motion-reduce:transition-none ${open ? "rotate-180" : ""}`}
            />
          </button>
        {/snippet}
        {#snippet shortlistActions()}
          <div class="flex min-w-0 flex-col gap-3 xl:max-w-3xl xl:items-end">
            <div class="flex flex-wrap items-center gap-2">
                <button
                  bind:this={pickOneButtonEl}
                  type="button"
                  data-shortlist-pick-btn
                  class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-filled-primary-500"
                  disabled={shortlistBooks.length === 0}
                  onclick={() => pickNextShortlistBook(true)}
                >
                  <Shuffle size={15} aria-hidden="true" /> Pick one for me
                </button>
                {@render panelToggle("lists", ListOrdered, customLists.length > 0 ? `Lists (${customLists.length})` : "Lists")}
                {@render panelToggle("views", Bookmark, "Saved views")}
                {@render panelToggle("export", Printer, "Print & export")}
                <button
                  bind:this={shortlistSelectToggleButtonEl}
                  type="button"
                  data-shortlist-select-toggle
                  class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${shortlistSelectMode ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                  aria-pressed={shortlistSelectMode}
                  disabled={!shortlistSelectMode && shortlistBooks.length === 0}
                  onclick={toggleShortlistSelectMode}
                >
                  <Check size={15} aria-hidden="true" /> {shortlistSelectMode ? "Done selecting" : "Select"}
                </button>
            </div>
          </div>
        {/snippet}
        {#snippet shortlistFilters()}
          <div class="mb-5 flex min-w-0 flex-col gap-3 px-1 sm:px-0" data-shortlist-filters>
            <FilterSlot show={shortlistPanel === "lists"} id="shortlist-panel-lists" class="[&>section]:mb-0">
              <CustomListsPanel
                bind:this={customListsPanelRef}
                lists={customLists}
                listsLoading={customListsLoading}
                listsError={customListsError}
                selectedListId={selectedCustomListId}
                {profileHeaders}
                onSelectList={(id) => (selectedCustomListId = id)}
                onListsChanged={() => loadCustomLists(true)}
                onRetryLists={() => loadCustomLists(true)}
                onFindSimilarList={(list) =>
                  selectDiscoverSimilar({
                    entityType: "list",
                    entityId: list.id,
                    title: list.name,
                  })}
                onClose={() => (shortlistPanel = null)}
              />
            </FilterSlot>
            <FilterSlot show={shortlistPanel === "views"} id="shortlist-panel-views" class="[&>section]:mb-0">
              {@render savedViews()}
            </FilterSlot>
            <FilterSlot show={shortlistPanel === "export"} id="shortlist-panel-export">
              <section aria-label="Print and export" class="flex flex-wrap items-center gap-2 rounded-container bg-surface-50-950/60 p-4">
                <button
                  type="button"
                  data-shortlist-print-checklist-btn
                  class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-tonal-surface"
                  disabled={shortlistChecklistPartial || shortlistChecklistItems.length === 0}
                  onclick={() => void handlePrintShortlistChecklist()}
                >
                  <Printer size={15} aria-hidden="true" /> Print checklist
                </button>
                <button
                  type="button"
                  data-shortlist-copy-checklist-btn
                  class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-tonal-surface"
                  disabled={shortlistChecklistPartial || shortlistChecklistItems.length === 0}
                  onclick={() => void handleCopyShortlistChecklist()}
                >
                  <Copy size={15} aria-hidden="true" /> Copy checklist
                </button>
                <ExportReferencesControl
                  books={shortlistBooks}
                  exportName="bookward-shortlist"
                  controlId="shortlist"
                  loadedCount={shortlistBooks.length}
                  partial={shortlistChecklistPartial}
                  partialMessage={shortlistChecklistPartial
                    ? `Exports the ${shortlistBooks.length} currently loaded books. Load more search results to include additional matches.`
                    : ""}
                  scopeNoun="view"
                  includeCopyBibliography={true}
                  onSuccess={announceShortlistChecklist}
                  onError={announceActionError}
                />
                {#if shortlistChecklistPartial}
                  <p data-shortlist-checklist-partial class="w-full text-xs text-surface-700-300">
                    Load all search results to print or copy the checklist.
                  </p>
                  <p data-shortlist-export-partial class="w-full text-xs text-surface-700-300">
                    Reference export covers the {shortlistBooks.length} currently loaded books. Load more search results to include additional matches.
                  </p>
                {/if}
                {#if shortlistBooks.length > 0}
                  <div
                    role="group"
                    aria-label="Checklist options"
                    data-shortlist-checklist-options
                    class="flex w-full flex-wrap items-center gap-x-4 gap-y-1.5 pt-0.5 text-xs text-surface-700-300"
                  >
                    <label class="inline-flex min-h-10 cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        data-shortlist-checklist-exclude-owned
                        class="checkbox size-6"
                        bind:checked={shortlistChecklistExcludeOwned}
                      />
                      <span>Exclude owned books</span>
                    </label>
                    <label class="inline-flex min-h-10 cursor-pointer items-center gap-2">
                      <input
                        type="checkbox"
                        data-shortlist-checklist-include-notes
                        class="checkbox size-6"
                        bind:checked={shortlistChecklistIncludeNotes}
                      />
                      <span>Include personal notes</span>
                    </label>
                  </div>
                {/if}
                {#if shortlistChecklistAnnouncement}
                  <!-- Announced by the StatusRegion below; this copy is for sighted readers. -->
                  <p data-shortlist-checklist-status aria-hidden="true" class="w-full text-xs text-surface-700-300">
                    {shortlistChecklistAnnouncement}
                  </p>
                {/if}
              </section>
            </FilterSlot>
            <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                {@render searchBox()}
                {@render genreFilter()}
                {@render lengthFilter()}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Sort by"
                  srLabel="for shortlist"
                  bind:value={() => shortlistSort, (next) => setShortlistSort(next)}
                >
                  <option value="score">Best match</option>
                  <option value="release_asc">Soonest release</option>
                  <option value="custom">Custom order</option>
                  <option value="oldest_saved">Longest waiting</option>
                  <option value="newest_saved">Recently saved</option>
                  <option value="published_newest">Newest published</option>
                  <option value="published_oldest">Oldest published</option>
                  <option value="title">Title A–Z</option>
                  <option value="author">Author A–Z</option>
                  <option value="shortest">Shortest first</option>
                  <option value="longest">Longest first</option>
                  <option value="ddc">Dewey (DDC)</option>
                  <option value="lcc">Library of Congress (LCC)</option>
                  <option value="call_number">Call number</option>
                </LabeledSelect>
                <button
                  type="button"
                  data-shortlist-filter-menu
                  aria-expanded={shortlistFilterMenuOpen}
                  aria-controls={shortlistFilterMenuOpen ? "shortlist-filter-menu" : undefined}
                  class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${shortlistFilterMenuOpen ? "preset-tonal-primary" : "preset-tonal-surface"}`}
                  onclick={() => (shortlistFilterMenuOpen = !shortlistFilterMenuOpen)}
                >
                  <SlidersHorizontal size={15} aria-hidden="true" /> More filters
                  <ChevronDown
                    size={15}
                    aria-hidden="true"
                    class={`transition-transform motion-reduce:transition-none ${shortlistFilterMenuOpen ? "rotate-180" : ""}`}
                  />
                </button>
                {#if viewHasFilter}
                  <button
                    type="button"
                    data-shortlist-clear-filters
                    class="btn btn-sm btn-reflow min-h-11 shrink-0"
                    transition:fade={{ duration: motionDuration(150) }}
                    onclick={() => clearFiltersForView("saved")}
                  >
                    Clear filters
                  </button>
                {/if}
            </div>
            <FilterSlot show={shortlistFilterMenuOpen} id="shortlist-filter-menu">
              <div class="flex flex-col gap-4 rounded-container p-4 bg-surface-500/10">
                {#each SHORTLIST_FILTER_GROUPS as group (group.label)}
                  <div role="group" aria-label={`Show ${group.label.toLowerCase()} filters`}>
                    <p class="mb-2 text-xs font-medium text-surface-700-300">{group.label}</p>
                    <div class="flex flex-wrap gap-2">
                      {#each group.filters.filter(({ id }) => shortlistFilterAvailable(id)) as filter (filter.id)}
                        {const shown = $derived(shortlistFilterShown(filter.id))}
                        <button
                          type="button"
                          data-shortlist-filter-option={filter.id}
                          aria-pressed={shown}
                          class={`btn btn-sm btn-reflow min-h-11 ${shown ? "preset-tonal-primary" : "preset-tonal-surface"}`}
                          onclick={() => toggleShortlistFilter(filter.id)}
                        >
                          {#if shown}<Check size={14} aria-hidden="true" />{:else}<Plus size={14} aria-hidden="true" />{/if}
                          {filter.label}
                        </button>
                      {/each}
                    </div>
                  </div>
                {/each}
              </div>
            </FilterSlot>
            <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end empty:hidden">
              <FilterSlot show={shortlistFilterShown("exclude_genre")}>
                {@render excludeGenreFilter()}
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("tags")}>
                <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass={`select mt-1 min-h-11 w-full ${savedSelectedTags.length > 0 ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Tag"
                  srLabel="to include for shortlist"
                  disabled={savedAvailableIncludeTags.length === 0 || savedSelectedTags.length >= MAX_PERSONAL_TAGS}
                  bind:value={() => savedIncludeTagSelectValue(), (next) => addSavedIncludedTag(next)}
                >
                  <option value="">{savedAvailableIncludeTags.length === 0 ? "All tags included" : savedSelectedTags.length >= MAX_PERSONAL_TAGS ? "Tag limit reached" : "Include a tag…"}</option>
                  {#each savedAvailableIncludeTags as tag (tag)}<option value={tag}>{tag}</option>{/each}
                </LabeledSelect>
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass={`select mt-1 min-h-11 w-full ${savedExcludedTags.length > 0 ? "preset-tonal-error ring-1 ring-error-500/60" : "preset-tonal-surface"}`}
                  label="Exclude tag"
                  srLabel="from shortlist"
                  disabled={savedAvailableExcludeTags.length === 0 || savedExcludedTags.length >= MAX_PERSONAL_TAGS}
                  bind:value={() => savedExcludeTagSelectValue(), (next) => addSavedExcludedTag(next)}
                >
                  <option value="">{savedAvailableExcludeTags.length === 0 ? "All tags excluded" : savedExcludedTags.length >= MAX_PERSONAL_TAGS ? "Exclusion limit reached" : "Exclude a tag…"}</option>
                  {#each savedAvailableExcludeTags as tag (tag)}<option value={tag}>{tag}</option>{/each}
                </LabeledSelect>
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("year")}>
                {@render yearFilter()}
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("series")}>
                {@render seriesFilter()}
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("author")}>
                {@render authorFilter()}
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("release")}>
                <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                {@render releaseFilter()}
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("awards")}>
                <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                {@render awardFilters()}
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("origin")}>
                <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                {@render originFilters()}
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("waiting")}>
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass={`select mt-1 min-h-11 w-full ${savedAgeBucket ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Time on shortlist"
                  srLabel="filter"
                  data-shortlist-waiting-filter
                  bind:value={savedAgeBucket}
                >
                  <option value="">Any time</option>
                  {#each SHORTLIST_AGE_BUCKET_DEFINITIONS as bucket (bucket.key)}
                    <option value={bucket.key}>{bucket.label}</option>
                  {/each}
                </LabeledSelect>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("finish")}>
                <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                  <LabeledSelect
                    class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                    selectClass={`select mt-1 min-h-11 w-full ${savedTimeBudget ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                    label="Time to finish"
                    srLabel="for shortlist"
                    data-shortlist-finish-filter
                    bind:value={savedTimeBudget}
                  >
                    <option value="">Any length of time</option>
                    {#each SHORTLIST_TIME_BUDGET_DEFINITIONS as bucket (bucket.key)}
                      <option value={bucket.key}>{bucket.label}</option>
                    {/each}
                  </LabeledSelect>
                  <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-32">
                    <span>Your pages per hour</span>
                    <input
                      type="number"
                      inputmode="numeric"
                      min={MIN_PAGES_PER_HOUR}
                      max={MAX_PAGES_PER_HOUR}
                      step="1"
                      data-shortlist-pages-per-hour
                      value={readingSpeedPreferences.pagesPerHour}
                      onchange={(event) => {
                        const input = event.currentTarget;
                        if (input.value) {
                          updateReadingSpeedPreferences({ pagesPerHour: input.valueAsNumber });
                        }
                        input.value = String(readingSpeedPreferences.pagesPerHour);
                      }}
                      class="input mt-1 min-h-11 w-full preset-tonal-surface"
                    />
                  </label>
                  <LabeledSelect
                    class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-32"
                    label="Your audio speed"
                    srLabel="for finish times"
                    data-shortlist-audio-speed
                    bind:value={() => String(readingSpeedPreferences.audioPlaybackSpeed), (next) => updateReadingSpeedPreferences({ audioPlaybackSpeed: Number(next) })}
                  >
                    {#each audioSpeedOptions as speed (speed)}
                      <option value={String(speed)}>{formatPlaybackSpeed(speed)}</option>
                    {/each}
                  </LabeledSelect>
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("format")}>
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass={`select mt-1 min-h-11 w-full ${savedBookFormat ? "preset-tonal-primary ring-1 ring-primary-500/60" : "preset-tonal-surface"}`}
                  label="Format"
                  srLabel="for shortlist"
                  bind:value={() => savedBookFormat, (next) => setSavedBookFormat(next)}
                >
                  <option value="">Any format</option>
                  {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                    <option value={opt.value}>{opt.label}</option>
                  {/each}
                </LabeledSelect>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("availability")}>
                <div role="group" aria-label="Filter shortlist by availability" class="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-shortlist-owned-only
                  aria-pressed={savedOwnedOnly}
                  class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${
                    savedOwnedOnly
                      ? "preset-tonal-primary"
                      : "preset-tonal-surface"
                  }`}
                  onclick={() => setSavedOwnedOnly(!savedOwnedOnly)}
                >
                  Owned only
                </button>
                <button
                  type="button"
                  data-shortlist-on-loan-only
                  aria-pressed={savedOnLoanOnly}
                  class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${
                    savedOnLoanOnly
                      ? "border-warning-500/60 preset-tonal-warning"
                      : "preset-tonal-surface"
                  }`}
                  onclick={() => setSavedOnLoanOnly(!savedOnLoanOnly)}
                >
                  On loan / Due soon
                </button>
                <button
                  type="button"
                  data-shortlist-on-hold-only
                  aria-pressed={savedOnHoldOnly}
                  class={`btn btn-sm btn-reflow min-h-11 shrink-0 ${
                    savedOnHoldOnly
                      ? "preset-tonal-primary"
                      : "preset-tonal-surface"
                  }`}
                  onclick={() => setSavedOnHoldOnly(!savedOnHoldOnly)}
                >
                  On hold
                </button>
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("challenge")}>
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-60">
                  <span>Reading challenge</span>
                  <select
                    data-shortlist-challenge-filter
                    aria-label="Filter shortlist by reading challenge"
                    value={savedChallengeFilter}
                    onchange={(event) => setSavedChallengeFilter(event.currentTarget.value)}
                    class={`select mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      savedChallengeFilter
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  >
                    <option value="">All shortlist books</option>
                    <option value="any">In any active challenge</option>
                    <option value="none">Not in a challenge</option>
                    {#each activeReadingChallenges as challenge (challenge.id)}
                      <option value={String(challenge.id)}>
                        {challenge.title}{#if challenge.year} ({challenge.year}){/if}
                      </option>
                    {/each}
                    {#if savedChallengeFilterMissingId}
                      <option value={savedChallengeFilter}>
                        Challenge #{savedChallengeFilter} (inactive)
                      </option>
                    {/if}
                  </select>
                </label>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("shelf")}>
                <div class="flex flex-col gap-3 sm:flex-row sm:flex-wrap sm:items-end">
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Shelf location</span>
                  <input
                    type="search"
                    data-shortlist-shelf-filter
                    list="shortlist-shelf-locations"
                    aria-label="Filter shortlist by shelf location"
                    placeholder="Shelf location…"
                    value={
                      savedShelfLocationFilter === SHELF_FILTER_UNASSIGNED
                        ? ""
                        : savedShelfLocationFilter
                    }
                    oninput={(event) => {
                      savedShelfLocationFilter = event.currentTarget.value;
                      savedShelfLocationFilterMode = "substring";
                    }}
                    class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      savedShelfLocationFilter.trim()
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  />
                </label>
                <button
                  type="button"
                  data-shortlist-shelf-browser-toggle
                  aria-expanded={shortlistShelfBrowserOpen}
                  class={`btn btn-sm btn-reflow min-h-11 gap-1.5 ${
                    savedShelfLocationFilter.trim() || shortlistShelfBrowserOpen
                      ? "preset-tonal-primary ring-1 ring-primary-500/50"
                      : "preset-tonal-surface"
                  }`}
                  onclick={() => {
                    shortlistShelfBrowserOpen = !shortlistShelfBrowserOpen;
                  }}
                >
                  <BookOpen size={14} aria-hidden="true" />
                  <span class="max-w-[14rem] truncate tabular-nums">
                    {#if savedShelfLocationFilter === SHELF_FILTER_UNASSIGNED}
                      Unassigned ({shortlistShelfBranchCount})
                    {:else if savedShelfLocationFilter.trim()}
                      {savedShelfLocationFilter.trim()} ({shortlistShelfBranchCount})
                    {:else}
                      Browse shelves
                    {/if}
                  </span>
                  {#if shortlistShelfBrowserOpen}
                    <ChevronUp size={14} aria-hidden="true" />
                  {:else}
                    <ChevronDown size={14} aria-hidden="true" />
                  {/if}
                </button>
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Verification</span>
                  <select
                    data-shortlist-inventory-filter
                    aria-label="Filter shortlist by shelf verification status"
                    bind:value={savedInventoryStatusFilter}
                    class={`select mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      savedInventoryStatusFilter !== "all"
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  >
                    <option value="all">Any status</option>
                    <option value="unverified">Unverified</option>
                    <option value="present">Verified present</option>
                    <option value="missing">Marked missing</option>
                  </select>
                </label>
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Condition</span>
                  <select
                    data-shortlist-condition-filter
                    aria-label="Filter shortlist by copy condition"
                    bind:value={savedCopyConditionFilter}
                    class={`select mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      savedCopyConditionFilter
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  >
                    <option value="">Any condition</option>
                    {#each COPY_CONDITION_VALUES as condition (condition)}
                      <option value={condition}>{COPY_CONDITION_LABELS[condition]}</option>
                    {/each}
                  </select>
                </label>
                {#if shortlistShelfBrowserOpen}
                  <div class="w-full">
                    <ShelfPathBrowser
                      scope="shortlist"
                      shelfLocations={shortlistAllShelfValues}
                      activePath={savedShelfLocationFilter}
                      activeMode={savedShelfLocationFilterMode}
                      {profileHeaders}
                      onSelectPath={handleShortlistShelfSelect}
                      onRenamed={handleShortlistShelfRenamed}
                    />
                  </div>
                {/if}
                {#if shortlistShelfAuditSummary}
                  <div
                    data-shortlist-shelf-audit-summary
                    class="flex w-full flex-wrap items-center gap-2 rounded-container bg-surface-500/10 px-3 py-1.5 text-xs text-surface-700-300"
                  >
                    <span class="font-semibold text-surface-900-100">
                      Shelf audit ({savedShelfLocationFilter.trim()}):
                    </span>
                    <span class="font-medium text-success-700-300">
                      {shortlistShelfAuditSummary.present} verified
                    </span>
                    <span aria-hidden="true">·</span>
                    <span>{shortlistShelfAuditSummary.unverified} unverified</span>
                    <span aria-hidden="true">·</span>
                    <span class="font-medium text-warning-700-300">
                      {shortlistShelfAuditSummary.missing} missing
                    </span>
                    <span class="opacity-75">
                      ({shortlistShelfAuditSummary.total} total)
                    </span>
                  </div>
                {/if}
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("acquired")}>
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Acquired from</span>
                  <input
                    type="search"
                    data-shortlist-acquisition-source-filter
                    list="shortlist-acquisition-sources"
                    aria-label="Filter shortlist by acquisition source"
                    placeholder="Acquired from…"
                    bind:value={savedAcquisitionSourceFilter}
                    class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      savedAcquisitionSourceFilter.trim()
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  />
                </label>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("recommended")}>
                <label class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44">
                  <span>Recommended by</span>
                  <input
                    type="search"
                    data-shortlist-recommended-by-filter
                    list="shortlist-recommenders"
                    aria-label="Filter shortlist by recommender"
                    placeholder="Recommended by…"
                    bind:value={savedRecommendedByFilter}
                    class={`input mt-1 min-h-11 w-full rounded-lg px-2.5 py-1 text-xs ${
                      savedRecommendedByFilter.trim()
                        ? "ring-1 ring-primary-500/60 preset-tonal-primary"
                        : "preset-tonal-surface"
                    }`}
                  />
                </label>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("setting")} class="w-full">
                <div class="flex flex-wrap items-center gap-3">
                {@render settingFilters()}
                </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("pace")} class="w-full">
                  <div
                    role="group"
                    aria-label="Filter shortlist by pace"
                    data-shortlist-pace-filters
                    class="flex flex-wrap items-center gap-1.5"
                  >
                    <span class="text-xs font-medium text-surface-800-200">Pace:</span>
                    {#each PACE_OPTIONS as opt (opt.value)}
                      <button
                        type="button"
                        data-shortlist-pace-pill={opt.value}
                        aria-pressed={savedPace === opt.value}
                        class={`btn btn-xs btn-reflow min-h-9 ${
                          savedPace === opt.value
                            ? "border-secondary-500/70 preset-filled-secondary-500"
                            : "preset-tonal-surface"
                        }`}
                        onclick={() => toggleSavedPace(opt.value)}
                      >
                        {opt.label}
                      </button>
                    {/each}
                  </div>
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("moods")} class="w-full">
                  <div
                    role="group"
                    aria-label="Filter shortlist by mood"
                    data-shortlist-mood-filters
                    class="flex flex-wrap items-center gap-1.5"
                  >
                    <span class="text-xs font-medium text-surface-800-200">Moods:</span>
                    {#each MOOD_OPTIONS as opt (opt.value)}
                      {const active = $derived(savedMoods.includes(opt.value))}
                      <button
                        type="button"
                        data-shortlist-mood-pill={opt.value}
                        aria-pressed={active}
                        class={`btn btn-xs btn-reflow min-h-9 ${
                          active
                            ? "border-secondary-500/70 preset-filled-secondary-500"
                            : "preset-tonal-surface"
                        }`}
                        onclick={() => toggleSavedMood(opt.value)}
                      >
                        {opt.label}
                      </button>
                    {/each}
                  </div>
              </FilterSlot>
              <FilterSlot
                show={shortlistFilterShown("pace") || shortlistFilterShown("moods")}
                class="w-full"
              >
                {@render moodStrictnessSlider(
                  "shortlist-mood-strictness",
                  savedMoodStrictness,
                  setSavedMoodStrictness,
                  "shortlist",
                )}
              </FilterSlot>
              <FilterSlot show={shortlistFilterShown("missing")} class="w-full">
                <div data-shortlist-metadata-audit class="flex flex-col gap-2 text-xs text-surface-700-300">
                  <p>
                    <span class="font-medium">Missing details:</span>
                    <span class="tabular-nums" data-shortlist-metadata-audit-summary>
                          {#if shortlistCompletenessSummary.hasAnyMissing}
                            {shortlistCompletenessSummary.incompleteCount} of {shortlistCompletenessSummary.totalBooks} {shortlistCompletenessSummary.totalBooks === 1 ? "book" : "books"} missing details
                          {:else}
                            All {shortlistCompletenessSummary.totalBooks} {shortlistCompletenessSummary.totalBooks === 1 ? "book" : "books"} complete
                          {/if}
                    </span>
                  </p>
                      <div
                        id="shortlist-missing-metadata-filters"
                        role="group"
                        aria-label="Filter shortlist by missing metadata"
                        data-shortlist-missing-filters
                        class="flex flex-wrap items-center gap-1.5"
                      >
                        <button
                          type="button"
                          data-shortlist-missing-pill="any"
                          aria-pressed={savedMissingMetadata === "any"}
                          class={`btn btn-xs btn-reflow min-h-9 tabular-nums ${
                            savedMissingMetadata === "any"
                              ? "border-secondary-500/70 preset-filled-secondary-500"
                              : "preset-tonal-surface"
                          }`}
                          onclick={() => {
                            savedMissingMetadata =
                              savedMissingMetadata === "any" ? "" : "any";
                          }}
                        >
                          Any missing ({shortlistCompletenessSummary.incompleteCount})
                        </button>
                        {#each MISSING_METADATA_FIELD_OPTIONS as opt (opt.field)}
                          {const active = $derived(savedMissingMetadata === opt.field)}
                          {const count = $derived(shortlistCompletenessSummary.counts[opt.field])}
                          <button
                            type="button"
                            data-shortlist-missing-pill={opt.field}
                            aria-pressed={active}
                            class={`btn btn-xs btn-reflow min-h-9 tabular-nums ${
                              active
                                ? "border-secondary-500/70 preset-filled-secondary-500"
                                : "preset-tonal-surface"
                            }`}
                            onclick={() => {
                              savedMissingMetadata = active ? "" : opt.field;
                            }}
                          >
                            {opt.label} ({count})
                          </button>
                        {/each}
                      </div>
                </div>
              </FilterSlot>
            </div>
                {@render originSuggestions()}
                <datalist id="shortlist-shelf-locations">
                  {#each shortlistShelfLocations as location (location)}
                    <option value={location}></option>
                  {/each}
                </datalist>
                <datalist id="shortlist-acquisition-sources">
                  {#each shortlistAcquisitionSources as source (source)}
                    <option value={source}></option>
                  {/each}
                </datalist>
                <datalist id="shortlist-recommenders">
                  {#each shortlistRecommenders as recommender (recommender)}
                    <option value={recommender}></option>
                  {/each}
                </datalist>
          </div>
        {/snippet}
        {#snippet savedViews()}
          {#if (view === "discover" && !digestVisible) || view === "saved"}
            <SavedViewsBar
              view={view === "saved" ? "saved" : "discover"}
              profileId={data.user?.profile_id}
              allPresets={savedFilterPresets}
              currentFilters={currentPresetFiltersForView(view === "saved" ? "saved" : "discover")}
              fallbackSourceId={view === "discover" ? (discoverSourceNotice?.source_id ?? null) : null}
              saveBlockedReason={view === "discover" && hasActiveDiscoverSimilar
                ? "Clear the similarity filter before saving this view — saved views do not store similar-book filters yet."
                : ""}
              {isPending}
              {setPending}
              onApply={applySavedFilterPreset}
            />
          {/if}
        {/snippet}
        <section class={`mb-8 flex min-w-0 flex-col gap-5 px-1 sm:px-0 ${view === "discover" ? "sm:flex-row sm:items-center sm:justify-between" : "xl:flex-row xl:items-end xl:justify-between"}`}>
          <h1
            tabindex="-1"
            data-view-heading
            class="text-reflow text-4xl font-semibold leading-[1.05] tracking-tight text-surface-950-50 sm:text-6xl"
          >{view === "discover" ? "Find your next favorite." : view === "saved" ? "Your shortlist." : view === "decisions" && decisionFilter === "read" ? "Your reading history." : "Past decisions."}</h1>
          {#if view === "discover"}
            <button
              type="button"
              class="btn btn-sm focus-ring min-h-10 shrink-0 self-start rounded-full sm:self-center {viewHasFilter ? 'preset-tonal-primary' : 'preset-tonal-surface'}"
              aria-expanded={discoverPanelOpen}
              aria-controls="discover-filters"
              onclick={() => discoverPanel.set(discoverPanelOpen ? 0 : 1, { duration: motionDuration(200) })}
            >
              <Search size={15} />
              Search &amp; filters{viewHasFilter ? " · Active" : ""}
              <ChevronDown size={15} class={discoverPanelOpen ? "rotate-180" : ""} />
            </button>
          {:else if view === "saved"}
            {@render shortlistActions()}
          {:else}
            {@render searchControls()}
          {/if}
          <InlineAlert message={upcomingCalendarExportError} class="mt-3" />
        </section>
        {#if view === "discover"}
          <div
            id="discover-filters"
            inert={!discoverPanelOpen}
            style:display={discoverPanel.current > 0 ? "grid" : "none"}
            style:grid-template-rows={discoverPanel.current + "fr"}
            style:opacity={discoverPanel.current}
          >
            <div class={["min-h-0 min-w-0", { "overflow-hidden": discoverPanel.current < 1 }]}>
              <div class="mb-5 rounded-container p-4 sm:p-5 bg-surface-50-950/60">
                {@render searchControls()}
              </div>
              {@render savedViews()}
            </div>
          </div>
        {:else if view === "saved"}
          {@render shortlistFilters()}
        {/if}
        {#if view === "saved" && (savedSelectedTags.length > 0 || savedExcludedTags.length > 0)}
          <section
            aria-label="Active tag filters"
            data-shortlist-active-tag-bar
            class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-container bg-surface-50-950/60 px-4 py-2 text-sm text-surface-800-200"
          >
            <div class="flex min-w-0 flex-wrap items-center gap-2">
              <p class="shrink-0 text-xs font-medium text-surface-800-200">
                Showing {shortlistBooks.length} {shortlistBooks.length === 1 ? "book" : "books"}
              </p>
              {#each savedSelectedTags as includedTag (includedTag)}
                <button
                  type="button"
                  data-shortlist-included-tag-chip={includedTag}
                  aria-label={`Remove included tag ${includedTag}`}
                  class="focus-ring inline-flex min-h-11 items-center gap-1.5 rounded-full preset-tonal-primary px-3.5 py-1.5 text-xs font-medium transition-opacity hover:opacity-85"
                  onclick={() => removeSavedIncludedTag(includedTag)}
                >
                  <span class="text-reflow">{includedTag}</span>
                  <X size={14} aria-hidden="true" />
                </button>
              {/each}
              {#each savedExcludedTags as excludedTag (excludedTag)}
                <button
                  type="button"
                  data-shortlist-excluded-tag-chip={excludedTag}
                  aria-label={`Remove excluded tag ${excludedTag}`}
                  class="focus-ring inline-flex min-h-11 items-center gap-1.5 rounded-full preset-tonal-error px-3.5 py-1.5 text-xs font-medium transition-opacity hover:opacity-85"
                  onclick={() => removeSavedExcludedTag(excludedTag)}
                >
                  <span class="text-reflow">-{excludedTag}</span>
                  <X size={14} aria-hidden="true" />
                </button>
              {/each}
            </div>
            <button
              type="button"
              data-clear-shortlist-tag
              class="focus-ring inline-flex min-h-11 shrink-0 items-center px-2 text-xs font-medium text-primary-700-300 hover:underline"
              onclick={clearSavedTagFilters}
            >{savedSelectedTags.length + savedExcludedTags.length > 1 ? "Clear tags" : "Clear tag"}</button>
          </section>
        {/if}
        {#if view === "saved"}
          <datalist id="shortlist-tag-suggestions">
            {#each candidateTagSuggestions as suggestion (suggestion)}
              <option value={suggestion}></option>
            {/each}
          </datalist>
          {#if shortlistBulkUndoBanner}
            <div
              data-shortlist-bulk-undo-banner
              role="group"
              aria-label="Shortlist bulk edit undo notification"
              class="mb-4 flex flex-wrap items-center justify-between gap-3 rounded-container preset-tonal-success px-4 py-3 text-sm"
            >
              <p class="min-w-0 flex-1 text-surface-950-50">{shortlistBulkUndoBanner.message}</p>
              <div class="flex shrink-0 items-center gap-2">
                <button
                  type="button"
                  data-shortlist-bulk-undo-btn
                  class="btn btn-sm min-h-9 preset-tonal-primary"
                  disabled={shortlistBulkUndoPending}
                  aria-busy={shortlistBulkUndoPending}
                  onclick={() => void undoShortlistBulkAction()}
                >
                  {#if shortlistBulkUndoPending}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} aria-hidden="true" />{/if}
                  Undo
                </button>
                <button
                  type="button"
                  data-shortlist-bulk-undo-dismiss
                  class="btn btn-icon btn-sm min-h-8 min-w-8 preset-tonal-surface"
                  aria-label="Dismiss shortlist undo notification"
                  onclick={dismissShortlistBulkUndoBanner}
                >
                  <X size={15} aria-hidden="true" />
                </button>
              </div>
            </div>
          {/if}
          {#if shortlistSelectMode}
            <section
              bind:this={shortlistBulkBarEl}
              data-shortlist-bulk-bar
              aria-label="Shortlist bulk actions"
              class="mb-5 flex flex-col gap-3 rounded-container preset-tonal-secondary p-4"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex flex-wrap items-center gap-2">
                  <span
                    class="badge preset-filled-secondary-500 tabular-nums"
                    data-shortlist-selected-count
                  >
                    {selectedShortlistCount} selected
                  </span>
                  <button
                    bind:this={shortlistBulkSelectAllButtonEl}
                    type="button"
                    data-shortlist-select-all
                    class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                    disabled={shortlistBulkPending || shortlistBooks.length === 0}
                    onclick={() => selectVisibleShortlistBooks(shortlistBooks)}
                  >
                    Select all visible
                  </button>
                  {#if selectedShortlistCount > 0}
                    <button
                      bind:this={shortlistBulkClearButtonEl}
                      type="button"
                      data-shortlist-clear-selection
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                      disabled={shortlistBulkPending}
                      onclick={() => clearShortlistSelection()}
                    >
                      Clear selection
                    </button>
                  {/if}
                </div>
                <button
                  bind:this={shortlistBulkDoneButtonEl}
                  type="button"
                  data-shortlist-select-done
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                  disabled={shortlistBulkPending}
                  onclick={() => exitShortlistSelectMode({ restoreFocus: true })}
                >
                  Done
                </button>
              </div>
              <div class="flex flex-wrap items-end gap-2.5">
                <form
                  class="flex min-w-[16rem] flex-1 flex-wrap items-end gap-2 sm:flex-nowrap"
                  onsubmit={(event) => {
                    event.preventDefault();
                    submitShortlistBulkAddTags();
                  }}
                >
                  <label class="block min-w-0 flex-1 text-xs font-medium text-surface-800-200">
                    <span>Add tags (comma-separated)</span>
                    <input
                      type="text"
                      data-shortlist-bulk-add-input
                      list="shortlist-tag-suggestions"
                      class="input mt-1 min-h-10 w-full preset-tonal-surface"
                      placeholder="e.g. priority, book club"
                      bind:value={shortlistBulkTagInput}
                      disabled={shortlistBulkPending}
                    />
                  </label>
                  <button
                    type="submit"
                    data-shortlist-bulk-add-btn
                    class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-filled-primary-500"
                    disabled={shortlistBulkPending || selectedShortlistCount === 0}
                    aria-busy={shortlistBulkPending}
                  >
                    {#if shortlistBulkPending}<RefreshCw size={14} class="animate-spin" />{:else}<Tag size={14} aria-hidden="true" />{/if}
                    Add tags
                  </button>
                </form>
                {#if selectedShortlistTags.length > 0}
                  <div class="flex flex-wrap items-end gap-2">
                    <label class="block min-w-[10rem] text-xs font-medium text-surface-800-200">
                      <span>Remove tag</span>
                      <select
                        data-shortlist-bulk-remove-select
                        class="select mt-1 min-h-10 w-full preset-tonal-surface"
                        bind:value={shortlistBulkRemoveTag}
                        disabled={shortlistBulkPending}
                      >
                        <option value="">Choose tag…</option>
                        {#each selectedShortlistTags as tag (tag)}
                          <option value={tag}>{tag}</option>
                        {/each}
                      </select>
                    </label>
                    <button
                      type="button"
                      data-shortlist-bulk-remove-tag-btn
                      class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                      disabled={shortlistBulkPending || !shortlistBulkRemoveTag}
                      onclick={submitShortlistBulkRemoveTag}
                    >
                      Remove tag
                    </button>
                  </div>
                {/if}
                <div class="flex flex-wrap items-end gap-2">
                  <label class="block min-w-[9.5rem] text-xs font-medium text-surface-800-200">
                    <span>Book format</span>
                    <select
                      data-shortlist-bulk-format-select
                      class="select mt-1 min-h-10 w-full preset-tonal-surface"
                      bind:value={shortlistBulkFormatValue}
                      disabled={shortlistBulkPending}
                    >
                      <option value="">Choose format…</option>
                      {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                        <option value={opt.value}>{opt.label}</option>
                      {/each}
                      <option value="__clear__">Clear format</option>
                    </select>
                  </label>
                  <button
                    type="button"
                    data-shortlist-bulk-format-btn
                    class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                    disabled={shortlistBulkPending || selectedShortlistCount === 0 || !shortlistBulkFormatValue}
                    onclick={submitShortlistBulkFormat}
                  >
                    Set format
                  </button>
                </div>
                <form
                  data-shortlist-bulk-shelf-form
                  class="basis-full space-y-1.5 border-t border-surface-200-800/70 pt-2.5"
                  onsubmit={(event) => {
                    event.preventDefault();
                    submitShortlistBulkShelfLocation();
                  }}
                >
                  <div class="flex flex-wrap items-end gap-2">
                    <label class="block min-w-[16rem] flex-1 text-xs font-medium text-surface-800-200">
                      <span>Move to shelf</span>
                      <input
                        type="text"
                        data-shortlist-bulk-shelf-input
                        list="shortlist-shelf-locations"
                        maxlength={MAX_SHELF_LOCATION_LENGTH}
                        class="input mt-1 min-h-10 w-full preset-tonal-surface"
                        placeholder="Living Room > Bookcase B > Shelf 1"
                        bind:value={shortlistBulkShelfLocation}
                        disabled={shortlistBulkPending}
                      />
                    </label>
                    <button
                      type="submit"
                      data-shortlist-bulk-shelf-btn
                      class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-filled-primary-500"
                      disabled={shortlistBulkPending || selectedShortlistCount === 0}
                      aria-busy={shortlistBulkPending}
                    >
                      Apply move
                    </button>
                    <button
                      type="button"
                      data-shortlist-bulk-shelf-clear-btn
                      class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                      disabled={shortlistBulkPending || selectedShortlistCount === 0}
                      onclick={submitShortlistBulkClearShelfLocation}
                    >
                      Clear shelf
                    </button>
                  </div>
                  {#if shortlistBulkShelfQuickChips.length > 0}
                    <div class="flex flex-wrap items-center gap-1.5">
                      <span class="text-[11px] text-surface-700-300">Quick pick:</span>
                      {#each shortlistBulkShelfQuickChips as chip (chip)}
                        <button
                          type="button"
                          data-shortlist-bulk-shelf-chip={chip}
                          class="badge preset-tonal-surface cursor-pointer text-[11px] hover:preset-tonal-primary"
                          disabled={shortlistBulkPending}
                          onclick={() => {
                            shortlistBulkShelfLocation = chip;
                          }}
                        >
                          {chip}
                        </button>
                      {/each}
                    </div>
                  {/if}
                </form>
                {#if manualCustomLists.length > 0}
                  <div class="flex flex-wrap items-end gap-2">
                    <label class="block min-w-[11rem] text-xs font-medium text-surface-800-200">
                      <span>Add to personal list</span>
                      <select
                        data-shortlist-bulk-list-select
                        class="select mt-1 min-h-10 w-full preset-tonal-surface"
                        bind:value={shortlistBulkListId}
                        disabled={shortlistBulkPending}
                      >
                        <option value="">Choose list…</option>
                        {#each manualCustomLists as list (list.id)}
                          <option value={String(list.id)}>{list.name}</option>
                        {/each}
                      </select>
                    </label>
                    <button
                      type="button"
                      data-shortlist-bulk-list-btn
                      class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                      disabled={shortlistBulkPending || selectedShortlistCount === 0 || !shortlistBulkListId}
                      onclick={submitShortlistBulkAddToList}
                    >
                      <ListOrdered size={14} aria-hidden="true" /> Add to list
                    </button>
                  </div>
                {/if}
                <div class="flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    data-shortlist-bulk-owned-btn
                    class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                    disabled={shortlistBulkPending || selectedShortlistCount === 0}
                    aria-busy={shortlistBulkPending}
                    onclick={() => void applyShortlistBulkEdit({ owned: true })}
                  >
                    Mark owned
                  </button>
                  <button
                    type="button"
                    data-shortlist-bulk-unowned-btn
                    class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
                    disabled={shortlistBulkPending || selectedShortlistCount === 0}
                    aria-busy={shortlistBulkPending}
                    onclick={() => void applyShortlistBulkEdit({ owned: false })}
                  >
                    Not owned
                  </button>
                </div>
                <div class="flex flex-wrap items-end gap-2">
                  <label class="block min-w-[8.5rem] text-xs font-medium text-surface-800-200">
                    <span>Snooze for</span>
                    <select
                      data-shortlist-bulk-snooze-select
                      class="select mt-1 min-h-10 w-full preset-tonal-surface"
                      value={String(shortlistBulkSnoozeMonths)}
                      disabled={shortlistBulkPending}
                      onchange={(event) => {
                        shortlistBulkSnoozeTouched = true;
                        shortlistBulkSnoozeMonths = normalizeSnoozeMonths(
                          Number(event.currentTarget.value),
                        );
                      }}
                    >
                      {#each SNOOZE_MONTHS_CHOICES as months (months)}
                        <option value={String(months)}>{snoozeLengthLabel(months)}</option>
                      {/each}
                    </select>
                  </label>
                  <button
                    type="button"
                    data-shortlist-bulk-snooze-btn
                    class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-warning"
                    disabled={shortlistBulkPending || selectedShortlistCount === 0}
                    aria-busy={shortlistBulkPending}
                    onclick={() => void applyShortlistBulkFeedback("maybe_later")}
                  >
                    <AlarmClock size={14} aria-hidden="true" /> Snooze
                  </button>
                  <button
                    type="button"
                    data-shortlist-bulk-remove-btn
                    class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-error"
                    disabled={shortlistBulkPending || selectedShortlistCount === 0}
                    aria-busy={shortlistBulkPending}
                    onclick={() => void applyShortlistBulkFeedback("restore")}
                  >
                    Remove
                  </button>
                </div>
              </div>
              {#if shortlistBulkError}
                <p class="text-xs font-medium text-error-700-300" role="alert" data-shortlist-bulk-error>
                  {shortlistBulkError}
                </p>
              {/if}
            </section>
          {/if}
          {#if shortlistChecklistItems.length > 0}
            <PrintableChecklistSheet
              active={shortlistChecklistPrintActive}
              source="shortlist"
              heading="Bookward Shortlist Checklist"
              filterSummary={shortlistChecklistFilterSummary}
              items={shortlistChecklistItems}
              includeNotes={shortlistChecklistIncludeNotes}
            />
          {/if}
        {/if}
        {#if viewSupportsGenreExclusion && viewIncludedGenres.length > 0}
          <section
            aria-label="Included genres"
            data-included-genres-bar
            class="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-container bg-surface-500/10 px-4 py-2"
          >
            <div class="flex min-w-0 flex-wrap items-center gap-2">
              <span class="text-xs font-medium text-surface-700-300">Genres (matching all):</span>
              {#each viewIncludedGenres as includedGenre (includedGenre)}
                <button
                  type="button"
                  data-included-genre-chip={includedGenre}
                  aria-label={`Remove genre ${genreLabel(includedGenre)}`}
                  class="focus-ring inline-flex min-h-11 items-center gap-1.5 rounded-full preset-tonal-primary px-3.5 py-1.5 text-xs font-medium transition-opacity hover:opacity-85"
                  onclick={() => removeGenreForView(view, includedGenre)}
                >
                  <span class="text-reflow">{genreLabel(includedGenre)}</span>
                  <X size={14} aria-hidden="true" />
                </button>
              {/each}
            </div>
            <button
              type="button"
              data-clear-included-genres
              class="focus-ring inline-flex min-h-11 shrink-0 items-center px-2 text-xs font-medium text-surface-700-300 underline decoration-surface-500/50 underline-offset-4 hover:text-surface-950-50"
              onclick={() => clearGenresForView(view)}
            >
              Clear genres
            </button>
          </section>
        {/if}
        {#if viewSupportsGenreExclusion && viewExcludedGenres.length > 0}
          <section
            aria-label="Excluded genres"
            data-excluded-genres-bar
            class="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-container bg-surface-500/10 px-4 py-2"
          >
            <div class="flex min-w-0 flex-wrap items-center gap-2">
              <span class="text-xs font-medium text-surface-700-300">Excluding:</span>
              {#each viewExcludedGenres as excludedGenre (excludedGenre)}
                <button
                  type="button"
                  data-excluded-genre-chip={excludedGenre}
                  aria-label={`Remove excluded genre ${genreLabel(excludedGenre)}`}
                  class="focus-ring inline-flex min-h-11 items-center gap-1.5 rounded-full preset-tonal-error px-3.5 py-1.5 text-xs font-medium transition-opacity hover:opacity-85"
                  onclick={() => removeExcludedGenreForView(view, excludedGenre)}
                >
                  <span class="text-reflow">{genreLabel(excludedGenre)}</span>
                  <X size={14} aria-hidden="true" />
                </button>
              {/each}
            </div>
            <button
              type="button"
              data-clear-excluded-genres
              class="focus-ring inline-flex min-h-11 shrink-0 items-center px-2 text-xs font-medium text-surface-700-300 underline decoration-surface-500/50 underline-offset-4 hover:text-surface-950-50"
              onclick={() => clearExcludedGenresForView(view)}
            >
              Clear exclusions
            </button>
          </section>
        {/if}
        {#if viewSupportsYearFilter && (viewHasYearFilter || viewPublicationYearRange.error)}
          <div
            data-year-filter-helper
            class="mb-6 flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-sm sm:px-0"
          >
            {#if viewPublicationYearRange.error}
              <p class="text-error-700-300">{viewPublicationYearRange.error}</p>
            {:else}
              <p class="text-surface-700-300">{viewYearSummaryText}</p>
            {/if}
            <button
              type="button"
              data-clear-year-filter
              class="focus-ring inline-flex min-h-11 shrink-0 items-center px-1 text-sm font-medium text-primary-700-300 underline decoration-primary-500/50 underline-offset-4 hover:text-primary-900-100"
              onclick={() => clearPublicationYearsForView(view)}
            >
              Clear years
            </button>
          </div>
        {/if}
        {const activeMutedDiscoverGenre = $derived(view === "discover" && !digestVisible
          ? (discoverGenres.find((genre) => isGenreMuted(genre, mutedGenreKeys)) ?? "")
          : "")}
        {#if activeMutedDiscoverGenre}
          {const activeMutedGenreKey = $derived(canonicalGenreKey(activeMutedDiscoverGenre))}
          {const activeMutedGenreEntry = $derived((workspaceProfile.muted_genres ?? []).find((entry) => entry.key === activeMutedGenreKey))}
          <InlineAlert
            tone="warning"
            class="mb-6 flex flex-wrap items-center justify-between gap-3"
          >
            <p class="min-w-0 flex-1 leading-6" data-muted-genre-filter-notice>
              <strong>{activeMutedGenreEntry?.name ?? activeMutedDiscoverGenre}</strong> is currently muted in Settings, so matching Discover books are hidden.
            </p>
            <div class="flex shrink-0 flex-wrap items-center gap-2">
              <form
                method="POST"
                action="?/unmuteGenre"
                {@attach enhance(setPending(
                  `unmute-genre-notice-${activeMutedGenreKey}`,
                  optimisticUnmuteGenre(activeMutedGenreKey),
                ))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="key" value={activeMutedGenreKey} />
                <input type="hidden" name="name" value={activeMutedGenreEntry?.name ?? activeMutedDiscoverGenre} />
                <button
                  type="submit"
                  data-unmute-genre-notice
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-primary"
                  aria-busy={isPending(`unmute-genre-notice-${activeMutedGenreKey}`)}
                  disabled={isPending(`unmute-genre-notice-${activeMutedGenreKey}`)}
                >
                  {#if isPending(`unmute-genre-notice-${activeMutedGenreKey}`)}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <RotateCcwClock size={14} aria-hidden="true" />
                  {/if}
                  Unmute genre
                </button>
              </form>
              <button
                type="button"
                class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                onclick={goToMutedGenresSettings}
              >
                Manage in Settings
              </button>
            </div>
          </InlineAlert>
        {/if}
        {#if view === "discover" && !digestVisible && discoverSourceNotice}
          <InlineAlert
            tone="warning"
            class="mb-6 flex flex-wrap items-center justify-between gap-3"
          >
            <p class="min-w-0 flex-1 leading-6">
              {#if discoverSourceNotice.reason === "paused"}
                <strong>{discoverSourceNotice.label || "That source"}</strong> is currently paused, so Bookward is showing books from all active sources instead.
              {:else}
                That source is no longer available, so Bookward is showing books from all active sources instead.
              {/if}
            </p>
            <div class="flex shrink-0 flex-wrap items-center gap-2">
              {#if discoverSourceNotice.reason === "paused"}
                <button
                  type="button"
                  data-source-notice-manage
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                  onclick={() => {
                    discoverSourceNotice = null;
                    go("sources");
                  }}
                >
                  <Compass size={14} aria-hidden="true" /> Manage sources
                </button>
              {/if}
              <button
                type="button"
                data-source-notice-dismiss
                class="btn btn-icon btn-sm min-h-9 min-w-9 preset-tonal-surface"
                aria-label="Dismiss source notice"
                onclick={() => {
                  discoverSourceNotice = null;
                }}
              >
                <X size={15} aria-hidden="true" />
              </button>
            </div>
          </InlineAlert>
        {/if}
        {#if view === "discover" && !digestVisible && activeDiscoverSource}
          <div
            data-active-source-strip
            class="mb-6 flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-sm text-surface-700-300 sm:px-0"
          >
            <span>
              Showing books from <strong class="font-medium text-surface-950-50">{activeDiscoverSource.label}</strong>
            </span>
            <button
              type="button"
              data-clear-source-filter
              class="focus-ring inline-flex min-h-8 items-center font-medium text-primary-700-300 underline decoration-primary-500/50 underline-offset-4 hover:text-primary-800-200"
              onclick={() => selectDiscoverSource(null)}
            >
              Clear source
            </button>
          </div>
        {/if}
        {#if view === "discover" && !digestVisible && hasActiveDiscoverSimilar}
          {const similarTitle = $derived(discoverSimilarAnchor?.title?.trim() || "")}
          {const isListAnchor = $derived(
            similarToList !== null || discoverSimilarAnchor?.entity_type === "list",
          )}
          {const listSeedCount =
            $derived(isListAnchor && typeof discoverSimilarAnchor?.seed_count === "number"
              ? discoverSimilarAnchor.seed_count
              : null)}
          {const listTotalSeedCount =
            $derived(isListAnchor && typeof discoverSimilarAnchor?.total_seed_count === "number"
              ? discoverSimilarAnchor.total_seed_count
              : null)}
          <div
            data-active-similar-strip
            class="mb-6 flex flex-col gap-2.5 px-1 text-sm text-surface-700-300 sm:px-0"
          >
            {#if isListAnchor}
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span>
                  {#if similarTitle}
                    Similar to list <strong class="font-medium text-surface-950-50">{similarTitle}</strong>{#if listSeedCount !== null && listTotalSeedCount !== null && listSeedCount > 0}{#if listSeedCount < listTotalSeedCount}{" "}({listSeedCount} of {listTotalSeedCount} books matched){:else}{" "}({listSeedCount} {listSeedCount === 1 ? "book" : "books"}){/if}{/if}
                  {:else}
                    Similar to this personal list
                  {/if}
                </span>
                <button
                  type="button"
                  data-clear-similar-filter
                  class="focus-ring inline-flex min-h-8 items-center font-medium text-primary-700-300 underline decoration-primary-500/50 underline-offset-4 hover:text-primary-800-200"
                  onclick={() => selectDiscoverSimilar(null)}
                >
                  Clear similar filter
                </button>
              </div>
            {:else}
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-xs font-semibold uppercase tracking-wide text-surface-600-400">
                  Like
                </span>
                {#each activePositiveSimilarSeeds as seed (`pos-${seed.entityType}-${seed.entityId}`)}
                  <span
                    data-similar-chip="positive"
                    data-similar-entity={`${seed.entityType}:${seed.entityId}`}
                    class="inline-flex min-h-8 max-w-full items-center gap-1.5 rounded-full border border-primary-500/30 bg-primary-500/10 py-1 pl-3 pr-1.5 text-xs font-medium text-surface-950-50"
                  >
                    <span class="truncate max-w-[16rem] sm:max-w-[20rem]">
                      {seed.title}{#if seed.author && activePositiveSimilarSeeds.length === 1 && activeNegativeSimilarSeeds.length === 0}{" "}by {seed.author}{/if}
                    </span>
                    <button
                      type="button"
                      data-remove-similar-chip
                      class="focus-ring inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-surface-600-400 hover:bg-primary-500/20 hover:text-surface-950-50"
                      aria-label={`Remove ${seed.title} from Like seeds`}
                      onclick={() =>
                        removeDiscoverSimilarSeed("positive", seed.entityType, seed.entityId)}
                    >
                      <X size={13} aria-hidden="true" />
                    </button>
                  </span>
                {/each}
                {#if activeNegativeSimilarSeeds.length > 0}
                  <span class="ml-1 text-xs font-semibold uppercase tracking-wide text-surface-600-400">
                    Less like
                  </span>
                  {#each activeNegativeSimilarSeeds as seed (`neg-${seed.entityType}-${seed.entityId}`)}
                    <span
                      data-similar-chip="negative"
                      data-similar-entity={`${seed.entityType}:${seed.entityId}`}
                      class="inline-flex min-h-8 max-w-full items-center gap-1.5 rounded-full border border-error-500/35 bg-error-500/10 py-1 pl-3 pr-1.5 text-xs font-medium text-surface-950-50"
                    >
                      <span class="truncate max-w-[16rem] sm:max-w-[20rem]">{seed.title}</span>
                      <button
                        type="button"
                        data-remove-similar-chip
                        class="focus-ring inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-surface-600-400 hover:bg-error-500/20 hover:text-surface-950-50"
                        aria-label={`Remove ${seed.title} from Less like seeds`}
                        onclick={() =>
                          removeDiscoverSimilarSeed("negative", seed.entityType, seed.entityId)}
                      >
                        <X size={13} aria-hidden="true" />
                      </button>
                    </span>
                  {/each}
                {/if}
                {#if canAddPositiveSimilarSeed || canAddNegativeSimilarSeed}
                  <button
                    type="button"
                    data-similar-add-toggle
                    aria-expanded={similarAddPickerOpen}
                    class="focus-ring inline-flex min-h-8 items-center gap-1 rounded-full border border-surface-300-700 bg-surface-100-900 px-3 py-1 text-xs font-medium text-surface-900-100 hover:bg-surface-200-800"
                    onclick={() => toggleSimilarAddPicker()}
                  >
                    <Plus size={13} aria-hidden="true" />
                    Add book
                  </button>
                {/if}
                <button
                  type="button"
                  data-clear-similar-filter
                  class="focus-ring inline-flex min-h-8 items-center font-medium text-primary-700-300 underline decoration-primary-500/50 underline-offset-4 hover:text-primary-800-200"
                  onclick={() => selectDiscoverSimilar(null)}
                >
                  Clear similar filter
                </button>
              </div>
              {#if similarAddPickerOpen}
                <div
                  data-similar-add-picker
                  class="flex flex-col gap-2 rounded-xl border border-surface-200-800 bg-surface-50-950 p-3 shadow-xs"
                >
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="flex flex-wrap items-center gap-1.5">
                      {#if canAddPositiveSimilarSeed}
                        <button
                          type="button"
                          data-similar-add-mode="positive"
                          aria-pressed={similarAddMode === "positive"}
                          class={`focus-ring inline-flex min-h-8 items-center gap-1 rounded-full px-3 py-1 text-xs font-medium ${similarAddMode === "positive" ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
                          onclick={() => {
                            similarAddMode = "positive";
                          }}
                        >
                          <Plus size={12} aria-hidden="true" />
                          Like ({activePositiveSimilarSeeds.length}/{MAX_POSITIVE_SIMILAR_SEEDS})
                        </button>
                      {/if}
                      {#if canAddNegativeSimilarSeed}
                        <button
                          type="button"
                          data-similar-add-mode="negative"
                          aria-pressed={similarAddMode === "negative"}
                          class={`focus-ring inline-flex min-h-8 items-center gap-1 rounded-full px-3 py-1 text-xs font-medium ${similarAddMode === "negative" ? "preset-filled-error-500" : "preset-tonal-surface"}`}
                          onclick={() => {
                            similarAddMode = "negative";
                          }}
                        >
                          <Minus size={12} aria-hidden="true" />
                          Less like ({activeNegativeSimilarSeeds.length}/{MAX_NEGATIVE_SIMILAR_SEEDS})
                        </button>
                      {/if}
                    </div>
                    <button
                      type="button"
                      class="focus-ring inline-flex min-h-8 items-center px-2 text-xs font-medium text-surface-600-400 hover:text-surface-950-50"
                      aria-label="Close add similarity book picker"
                      onclick={() => {
                        closeSimilarAddPicker();
                        void focusSimilarControls();
                      }}
                    >
                      Close
                    </button>
                  </div>
                  <div class="relative">
                    <input
                      type="search"
                      data-similar-add-input
                      aria-label="Search books to add to similarity blend"
                      placeholder={similarAddMode === "positive"
                        ? "Search read or catalog books to add to Like..."
                        : "Search read or catalog books to steer away from..."}
                      value={similarAddQuery}
                      oninput={(event) =>
                        updateSimilarAddQuery((event.currentTarget as HTMLInputElement).value)}
                      class="input w-full min-h-9 rounded-lg px-3 text-sm"
                    />
                  </div>
                  {#if similarAddSuggestions.length > 0}
                    <ul
                      data-similar-add-results
                      class="flex max-h-48 flex-col gap-1 overflow-y-auto"
                    >
                      {#each similarAddSuggestions as item (`suggest-${item.entityType}-${item.entityId}`)}
                        <li>
                          <button
                            type="button"
                            data-similar-add-option={`${item.entityType}:${item.entityId}`}
                            class="focus-ring-inset flex min-h-9 w-full items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs hover:bg-surface-200-800/70"
                            onclick={() =>
                              addDiscoverSimilarSeed(similarAddMode, {
                                entityType: item.entityType,
                                entityId: item.entityId,
                                title: item.title,
                                author: item.author,
                              })}
                          >
                            <span class="min-w-0 truncate">
                              <strong class="font-medium text-surface-950-50">{item.title}</strong>
                              {#if item.author}
                                <span class="text-surface-600-400">
                                  <span aria-hidden="true"> · </span>{item.author}
                                </span>
                              {/if}
                            </span>
                            <span class="shrink-0 rounded-full bg-surface-200-800 px-2 py-0.5 text-[11px] text-surface-700-300">
                              {item.sourceLabel}
                            </span>
                            <span class="sr-only">
                              {similarAddMode === "positive"
                                ? " (Add as Like seed)"
                                : " (Add as Less like seed)"}
                            </span>
                          </button>
                        </li>
                      {/each}
                    </ul>
                  {:else if similarAddHistoryLoading || similarAddRemoteLoading || !similarAddRemoteError}
                    <p class="px-1 text-xs text-surface-600-400">
                      {#if similarAddHistoryLoading}
                        Loading your reading history...
                      {:else if similarAddRemoteLoading}
                        Searching books...
                      {:else if similarAddQuery.trim()}
                        No matching books found.
                      {:else}
                        Type a title or author to search your library and catalog.
                      {/if}
                    </p>
                  {/if}
                  {#if similarAddRemoteError}
                    <div
                      data-similar-add-remote-error
                      class="flex flex-wrap items-center justify-between gap-2"
                    >
                      <InlineAlert
                        size="sm"
                        message={similarAddRemoteError}
                        class="min-w-0 flex-1"
                      />
                      <button
                        type="button"
                        data-similar-add-remote-retry
                        class="btn btn-sm btn-reflow focus-ring min-h-8 shrink-0 preset-tonal-secondary"
                        onclick={(event) => {
                          if (similarAddRemoteLoading) {
                            event.preventDefault();
                            return;
                          }
                          retrySimilarAddRemoteSearch();
                        }}
                        aria-disabled={similarAddRemoteLoading}
                        aria-busy={similarAddRemoteLoading}
                      >
                        <RefreshCw
                          size={14}
                          class={similarAddRemoteLoading ? "animate-spin" : ""}
                          aria-hidden="true"
                        /><span>Retry search</span>
                      </button>
                    </div>
                  {/if}
                  {#if similarAddHistoryError}
                    <div
                      data-similar-add-history-error
                      class="flex flex-wrap items-center justify-between gap-2"
                    >
                      <InlineAlert
                        size="sm"
                        message={similarAddHistoryError}
                        class="min-w-0 flex-1"
                      />
                      <button
                        type="button"
                        data-similar-add-history-retry
                        class="btn btn-sm btn-reflow focus-ring min-h-8 shrink-0 preset-tonal-secondary"
                        onclick={(event) => {
                          if (similarAddHistoryLoading) {
                            event.preventDefault();
                            return;
                          }
                          retrySimilarAddHistory();
                        }}
                        aria-disabled={similarAddHistoryLoading}
                        aria-busy={similarAddHistoryLoading}
                      >
                        <RefreshCw
                          size={14}
                          class={similarAddHistoryLoading ? "animate-spin" : ""}
                          aria-hidden="true"
                        /><span>Retry history</span>
                      </button>
                    </div>
                  {/if}
                </div>
              {/if}
            {/if}
          </div>
        {/if}
        {#if activeSemanticMeta && semanticSearchNotice}
          <div
            data-semantic-search-notice
            class="mb-6 flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-sm text-surface-700-300 sm:px-0"
          >
            <span>{semanticSearchNotice}</span>
            {#if activeSemanticMeta.reason === "unsupported_backend"}
              <button
                type="button"
                data-semantic-settings-link
                class="focus-ring inline-flex min-h-8 items-center font-medium text-primary-700-300 underline decoration-primary-500/50 underline-offset-4 hover:text-primary-800-200"
                onclick={goToEmbeddingSettings}
              >
                Open Settings
              </button>
            {/if}
            {#if activeSemanticMeta.status === "fallback"}
              <button
                type="button"
                data-semantic-switch-literal
                class="focus-ring inline-flex min-h-8 items-center font-medium text-primary-700-300 underline decoration-primary-500/50 underline-offset-4 hover:text-primary-800-200"
                onclick={() => setSearchModeForView(view, "literal")}
              >
                Switch to literal search
              </button>
            {/if}
          </div>
        {/if}
        {#if (view === "discover" || view === "saved") && !digestVisible && viewAuthorFamiliarity === "followed_authors"}
          <div
            data-followed-authors-strip
            class="mb-6 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-1 text-sm text-surface-700-300 sm:px-0"
          >
            <span>
              {#if followedAuthors.length > 0}
                Showing <strong class="font-medium text-surface-950-50">{viewVisibleBooks.length} {viewReleaseStatus === "upcoming" ? (viewVisibleBooks.length === 1 ? "upcoming release" : "upcoming releases") : (viewVisibleBooks.length === 1 ? "book" : "books")}</strong> from <strong class="font-medium text-surface-950-50">{followedAuthors.length} {followedAuthors.length === 1 ? "followed author" : "followed authors"}</strong>
              {:else}
                You have not followed any authors yet.
              {/if}
            </span>
            <button
              type="button"
              data-manage-followed-authors
              class="focus-ring inline-flex min-h-8 items-center font-medium text-primary-700-300 underline decoration-primary-500/50 underline-offset-4 hover:text-primary-800-200"
              onclick={goToFollowedAuthorsSettings}
            >
              Manage followed authors in Settings
            </button>
          </div>
        {/if}
        {#if view === "decisions"}
          <section class="mb-6" aria-label="History filters">
            <ToggleButtonGroup
              ariaLabel="Filter history"
              class="flex flex-wrap gap-2"
              value={decisionFilter}
              options={[
                { value: "all", label: "All" },
                { value: "waiting", label: "Waiting" },
                { value: "rejected", label: "Passed" },
                { value: "dnf", label: "Did not finish" },
                { value: "read", label: `Read (${workspaceReadCount})` },
              ]}
              onSelect={(next) => selectDecisionFilter(next)}
            />
            {#if decisionFilter === "waiting"}
              <p class="mt-2.5 text-xs leading-5 text-surface-700-300">
                <strong>Waiting</strong> holds books snoozed until a future return date and shortlisted books in started series waiting to finish. Expired return dates resurface automatically in Discover or your Shortlist.
              </p>
            {:else if decisionFilter === "dnf"}
              <div class="mt-3 flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  data-dnf-revisit-filter
                  aria-pressed={dnfRevisitLaterOnly}
                  class={`btn btn-sm min-h-9 ${dnfRevisitLaterOnly ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                  onclick={() => (dnfRevisitLaterOnly = !dnfRevisitLaterOnly)}
                >
                  Revisit later
                </button>
                <p class="text-xs leading-5 text-surface-700-300">
                  {#if dnfRevisitLaterOnly}
                    Showing paused or neutral Did not finish books saved without affecting your taste profile.
                  {:else}
                    Did not finish books stay hidden from Discover and weekly digests without counting as Read.
                  {/if}
                </p>
              </div>
            {/if}
          </section>
        {/if}
        {#if view !== "decisions" || decisionFilter !== "read"}
        {#if view === "discover" && digestVisible}
          <section
            bind:this={digestReviewSectionEl}
            in:fade={{ duration: motionDuration(260) }}
            class="mb-6 flex flex-col gap-4 preset-tonal-secondary p-4 sm:flex-row sm:items-center sm:justify-between rounded-container"
            aria-label="Digest review"
          >
            <div class="flex items-start gap-3">
              <span class="grid size-10 shrink-0 place-items-center preset-filled-secondary-500"><Bell size={18} /></span>
              <div>
                <p class="font-semibold text-surface-950-50">Your weekly picks are ready</p>
                <p class="mt-1 text-sm leading-6 text-surface-700-300">Select the books you want to keep, then add them to your shortlist in one step.</p>
              </div>
            </div>
            <div class="flex flex-wrap gap-2 sm:shrink-0">
              <button bind:this={digestSelectAllButtonEl} type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => selectVisibleDigestBooks(viewVisibleBooks)}>Select all visible</button>
              {#if selectedDigestCount > 0}
                <form method="POST" action="?/shortlistBulk" {@attach enhance(setPendingDigestBulk())}>
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  {#each selectedDigestEntries as entry (entry.id)}<input type="hidden" name="ids" value={entry.id} />{#if entry.runId}<input type="hidden" name="run_ids" value={`${entry.id}:${entry.runId}`} />{/if}{/each}
                  <button type="submit" class="btn btn-sm btn-reflow min-h-10 preset-filled-secondary-500" aria-disabled={isPending("shortlist-bulk")} aria-busy={isPending("shortlist-bulk")}>
                    {#if isPending("shortlist-bulk")}<RefreshCw size={15} class="animate-spin" />{:else}<Bookmark size={15} />{/if} Add {selectedDigestCount} to shortlist
                  </button>
                </form>
                <button bind:this={digestClearButtonEl} type="button" class="btn btn-sm min-h-10 preset-tonal-surface" onclick={() => clearDigestSelection()}>Clear</button>
              {/if}
              <button bind:this={digestViewAllButtonEl} type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface" onclick={exitDigestMode}>View all</button>
            </div>
          </section>
        {/if}
        {#if viewInitialLoading && viewVisibleBooks.length > 0}
          <p
            aria-hidden="true"
            class="mb-3 flex items-center gap-2 text-xs font-medium text-surface-700-300"
          >
            <RefreshCw size={13} class="animate-spin" />
            <span>{view === "decisions" ? "Updating past decisions…" : "Updating recommendations…"}</span>
          </p>
        {/if}
        {#if librarrChunkError && librarrChunkErrorBook && librarrConnected && !viewVisibleBooks.some((candidate) => candidate.id === librarrChunkErrorBook?.id)}
          <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
            <InlineAlert message={librarrChunkError} />
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
              onclick={retryLibrarrSearch}
            >
              <RefreshCw size={14} /> Try again
            </button>
          </div>
        {/if}
        {#if markReadChunkError && markReadChunkErrorRequest && !viewVisibleBooks.some((candidate) => candidate.id === markReadChunkErrorRequest?.book.id)}
          <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
            <InlineAlert message={markReadChunkError} />
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
              onclick={retryMarkRead}
            >
              <RefreshCw size={14} /> Try again
            </button>
          </div>
        {/if}
        {#if authorModalChunkError && authorModalChunkErrorTarget}
          <div class="mb-4 flex flex-wrap items-center justify-between gap-2" data-author-modal-chunk-error>
            <InlineAlert message={authorModalChunkError} />
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
              onclick={retryAuthorBacklistModal}
            >
              <RefreshCw size={14} aria-hidden="true" /> Try again
            </button>
          </div>
        {/if}
        {#if view === "saved" && spotlightBook}
          {const spotlightRelease = $derived(formatRelease(spotlightBook.published_on, spotlightBook.published_kind))}
          {const spotlightIsUpcoming = $derived(isBookUpcomingRelease(spotlightBook.published_on, spotlightBook.published_kind, undefined, spotlightBook.first_publication_year))}
          {const spotlightPageCount = $derived(typeof spotlightBook.page_count === "number" && spotlightBook.page_count > 0 ? `${spotlightBook.page_count} pages` : null)}
          {const spotlightWait = $derived(formatSavedWaitTime(spotlightBook.saved_at))}
          {const spotlightSynopsis = $derived((spotlightBook.synopsis ?? "").trim())}
          <section
            aria-label="Spotlight pick"
            data-shortlist-spotlight
            in:fade={{ duration: motionDuration(220) }}
            class="mb-6 rounded-container preset-tonal-primary p-4 shadow-sm sm:p-5"
          >
            <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
              <span class="inline-flex items-center gap-1.5 text-xs font-semibold text-primary-700-300">
                <Sparkles size={14} aria-hidden="true" />
                Picked from {shortlistBooks.length} {savedGenres.length > 0 ? `${savedGenres.map((item) => genreLabel(item)).join(" + ")} ` : ""}{shortlistBooks.length === 1 ? "book" : "books"}{savedSearch.trim() ? " matching your search" : ""}
              </span>
              <button
                type="button"
                data-spotlight-dismiss
                class="btn btn-sm min-h-9 preset-tonal-surface"
                onclick={dismissSpotlightPick}
              >
                <X size={14} aria-hidden="true" /> Dismiss
              </button>
            </div>
            <div class="flex flex-col items-start gap-4 sm:flex-row">
              <div class="relative aspect-[2/3] w-24 shrink-0 overflow-hidden rounded-base bg-surface-500/10">
                {#if spotlightBook.cover_url}
                  <img
                    class="h-full w-full object-cover"
                    src={spotlightBook.cover_url}
                    alt=""
                    width="96"
                    height="144"
                    onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)}
                  />
                {:else}
                  <div class="grid h-full w-full place-items-center text-surface-700-300">
                    <BookOpen size={24} aria-hidden="true" />
                  </div>
                {/if}
              </div>
              <div class="min-w-0 flex-1 space-y-2">
                <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
                  <h2
                    bind:this={spotlightHeadingEl}
                    tabindex="-1"
                    class="text-reflow text-xl font-semibold tracking-tight text-surface-950-50 sm:text-2xl"
                  >{spotlightBook.title}</h2>
                  {#if spotlightBook.author}
                    <span class="text-reflow text-sm text-surface-700-300 sm:text-base">{spotlightBook.author}</span>
                  {/if}
                </div>
                <div class="flex flex-wrap items-center gap-2 text-xs font-medium text-surface-700-300">
                  {#if spotlightIsUpcoming}<span class="badge badge-sm preset-tonal-primary" data-upcoming-badge>Upcoming</span>{/if}
                  {#if spotlightRelease || spotlightPageCount}<span class="inline-flex items-center gap-1.5">{#if spotlightRelease}<span>{spotlightRelease}</span>{/if}{#if spotlightRelease && spotlightPageCount}<span aria-hidden="true">•</span>{/if}{#if spotlightPageCount}<span data-page-count>{spotlightPageCount}</span>{/if}</span>{/if}
                  {#each spotlightBook.genres.slice(0, 3) as genre (genre)}
                    <span class="badge badge-sm preset-tonal-surface">{genre}</span>
                  {/each}
                  {#if spotlightWait}
                    <span data-spotlight-wait>{spotlightWait}</span>
                  {/if}
                </div>
                {#if spotlightSynopsis}
                  <p class="line-clamp-2 max-w-3xl text-sm leading-6 text-surface-800-200">
                    {spotlightSynopsis}
                  </p>
                {/if}
                <div class="flex flex-wrap items-center gap-2 pt-1">
                  <button
                    type="button"
                    data-spotlight-reroll
                    class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                    disabled={shortlistBooks.length <= 1}
                    onclick={() => pickNextShortlistBook(false)}
                  >
                    <Shuffle size={14} aria-hidden="true" /> Pick another
                  </button>
                  <button
                    type="button"
                    data-spotlight-jump
                    class="btn btn-sm btn-reflow min-h-10 preset-tonal-primary"
                    onclick={() => jumpToSpotlightCard(spotlightBook.id)}
                  >
                    Jump to card
                  </button>
                  <button
                    type="button"
                    data-spotlight-mark-read
                    class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                    aria-label={`Mark Read: ${spotlightBook.title} by ${spotlightBook.author}`}
                    aria-busy={markReadChunkLoadingBookId === spotlightBook.id || undefined}
                    onclick={() => openMarkRead(spotlightBook)}
                  >
                    {#if markReadChunkLoadingBookId === spotlightBook.id}<RefreshCw size={15} class="animate-spin" />{:else}<Check size={15} />{/if} Mark Read
                  </button>
                  {#if librarrConnected}
                    <button
                      type="button"
                      data-spotlight-librarr
                      class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                      aria-label={`Find: ${spotlightBook.title} by ${spotlightBook.author}`}
                      aria-busy={librarrChunkLoadingBookId === spotlightBook.id || undefined}
                      onclick={() => openLibrarrSearch(spotlightBook)}
                    >
                      {#if librarrChunkLoadingBookId === spotlightBook.id}<RefreshCw size={15} class="animate-spin" />{:else}<Search size={15} />{/if} Find
                    </button>
                  {/if}
                  <ExternalLookupControl
                    book={spotlightBook}
                    templates={externalLinkTemplates}
                    controlId={`spotlight-${spotlightBook.id}`}
                    onManageLinks={goToExternalLinksSettings}
                  />
                </div>
              </div>
            </div>
          </section>
        {/if}
        {const showReleaseMonthGroups =
          $derived((view === "discover" &&
            !digestVisible &&
            discoverReleaseStatus === "upcoming" &&
            discoverSort === "release_asc") ||
          (view === "saved" &&
            savedReleaseStatus === "upcoming" &&
            shortlistSort === "release_asc"))}
        {const releaseMonthGroups = $derived(showReleaseMonthGroups
          ? groupBooksByReleaseMonth(viewVisibleBooks)
          : [])}
        {const releaseMonthHeaderByBookId = $derived(showReleaseMonthGroups
          ? new Map(
              releaseMonthGroups.map((group, groupIndex) => [
                group.books[0]?.id,
                {
                  key: group.key,
                  label: group.label,
                  count: group.books.length,
                  groupIndex,
                },
              ]),
            )
          : null)}
        <section
          data-release-month-groups={showReleaseMonthGroups ? "" : undefined}
          class={`grid min-w-0 gap-3 sm:gap-4 lg:grid-cols-2`}
          aria-busy={viewUnhydratedLoading || (viewInitialLoading && viewVisibleBooks.length === 0) || undefined}
        >
          {#each viewVisibleBooks as book, index (book.id)}
            {const groupHeader = $derived(releaseMonthHeaderByBookId?.get(book.id))}
            {const releaseLabel = $derived(formatRelease(book.published_on, book.published_kind))}
            {const isUpcomingRelease = $derived(isBookUpcomingRelease(book.published_on, book.published_kind, undefined, book.first_publication_year))}
            {const pageCountLabel = $derived((view === "discover" || view === "saved") && typeof book.page_count === "number" && book.page_count > 0 ? `${book.page_count} pages` : null)}
            {const savedWaitLabel = $derived(view === "saved" ? formatSavedWaitTime(book.saved_at) : null)}
            {const decisionLabel = $derived(book.series_held || book.status === "maybe_later" ? "Waiting" : book.status === "rejected" ? "Passed" : book.status === "dnf" ? "Did not finish" : "Read")}
            {const decisionVariant = $derived(book.series_held || book.status === "maybe_later" || book.status === "dnf" ? "preset-tonal-warning" : book.status === "rejected" ? "preset-tonal-error" : "preset-tonal-success")}
            {const isPastDecision = $derived(book.status === "maybe_later" || book.status === "rejected" || book.status === "dnf")}
            {const isContrastCard = $derived(view === "discover" && !digestVisible && discoverSort === "contrast" && book.status === "recommended")}
            {const contrastChips = $derived(isContrastCard ? extractContrastChips(book.explanation) : [])}
            {const rationaleLabel = $derived(book.status === "rejected" ? "Why Bookward showed this" : book.status === "maybe_later" || book.status === "dnf" ? "Why Bookward suggested this" : isContrastCard ? "Why this stretches your taste" : "Why this might be for you")}
            {const synopsisText = $derived((book.synopsis ?? "").trim())}
            {const matchScore = $derived(Math.round(Number(book.score)))}
            {const isTopPick = $derived(view === "discover" && index === 0 && !digestVisible && discoverSort === "score" && !discoverRankedBySimilarity && viewVisibleBooks.length > 1 && book.status === "recommended")}
            {const topPickReasons = $derived(isTopPick ? ((book.explanation ?? []).length > 0 ? (book.explanation ?? []).slice(0, 3) : book.reason ? [book.reason] : []) : [])}
            <div
              animate:flip={{ duration: motionDuration(360) }}
              class={showReleaseMonthGroups
                ? "contents"
                : isTopPick
                  ? "min-w-0 lg:col-span-full"
                  : "min-w-0"}
            >
              {#if groupHeader}
                <div
                  data-release-month-group={groupHeader.key}
                  class={`col-span-full min-w-0 flex items-baseline justify-between gap-3 border-b border-surface-300-700/60 px-1 pb-2 sm:px-0 ${groupHeader.groupIndex > 0 ? "mt-4" : ""}`}
                >
                  <h2
                    id={`release-group-${groupHeader.key}`}
                    data-release-month-heading={groupHeader.key}
                    class="text-lg font-semibold tracking-tight text-surface-950-50 sm:text-xl"
                  >{groupHeader.label}</h2>
                  <span class="text-xs font-medium text-surface-700-300">
                    {groupHeader.count} {groupHeader.count === 1 ? "book" : "books"}
                  </span>
                </div>
              {/if}
                  <article
                    data-book-card={book.id}
                    {@attach fromAction(trackRecommendation, () => ({
                      candidateId: book.id,
                      runId: String(book.recommendation_run_id || "").trim(),
                      enabled: view === "discover" && book.status === "recommended",
                    }))}
                    out:fade={{ duration: motionDuration(160) }}
                    class={`relative isolate card group grid h-full min-w-0 grid-cols-1 bg-surface-50-950/60 shadow-lg shadow-primary-500/5 transition duration-300 hover:-translate-y-1 hover:shadow-2xl hover:shadow-primary-500/10 overflow-hidden ${isTopPick ? "sm:grid-cols-[min(15rem,40%)_minmax(0,1fr)] lg:grid-cols-[min(19rem,40%)_minmax(0,1fr)]" : "sm:grid-cols-[10rem_minmax(0,1fr)]"} ${highlightedShortlistCardId === book.id ? "ring-2 ring-primary-500 ring-offset-2" : ""}`}
                  >
                    {#if isTopPick && book.cover_url}
                      <!-- The cover's own colors, softened enough to keep text readable. -->
                      <div class="pointer-events-none absolute inset-0 -z-10 hidden overflow-hidden rounded-[inherit] sm:block" aria-hidden="true">
                        <img class="h-full w-full scale-125 object-cover blur-3xl saturate-150" src={book.cover_url} alt="" width="160" height="240" onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)} />
                        <div class="absolute inset-0 bg-surface-50-950/80"></div>
                      </div>
                    {/if}
                    <BookCoverTrigger
                      title={book.title}
                      score={book.score}
                      hasCover={Boolean(book.cover_url)}
                      expanded={detailsBookId === book.id}
                      class={isTopPick ? "sm:min-h-[22.5rem] sm:self-stretch lg:min-h-[28.5rem]" : "sm:min-h-60 sm:self-stretch"}
                      onclick={() => openBookDetails(book.id)}
                    >
                      {#if book.cover_url}<img
                          class="absolute inset-0 h-full w-full scale-105 object-cover opacity-75 blur-[2px] sm:scale-100 sm:opacity-100 sm:blur-none sm:transition sm:duration-500 sm:group-hover:scale-[1.05]"
                          src={book.cover_url}
                          alt=""
                          width="160"
                          height="240"
                          loading={index === 0 ? "eager" : "lazy"}
                          fetchpriority={!showReleaseMonthGroups && index === 0 && view === "discover" ? "high" : "auto"}
                          decoding={index === 0 ? "auto" : "async"}
                          onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)}
                        />{/if}
                    </BookCoverTrigger>
              {#snippet bookStatus()}
                  {#if view === "decisions"}<span class={`badge badge-sm ${decisionVariant}`}>{decisionLabel}</span>{/if}
                  {#if view === "decisions" && (book.series_held || ((book.status === "maybe_later" || book.status === "dnf") && book.defer_until))}
                    <span data-defer-badge={book.id} class="badge badge-sm preset-tonal-secondary">
                      {deferReasonSummary(book.defer_until, book.defer_reason, book.series_held)}
                    </span>
                    <span data-defer-return-badge={book.id} class="badge badge-sm preset-tonal-surface">
                      {book.series_held || book.defer_return_status === "saved" || book.defer_return_status === "imported"
                        ? "Returns to Shortlist"
                        : "Returns to Discover"}
                    </span>
                  {/if}
                  {#if view === "decisions" && book.status === "dnf"}
                    {const dnfReasonLabel = $derived(formatDnfReasonLabel(book.dnf_reason))}
                    {#if dnfReasonLabel}
                      <span
                        data-dnf-reason-pill={book.dnf_reason}
                        class={`badge badge-sm ${book.affects_taste === false ? "preset-tonal-secondary" : "preset-tonal-surface"}`}
                      >{dnfReasonLabel}</span>
                    {/if}
                    {#if book.affects_taste === false}
                      <span
                        data-dnf-neutral-pill
                        class="badge badge-sm preset-tonal-secondary"
                        title="Does not count as a negative recommendation signal"
                      >Revisit later</span>
                    {/if}
                  {/if}
                  {#if (view === "decisions" || view === "saved") && book.dnf_stopped_at}
                    <span
                      data-dnf-stopped-at-badge={book.id}
                      class="badge badge-sm preset-tonal-tertiary inline-flex max-w-full items-center gap-1"
                    >
                      <span class="truncate">Stopped at: {book.dnf_stopped_at}</span>
                      <button
                        type="button"
                        data-clear-dnf-stopped-at={book.id}
                        data-pending-trigger
                        class="focus-ring ml-0.5 inline-flex size-5 shrink-0 items-center justify-center rounded-full hover:bg-surface-500/20"
                        aria-label={`Clear stopping note for ${book.title}`}
                        title="Clear stopping note"
                        aria-disabled={pendingClearDnfStoppedAtIds.has(book.id) || undefined}
                        aria-busy={pendingClearDnfStoppedAtIds.has(book.id)}
                        onclick={() => void clearBookDnfStoppedAt(book)}
                      ><X size={12} aria-hidden="true" /></button>
                    </span>
                  {/if}
                  {#if view === "saved" && book.librarr_problem}<span class="badge badge-sm preset-tonal-warning" data-librarr-problem-badge>{librarrProblemLabel(book.librarr_problem)}</span>{:else if book.status === "imported"}<span class="badge badge-sm preset-tonal-success">Added to Librarr</span>{/if}
                  {#if isUpcomingRelease}<span class="badge badge-sm preset-tonal-primary" data-upcoming-badge>Upcoming</span>{/if}
                  {#if releaseLabel || pageCountLabel}<span class="inline-flex items-center gap-1.5">{#if releaseLabel}<span>{releaseLabel}</span>{/if}{#if releaseLabel && pageCountLabel}<span aria-hidden="true">•</span>{/if}{#if pageCountLabel}<span data-page-count>{pageCountLabel}</span>{/if}</span>{/if}
                  {#if book.series_continuation && book.series_context}<span
                      class="badge badge-sm preset-tonal-primary inline-flex max-w-full items-center gap-1"
                      data-series-continuity-badge
                    ><BookOpen size={13} aria-hidden="true" class="shrink-0" /><span class="truncate">{book.series_context}</span></span>{/if}
                  {#if book.known_author}<span
                      class="badge badge-sm preset-tonal-primary inline-flex max-w-full items-center gap-1"
                      data-known-author-badge
                    ><UserCheck size={13} aria-hidden="true" class="shrink-0" /><span>Read author</span></span>{/if}
              {/snippet}
              {#snippet bookBadges()}
                  {@render bookStatus()}
                  {#if book.series_label}{const seriesSearchTerm = $derived(book.series_name?.trim() || book.series_label)}<button
                      type="button"
                      class="badge badge-sm preset-tonal-secondary focus-ring min-h-8 max-w-full cursor-pointer whitespace-normal px-2.5 text-left transition-colors hover:preset-filled-secondary-500"
                      data-series-badge
                      aria-label={`Search books in ${seriesSearchTerm}`}
                      title={`Search for ${seriesSearchTerm}`}
                      onclick={() => leaveBookDetails(() => setSearchForView(view, seriesSearchTerm))}
                    >{book.series_label}</button>{/if}
                  {#each book.genres.slice(0, 2) as genre (genre)}{const genrePressed = $derived(viewSupportsGenreExclusion ? viewIncludedGenres.some((item) => item.trim().toLowerCase() === genre.trim().toLowerCase()) : viewGenre.trim().toLowerCase() === genre.trim().toLowerCase())}<ChipToggle pressed={genrePressed} label={genre} ariaLabel={`${genre} filter`} onToggle={(next) => leaveBookDetails(() => { if (viewSupportsGenreExclusion) { if (next) { addGenreForView(view, canonicalGenreForView(view, genre)); } else { removeGenreForView(view, genre); } } else { setGenreForView(view, next ? canonicalGenreForView(view, genre) : ""); } })} />{/each}
                  {#if savedWaitLabel && !(view === "saved" && shortlistSort === "custom")}<span data-saved-age class="text-xs text-surface-700-300" title={book.saved_at ?? undefined}>{savedWaitLabel}</span>{/if}
                  {#if typeof book.metadata_confidence === "number" && book.metadata_confidence < 0.65}<span class="badge badge-sm preset-tonal-warning" title="Sparse catalog details reduced this recommendation's score">Limited metadata</span>{/if}
                  {#if view === "discover" && !digestVisible && book.source_id != null && book.source_name && discoverSources.some((source) => source.id === book.source_id)}
                    {const sourcePressed = $derived(effectiveDiscoverSourceId === book.source_id)}
                    <ChipToggle
                      pressed={sourcePressed}
                      label={book.source_name}
                      ariaLabel={`${book.source_name} source filter`}
                      activeClass="preset-filled-secondary-500"
                      inactiveClass="preset-tonal-primary"
                      onToggle={(next) => leaveBookDetails(() => selectDiscoverSource(next ? book.source_id : null))}
                    />
                  {/if}
                  {#if book.source_url}<a
                      in:scale={{ duration: motionDuration(180) }}
                      class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface shrink-0"
                      href={book.source_url}
                      target="_blank"
                      rel="noreferrer"
                      onclick={() => recordBookEvent(book.id, "source_open")}
                      aria-label={`Open source for ${book.title}`}><ExternalLink size={13} /></a
                    >{/if}
              {/snippet}
              {#snippet bookAuthor()}
                  {#if book.author}
                    {const bookAuthorFollowed = $derived(isAuthorFollowed(book.author, followedAuthorKeys))}
                    <div class="flex min-w-0 flex-wrap items-center gap-2 text-base text-surface-700-300">
                      <button
                        type="button"
                        data-author-search
                        data-author-backlist-trigger
                        class="group focus-ring inline-flex min-h-8 max-w-full cursor-pointer items-center gap-1.5 rounded-sm text-left text-base text-surface-700-300 transition-colors hover:text-primary-700-300"
                        aria-label={`View backlist for ${book.author}`}
                        title={`View all books by ${book.author}`}
                        onclick={(event) => openAuthorBacklistModal(book.author, event.currentTarget)}
                      ><span class="text-reflow">{book.author}</span><BookOpen size={14} class="shrink-0 opacity-0 transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100" aria-hidden="true" /></button>
                      {#if bookAuthorFollowed}
                        <span
                          class="badge badge-sm preset-tonal-primary inline-flex items-center gap-1"
                          data-following-author-badge
                        ><Check size={12} aria-hidden="true" /><span>Following</span></span>
                      {/if}
                    </div>
                  {/if}
              {/snippet}
              {#snippet bookFacts()}
                  {#if book.narrator || book.translator}
                    <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300" data-book-contributor-credits={book.id}>
                      {#each [["narrator", "Narrated by", book.narrator], ["translator", "Translated by", book.translator]] as const as [role, label, credit] (role)}
                        {#each credit ? splitContributorCredit(credit) : [] as name (name)}
                          <button
                            type="button"
                            data-contributor-chip={role}
                            class="focus-ring inline-flex min-h-7 max-w-full cursor-pointer items-center gap-1 rounded-full border border-surface-300-700/60 bg-surface-500/10 px-2.5 py-0.5 text-left text-xs text-surface-800-200 transition-colors hover:border-primary-500/50 hover:text-primary-700-300"
                            aria-label={`View ${role} profile for ${name}`}
                            title={`View ${role} profile for ${name}`}
                            onclick={(event) => openContributorProfile(role, name, event.currentTarget)}
                          ><span class="text-reflow">{label} {name}</span></button>
                        {/each}
                      {/each}
                    </div>
                  {/if}
                  {#if book.original_language || book.country}
                    <div class="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-surface-700-300" data-book-world-origin={book.id}>
                      {#if book.original_language}<span>{book.original_language}</span>{/if}{#if book.original_language && book.country}<span aria-hidden="true"> · </span>{/if}{#if book.country}<span>{book.country}</span>{/if}
                    </div>
                  {/if}
                  {#if contrastChips.length > 0}
                    <div class="mt-2 flex flex-wrap items-center gap-1.5" data-contrast-reasons={book.id}>
                      {#each contrastChips as chip, chipIndex (`${book.id}-contrast-${chipIndex}-${chip}`)}
                        <span class="badge badge-sm preset-tonal-surface border border-surface-300-700/60 text-xs font-medium text-surface-800-200">{chip}</span>
                      {/each}
                    </div>
                  {/if}
                  {#if normalizeSettingFacets(book.setting_places).length > 0 || normalizeSettingFacets(book.setting_periods).length > 0}
                    {const bookSettingPlaces = $derived(normalizeSettingFacets(book.setting_places))}
                    {const bookSettingPeriods = $derived(normalizeSettingFacets(book.setting_periods))}
                    <div
                      class="mt-1.5 flex flex-wrap items-center gap-1"
                      data-book-setting-facets={book.id}
                    >
                      {#each bookSettingPlaces as place (place)}
                        {const placeActive =
                          $derived((view === "saved"
                            ? savedSettingPlace
                            : discoverSettingPlace
                          )
                            .trim()
                            .toLowerCase() === place.toLowerCase())}
                        {#if view === "discover" || view === "saved"}
                          <button
                            type="button"
                            data-book-setting-place-badge={book.id}
                            aria-pressed={placeActive}
                            title="Open Library narrative setting (read-only)"
                            class={`badge badge-sm border text-xs transition ${
                              placeActive
                                ? "border-secondary-500/70 preset-filled-secondary-500"
                                : "border-secondary-500/30 preset-tonal-secondary hover:border-secondary-500/60"
                            }`}
                            onclick={() => leaveBookDetails(() => toggleSettingPlaceForView(view, place))}
                          >
                            {place}
                          </button>
                        {:else}
                          <span
                            data-book-setting-place-badge={book.id}
                            title="Open Library narrative setting (read-only)"
                            class="badge badge-sm border border-secondary-500/30 preset-tonal-secondary text-xs"
                          >
                            {place}
                          </span>
                        {/if}
                      {/each}
                      {#each bookSettingPeriods as period (period)}
                        {const periodActive =
                          $derived((view === "saved"
                            ? savedSettingPeriod
                            : discoverSettingPeriod
                          )
                            .trim()
                            .toLowerCase() === period.toLowerCase())}
                        {#if view === "discover" || view === "saved"}
                          <button
                            type="button"
                            data-book-setting-period-badge={book.id}
                            aria-pressed={periodActive}
                            title="Open Library historical period (read-only)"
                            class={`badge badge-sm border text-xs transition ${
                              periodActive
                                ? "border-secondary-500/70 preset-filled-secondary-500"
                                : "border-tertiary-500/30 preset-tonal-tertiary hover:border-tertiary-500/60"
                            }`}
                            onclick={() => leaveBookDetails(() => toggleSettingPeriodForView(view, period))}
                          >
                            {period}
                          </button>
                        {:else}
                          <span
                            data-book-setting-period-badge={book.id}
                            title="Open Library historical period (read-only)"
                            class="badge badge-sm border border-tertiary-500/30 preset-tonal-tertiary text-xs"
                          >
                            {period}
                          </span>
                        {/if}
                      {/each}
                    </div>
                  {/if}
                  {@render bookMatchedMoodBadges()}
              {/snippet}
              {#snippet bookMatchedMoodBadges()}
                {#if view === "discover" || view === "saved"}
                  {const activeMoods = $derived(view === "saved" ? savedMoods : discoverMoods)}
                  {const activePace = $derived(view === "saved" ? savedPace : discoverPace)}
                  {const bookMoods = $derived(normalizeMoods(book.moods))}
                  {const bookPace = $derived(normalizePace(book.pace))}
                  {const matchedMoods = $derived(activeMoods.filter((m) => bookMoods.includes(m)))}
                  {const matchedPace = $derived(activePace !== "" && bookPace === activePace)}
                  {#if matchedMoods.length > 0 || matchedPace}
                    <div
                      class="mt-1.5 flex flex-wrap items-center gap-1"
                      data-matched-mood-badges={book.id}
                    >
                      {#each matchedMoods as mood (mood)}
                        <span
                          data-matched-mood-badge={mood}
                          class="badge badge-sm preset-filled-tertiary-500 text-xs font-medium"
                        >
                          {formatMoodLabel(mood)}
                        </span>
                      {/each}
                      {#if matchedPace && bookPace}
                        <span
                          data-matched-pace-badge={bookPace}
                          class="badge badge-sm preset-tonal-tertiary text-xs font-medium"
                        >
                          {formatPaceLabel(bookPace)} pace
                        </span>
                      {/if}
                    </div>
                  {/if}
                {/if}
              {/snippet}
              {#snippet bookWarnings()}
                {#if (view === "discover" || view === "saved")}
                  {const matchedWarnings = $derived(getBookMatchedContentWarnings(book))}
                  {const savedContentWarnings = $derived(normalizeContentWarningsNote(book.content_warnings))}
                  {#if matchedWarnings.length > 0 || savedContentWarnings}
                    <details
                      data-content-warning-badge={book.id}
                      class="group/cw rounded-container bg-warning-500/10 px-3 py-1.5 text-xs text-surface-900-100"
                    >
                      <summary
                        data-content-warning-toggle={book.id}
                        class="focus-ring flex min-h-8 cursor-pointer list-none items-center gap-2 font-medium text-warning-800-200"
                      >
                        <TriangleAlert size={14} class="shrink-0" aria-hidden="true" />
                        <span>Content note</span>
                        <ChevronDown
                          size={14}
                          class="ml-auto shrink-0 transition group-open/cw:rotate-180"
                          aria-hidden="true"
                        />
                      </summary>
                      <div
                        data-content-warning-details={book.id}
                        class="mt-2 space-y-2 border-t border-warning-500/25 pt-2 text-xs leading-5"
                      >
                        {#if matchedWarnings.length > 0}
                          <div>
                            <p class="font-medium text-surface-700-300">Matched personal terms:</p>
                            <ul class="mt-1 flex flex-wrap gap-1.5" data-content-warning-matches={book.id}>
                              {#each matchedWarnings as term (term)}
                                <li class="rounded-full bg-surface-500/10 px-2.5 py-0.5 text-xs font-medium text-surface-950-50">
                                  {term}
                                </li>
                              {/each}
                            </ul>
                          </div>
                        {/if}
                        {#if savedContentWarnings}
                          <div data-content-warning-note-preview={book.id}>
                            <p class="font-medium text-surface-700-300">Your content note:</p>
                            <p class="mt-0.5 whitespace-pre-wrap text-reflow text-surface-900-100">
                              {savedContentWarnings}
                            </p>
                          </div>
                        {/if}
                      </div>
                    </details>
                  {/if}
                {/if}
              {/snippet}
              {#snippet bookRationale()}
                <details
                  id={`book-rationale-${book.id}`}
                  class="group/details text-base text-surface-700-300"
                  open={expandedRecommendationDetails.has(book.id)}
                  ontoggle={(event) => {
                    const open = (event.currentTarget as HTMLDetailsElement).open;
                    if (open) recordBookEvent(book.id, "detail_open");
                    const isExpanded = expandedRecommendationDetails.has(book.id);
                    if (open !== isExpanded) toggleRecommendationDetails(book.id);
                  }}
                >
                  <summary class="flex min-h-10 cursor-pointer list-none items-center gap-2 font-medium text-tertiary-700-300">
                    <Sparkles size={15} /><span>{rationaleLabel}</span><ChevronDown size={15} class="ml-auto transition group-open/details:rotate-180" />
                  </summary>
                  <div>
                    {#if (book.explanation ?? []).length > 0}
                      <ul class="mt-2 list-disc space-y-1.5 pl-5 text-sm leading-6 text-surface-800-200 sm:text-base">
                        {#each book.explanation ?? [] as reasonItem, reasonIndex (`${book.id}-${reasonIndex}-${reasonItem}`)}
                          <li>{reasonItem}</li>
                        {/each}
                      </ul>
                    {:else if book.reason}
                      <p class="mt-2 text-sm leading-6 text-surface-800-200 sm:text-base">{book.reason}</p>
                    {:else}
                      <p class="mt-2 text-sm leading-6 text-surface-700-300 sm:text-base">Ranked from your enabled sources and available catalog details.</p>
                    {/if}
                  </div>
                </details>
              {/snippet}
              {#snippet bookCoverPicker()}
                <BookCoverPicker
                  itemId={book.id}
                  scope="recommendation"
                  bookTitle={book.title}
                  bookAuthor={book.author}
                  isbn={book.isbn13 ?? book.isbn10 ?? null}
                  coverUrl={book.cover_url || null}
                  pending={pendingBookMetadataIds.has(book.id)}
                  error={bookMetadataErrors[book.id] ?? ""}
                  {profileHeaders}
                  open={openCoverPickerBookId === book.id}
                  onOpenChange={(nextOpen) => {
                    openCoverPickerBookId = nextOpen
                      ? book.id
                      : openCoverPickerBookId === book.id
                        ? null
                        : openCoverPickerBookId;
                  }}
                  onSave={(nextCoverUrl) =>
                    updateBookOwnedAndFormat(book, { cover_url: nextCoverUrl })}
                />
              {/snippet}
              {#snippet bookNote()}
                {#if book.status === "saved" || book.status === "imported" || book.status === "maybe_later" || book.status === "rejected" || book.status === "dnf"}
                  {const savedNote = $derived(book.note ?? "")}
                  {const noteEditorOpen = $derived(openBookNoteIds.has(book.id))}
                  {const noteDraft = $derived(Object.prototype.hasOwnProperty.call(bookNoteDrafts, book.id) ? bookNoteDrafts[book.id] : savedNote)}
                  {const notePending = $derived(pendingBookNoteIds.has(book.id))}
                  {const noteError = $derived(bookNoteErrors[book.id])}
                  {const noteUnchanged = $derived(normalizeCandidateNote(noteDraft) === savedNote)}
                  {#if noteEditorOpen}
                    <form
                      novalidate
                      data-book-note-form={book.id}
                      class="border-t border-surface-300-700/40 pt-3"
                      onsubmit={(event) => {
                        event.preventDefault();
                        void saveBookNote(book);
                      }}
                    >
                      <FormField
                        id={`book-note-${book.id}`}
                        label="Personal note"
                        class="grid gap-1.5"
                        labelClass="text-xs font-semibold text-surface-950-50"
                        error={noteError}
                        errorRole="alert"
                        errorClass="text-xs font-medium leading-4 text-error-700-300"
                      >
                        {#snippet children(field)}
                          <textarea
                            {...field}
                            rows="3"
                            maxlength={MAX_CANDIDATE_NOTE_LENGTH}
                            placeholder="Add a private note (mood, book club, why it caught your eye)…"
                            value={noteDraft}
                            readonly={notePending}
                            aria-busy={notePending}
                            onkeydown={(event) => {
                              if (event.key === "Escape" && !notePending) {
                                event.preventDefault();
                                void closeBookNoteEditor(book.id);
                              }
                            }}
                            oninput={(event) => {
                              if (notePending) return;
                              bookNoteDrafts = {
                                ...bookNoteDrafts,
                                [book.id]: (event.currentTarget as HTMLTextAreaElement).value,
                              };
                              clearBookNoteError(book.id);
                            }}
                            class="textarea w-full resize-y rounded-lg px-2.5 py-2 text-xs leading-5 preset-tonal-surface"
                          ></textarea>
                        {/snippet}
                      </FormField>
                      <div class="mt-2 flex flex-wrap items-center gap-1.5">
                        <button
                          type="submit"
                          class="btn btn-xs btn-reflow min-h-9 preset-tonal-secondary"
                          aria-label={`Save note for ${book.title}`}
                          data-save-book-note={book.id}
                          disabled={noteUnchanged && !notePending}
                          aria-disabled={notePending}
                          aria-busy={notePending}
                        >Save note</button>
                        <button
                          type="button"
                          class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                          aria-label={`Clear personal note for ${book.title}`}
                          data-clear-book-note={book.id}
                          disabled={!savedNote && !noteDraft && !notePending}
                          aria-disabled={notePending}
                          aria-busy={notePending}
                          onclick={(event) => {
                            if (notePending) {
                              event.preventDefault();
                              return;
                            }
                            void saveBookNote(book, "");
                          }}
                        >Clear</button>
                        <button
                          type="button"
                          class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                          aria-label={`Cancel editing personal note for ${book.title}`}
                          data-cancel-book-note={book.id}
                          disabled={notePending}
                          onclick={() => void closeBookNoteEditor(book.id)}
                        >Cancel</button>
                      </div>
                    </form>
                  {:else if savedNote}
                    <div
                      data-book-note-display={book.id}
                      class="rounded-container bg-surface-500/10 p-3"
                    >
                      <div class="flex items-center justify-between gap-2">
                        <span class="text-xs font-medium text-surface-700-300">Personal note</span>
                        <button
                          type="button"
                          data-edit-book-note={book.id}
                          class="focus-ring inline-flex min-h-8 items-center text-xs font-medium text-primary-700-300 hover:underline"
                          aria-label={`Edit note for ${book.title}`}
                          onclick={() => void openBookNoteEditor(book)}
                        >Edit note</button>
                      </div>
                      <p class="mt-1 whitespace-pre-wrap text-reflow text-sm leading-5 text-surface-900-100">{savedNote}</p>
                    </div>
                  {:else}
                    <div>
                      <button
                        type="button"
                        data-add-book-note={book.id}
                        class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                        aria-label={`Add note for ${book.title}`}
                        onclick={() => void openBookNoteEditor(book)}
                      ><NotebookPen size={14} aria-hidden="true" /> Add note</button>
                    </div>
                  {/if}
                {/if}
              {/snippet}
              {#snippet bookDnfForm()}
                {#if openDnfSelectorBookId === book.id && (book.status === "saved" || book.status === "imported" || book.status === "maybe_later" || book.status === "rejected")}
                  <form
                    method="POST"
                    action="?/decide"
                    data-dnf-reason-form={book.id}
                    class="mt-2 space-y-2.5 rounded-container bg-surface-500/10 p-3"
                    {@attach enhance(setPending(`dnf-${book.id}`, optimisticDecision))}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <input type="hidden" name="id" value={book.id} />
                    <input type="hidden" name="status" value="dnf" />
                    {#if dnfDraftReason}<input type="hidden" name="dnf_reason" value={dnfDraftReason} />{/if}
                    <input type="hidden" name="affects_taste" value={String(dnfDraftAffectsTaste)} />
                    <p class="text-xs font-medium text-surface-700-300">Why did you stop? (optional)</p>
                    <div class="flex flex-wrap gap-1.5" role="group" aria-label="Did not finish reason">
                      {#each DNF_REASON_OPTIONS as option (option.value)}
                        <button
                          type="button"
                          data-dnf-reason-option={option.value}
                          aria-pressed={dnfDraftReason === option.value}
                          class={`btn btn-sm min-h-9 px-2.5 text-xs ${dnfDraftReason === option.value ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                          onclick={() => selectDnfDraftReason(option.value)}
                        >{option.label}</button>
                      {/each}
                    </div>
                    <div class="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                      <span class="text-xs text-surface-700-300">
                        {dnfDraftAffectsTaste ? "Counts against taste profile" : "Neutral pause — won't penalize recommendations"}
                      </span>
                      <button
                        type="button"
                        data-dnf-affects-taste-toggle
                        aria-pressed={dnfDraftAffectsTaste}
                        aria-label="Affects taste recommendations"
                        class={`btn btn-sm min-h-9 px-2.5 text-xs ${dnfDraftAffectsTaste ? "preset-filled-warning-500" : "preset-tonal-secondary"}`}
                        onclick={toggleDnfDraftAffectsTaste}
                      >{dnfDraftAffectsTaste ? "Taste: On" : "Taste: Off"}</button>
                    </div>
                    {#if !dnfDraftAffectsTaste}
                      {const retryPresets = $derived(dnfRetryPresets())}
                      {#if dnfDraftDeferUntil}
                        <input type="hidden" name="defer_reason" value="date" />
                        <input type="hidden" name="timezone" value={Intl.DateTimeFormat().resolvedOptions().timeZone} />
                      {/if}
                      <div class="space-y-2 border-t border-surface-300-700/60 pt-2">
                        <div class="space-y-1.5">
                          <label class="block text-xs font-medium text-surface-700-300" for={`dnf-stopped-at-inline-${book.id}`}>
                            Where did you stop? (optional)
                          </label>
                          <input
                            id={`dnf-stopped-at-inline-${book.id}`}
                            type="text"
                            name="dnf_stopped_at"
                            data-dnf-stopped-at-input={book.id}
                            maxlength={MAX_DNF_STOPPED_AT_LENGTH}
                            placeholder="e.g. Chapter 8 or 45%"
                            class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs preset-tonal-surface focus-ring"
                            value={dnfDraftStoppedAt}
                            oninput={(event) => (dnfDraftStoppedAt = event.currentTarget.value)}
                          />
                        </div>
                        <div class="space-y-1.5">
                          <label class="block text-xs font-medium text-surface-700-300" for={`dnf-retry-date-inline-${book.id}`}>
                            Retry date (optional — returns to Shortlist)
                          </label>
                          <div class="flex flex-wrap gap-1.5" role="group" aria-label="Retry date presets">
                            {#each retryPresets as preset (preset.key)}
                              <button
                                type="button"
                                data-dnf-retry-preset={preset.key}
                                aria-pressed={dnfDraftDeferUntil === preset.deferUntil}
                                class={`btn btn-xs min-h-8 ${dnfDraftDeferUntil === preset.deferUntil ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                                onclick={() =>
                                  (dnfDraftDeferUntil =
                                    dnfDraftDeferUntil === preset.deferUntil ? "" : preset.deferUntil)}
                              >{preset.label}</button>
                            {/each}
                          </div>
                          <div class="flex flex-wrap items-center gap-2">
                            <input
                              id={`dnf-retry-date-inline-${book.id}`}
                              type="date"
                              name="defer_until"
                              data-dnf-retry-date-input={book.id}
                              min={localDayIso(1)}
                              class="input min-h-9 w-44 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface focus-ring"
                              value={dnfDraftDeferUntil}
                              oninput={(event) => (dnfDraftDeferUntil = event.currentTarget.value)}
                            />
                            {#if dnfDraftDeferUntil}
                              <button
                                type="button"
                                class="btn btn-xs min-h-8 preset-tonal-surface"
                                onclick={() => (dnfDraftDeferUntil = "")}
                              >Clear date</button>
                            {/if}
                          </div>
                        </div>
                      </div>
                    {/if}
                    <div class="flex flex-wrap items-center gap-2 pt-0.5">
                      <button
                        type="submit"
                        data-dnf-submit={book.id}
                        class="btn btn-sm btn-reflow min-h-10 preset-filled-warning-500"
                        aria-disabled={isPending(`dnf-${book.id}`)}
                        aria-busy={isPending(`dnf-${book.id}`)}
                      >Save Did not finish</button>
                      <button
                        type="button"
                        class="btn btn-sm min-h-10 preset-tonal-surface"
                        onclick={() => (openDnfSelectorBookId = null)}
                      >Cancel</button>
                    </div>
                  </form>
                {/if}
              {/snippet}
              {#snippet snoozeButton()}
                {const snoozeLabel = $derived(snoozeLengthLabel(snoozeMonths))}
                <form method="POST" action="?/decide" {@attach enhance(setPending(`later-${book.id}`, optimisticDecision))}>
                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                  <input type="hidden" name="id" value={book.id} />
                  <input type="hidden" name="status" value="maybe_later" />
                  <input type="hidden" name="defer_until" value={addMonthsIso(snoozeMonths)} />
                  <input type="hidden" name="defer_reason" value="date" />
                  <input type="hidden" name="timezone" value={Intl.DateTimeFormat().resolvedOptions().timeZone} />
                  {#if view === "discover" && book.recommendation_run_id}<input type="hidden" name="run_id" value={book.recommendation_run_id} />{/if}
                  <button
                    type="submit"
                    data-card-action="snooze"
                    class="btn btn-icon btn-sm min-h-10 min-w-10 preset-tonal-surface"
                    aria-label={`Snooze ${book.title} for ${snoozeLabel}`}
                    title={`Snooze for ${snoozeLabel}`}
                    aria-busy={isPending(`later-${book.id}`)}
                  >{#if isPending(`later-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<AlarmClock size={16} aria-hidden="true" />{/if}</button>
                </form>
              {/snippet}
              {#snippet bookSelect()}
                  {#if view === "discover" && digestVisible && book.status === "recommended"}
                    <label class="grid size-8 shrink-0 cursor-pointer place-items-center preset-filled-surface-50-950 opacity-90 shadow-lg sm:absolute sm:left-3 sm:top-3 sm:z-30" title={`Select ${book.title}`}>
                      <input
                        class="checkbox size-6 accent-secondary-500"
                        type="checkbox"
                        checked={selectedDigestIds.has(book.id)}
                        onchange={() => toggleDigestBook(book.id)}
                        aria-label={`Select ${book.title} for shortlist`}
                      />
                    </label>
                  {:else if view === "saved" && shortlistSelectMode}
                    <label class="grid size-8 shrink-0 cursor-pointer place-items-center rounded-base preset-filled-surface-50-950 opacity-95 shadow-lg sm:absolute sm:left-3 sm:top-3 sm:z-30" title={`Select ${book.title}`}>
                      <input
                        class="checkbox size-6 accent-secondary-500"
                        type="checkbox"
                        data-shortlist-select-checkbox={book.id}
                        checked={selectedShortlistIds.has(book.id)}
                        onchange={(event) => {
                          toggleShortlistBookSelection(book.id);
                          // The cap can refuse the tick the browser already drew.
                          event.currentTarget.checked = selectedShortlistIds.has(book.id);
                        }}
                        aria-label={`Select ${book.title}`}
                      />
                    </label>
                  {/if}
              {/snippet}
              <div class={`z-10 flex min-w-0 flex-col gap-2 p-3 sm:z-auto ${isTopPick ? "sm:gap-4 sm:p-6 lg:p-8" : "sm:gap-2.5 sm:p-4"}`}>
                {#if isTopPick}
                  <div class="flex flex-wrap items-end gap-3">
                    {#if book.cover_url}<img class="w-28 rounded-base object-cover shadow-xl sm:hidden" src={book.cover_url} alt="" width="112" height="168" onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)} />{/if}
                    <p class="text-sm font-semibold text-tertiary-700-300" data-top-pick>Your top match</p>
                  </div>
                {/if}
              {#if view === "saved" && shortlistSort === "custom"}
                {const globalShortlistPos = $derived(globalShortlistPositionById.get(book.id) ?? index + 1)}
                {const totalShortlistPositions = $derived(allShortlistCustomOrder.length)}
                {const positionInputValue = $derived(book.id in shortlistPositionDrafts ? shortlistPositionDrafts[book.id] : `#${globalShortlistPos}`)}
                <div
                  data-shortlist-reorder-bar={book.id}
                  class="flex flex-wrap items-center justify-between gap-2 border-b border-surface-300-700/60 pb-2.5"
                >
                  <div class="flex items-center gap-1.5">
                    <input
                      data-shortlist-position-input={book.id}
                      type="text"
                      inputmode="numeric"
                      aria-label={`Priority position for ${book.title}`}
                      class="input min-h-9 w-14 rounded-lg px-1.5 py-1 text-center text-sm font-semibold tabular-nums preset-tonal-surface focus-ring"
                      value={positionInputValue}
                      readonly={pendingShortlistPosition}
                      aria-disabled={pendingShortlistPosition}
                      aria-busy={pendingShortlistPosition}
                      onfocus={(event) => {
                        if (pendingShortlistPosition) return;
                        shortlistPositionDrafts = {
                          ...shortlistPositionDrafts,
                          [book.id]: `#${globalShortlistPos}`,
                        };
                        const inputEl = event.currentTarget;
                        requestAnimationFrame(() => inputEl.select());
                      }}
                      oninput={(event) => {
                        if (pendingShortlistPosition) return;
                        shortlistPositionDrafts = {
                          ...shortlistPositionDrafts,
                          [book.id]: event.currentTarget.value,
                        };
                      }}
                      onkeydown={(event) => {
                        if (pendingShortlistPosition) return;
                        if (event.key === "Enter") {
                          event.preventDefault();
                          commitShortlistPositionDraft(book);
                        } else if (event.key === "Escape") {
                          event.preventDefault();
                          clearShortlistPositionDraft(book.id);
                          event.currentTarget.blur();
                        }
                      }}
                      onblur={() => commitShortlistPositionDraft(book)}
                    />
                    <button
                      type="button"
                      data-shortlist-move-top={book.id}
                      class="btn btn-icon min-h-9 min-w-9 rounded-lg preset-tonal-surface focus-ring"
                      aria-label={`Move ${book.title} to top`}
                      title="Move to top"
                      disabled={globalShortlistPos <= 1}
                      aria-disabled={pendingShortlistPosition}
                      aria-busy={pendingShortlistPosition}
                      onclick={() => updateShortlistPosition(book, 1, "top")}
                    >
                      <ArrowUpToLine size={16} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      data-shortlist-move-up={book.id}
                      class="btn btn-icon min-h-9 min-w-9 rounded-lg preset-tonal-surface focus-ring"
                      aria-label={`Move ${book.title} up`}
                      title={shortlistFiltersHideItems ? "Clear filters to move up or down" : "Move up"}
                      disabled={shortlistFiltersHideItems || globalShortlistPos <= 1}
                      aria-disabled={pendingShortlistPosition}
                      aria-busy={pendingShortlistPosition}
                      onclick={() => updateShortlistPosition(book, globalShortlistPos - 1, "up")}
                    >
                      <ChevronUp size={16} aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      data-shortlist-move-down={book.id}
                      class="btn btn-icon min-h-9 min-w-9 rounded-lg preset-tonal-surface focus-ring"
                      aria-label={`Move ${book.title} down`}
                      title={shortlistFiltersHideItems ? "Clear filters to move up or down" : "Move down"}
                      disabled={shortlistFiltersHideItems || globalShortlistPos >= totalShortlistPositions}
                      aria-disabled={pendingShortlistPosition}
                      aria-busy={pendingShortlistPosition}
                      onclick={() => updateShortlistPosition(book, globalShortlistPos + 1, "down")}
                    >
                      <ChevronDown size={16} aria-hidden="true" />
                    </button>
                  </div>
                  {#if savedWaitLabel}
                    <span data-saved-age class="shrink-0 text-xs text-surface-700-300" title={book.saved_at ?? undefined}>{savedWaitLabel}</span>
                  {/if}
                </div>
                {#if shortlistPositionErrors[book.id]}
                  <p class="text-xs text-error-700-300" role="alert">{shortlistPositionErrors[book.id]}</p>
                {/if}
              {/if}
                <div class="flex items-start justify-between gap-3">
                <div class="flex min-h-8 min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-surface-700-300">
                {@render bookSelect()}
                  <span class="badge preset-filled-tertiary-500 text-sm font-semibold tabular-nums sm:hidden" title="Relative ranking score, not a probability or star rating">Match {matchScore}</span>
                {@render bookStatus()}
                  {#if savedWaitLabel && shortlistSort !== "custom"}<span data-saved-age title={book.saved_at ?? undefined}>{savedWaitLabel}</span>{/if}
                </div>
                  <div class="flex shrink-0 items-center gap-1.5">
                    <button
                      type="button"
                      data-card-action="details"
                      class="btn btn-xs min-h-8 shrink-0 preset-tonal-surface"
                      aria-label={`Details for ${book.title}`}
                      aria-haspopup="dialog"
                      onclick={() => openBookDetails(book.id)}
                    >Details</button>
                  </div>
                </div>
                <div class="flex min-w-0 flex-wrap items-baseline gap-x-3">
                  <h2 class={`text-reflow font-semibold tracking-tight text-surface-950-50 ${isTopPick ? "line-clamp-3 text-2xl sm:text-3xl lg:text-4xl" : "line-clamp-2 text-xl"}`}>{book.title}</h2>
                {@render bookAuthor()}
                </div>
                {@render bookWarnings()}
                {#if synopsisText}
                  {#if isTopPick}
                    <p class="line-clamp-4 max-w-prose text-base leading-7 text-surface-800-200">{synopsisText}</p>
                  {:else}
                    <div class="synopsis-fill min-h-12 flex-1">
                      <p class="line-clamp-2 text-sm leading-6 text-surface-800-200">{synopsisText}</p>
                    </div>
                  {/if}
                {/if}
                {#if topPickReasons.length > 0}
                  <div class="max-w-prose" data-top-pick-reasons>
                    <h3 class="flex items-center gap-2 text-sm font-semibold text-tertiary-700-300"><Sparkles size={15} aria-hidden="true" /> {rationaleLabel}</h3>
                    <ul class="mt-1.5 list-disc space-y-1 pl-5 text-sm leading-6 text-surface-800-200 marker:text-tertiary-500">
                      {#each topPickReasons as reasonItem, reasonIndex (`${reasonIndex}-${reasonItem}`)}<li>{reasonItem}</li>{/each}
                    </ul>
                  </div>
                {/if}
                {@render bookMatchedMoodBadges()}
                {#if view === "saved"}
                  {const cardChallengePrompts = $derived(activeChallengePromptsForShortlistBook(book))}
                  {#if cardChallengePrompts.length > 0}
                    <div
                      class="flex flex-wrap items-center gap-1.5"
                      data-book-card-challenge-prompts={book.id}
                    >
                      <span
                        class="inline-flex max-w-full items-center gap-1 rounded-container bg-primary-500/15 px-2 py-0.5 text-xs font-medium text-primary-800-200"
                        title={cardChallengePrompts.map((entry) => `${entry.challenge_title}: ${entry.prompt_title}`).join(" · ")}
                      >
                        <Trophy size={12} class="shrink-0" aria-hidden="true" />
                        <span class="truncate">{cardChallengePrompts[0].prompt_title}</span>
                        {#if cardChallengePrompts.length > 1}
                          <span class="shrink-0 font-semibold">+{cardChallengePrompts.length - 1}</span>
                        {/if}
                      </span>
                    </div>
                  {/if}
                {/if}
                {#if view === "saved" && (book.tags ?? []).length > 0}
                  <ul class="flex flex-wrap gap-1.5" aria-label={`Tags for ${book.title}`} data-book-card-tags={book.id}>
                    {#each book.tags ?? [] as tag (tag)}
                      <li class="rounded-container px-2 py-0.5 text-xs text-surface-800-200 bg-surface-500/10">{tag}</li>
                    {/each}
                  </ul>
                {/if}
                <div class="@container mt-auto">
                {#if view === "saved" && book.librarr_problem?.reason}
                  <p class="text-reflow mb-2 line-clamp-2 text-xs text-surface-700-300" data-librarr-problem-reason>{book.librarr_problem.reason}</p>
                {/if}
                <div class="flex flex-wrap items-center gap-1.5">
                  {#if view === "saved"}
                    <button
                      in:fly={{ y: 8, duration: motionDuration(180) }}
                      type="button"
                      data-card-action="mark-read"
                      class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                      aria-label={`Mark Read: ${book.title} by ${book.author}`}
                      aria-busy={markReadChunkLoadingBookId === book.id || undefined}
                      onclick={() => openMarkRead(book)}
                    >{#if markReadChunkLoadingBookId === book.id}<RefreshCw size={15} class="animate-spin" />{:else}<Check size={15} class="hidden @min-[19.75rem]:block" />{/if} Mark Read</button>
                    {#if librarrConnected}
                      <button in:fly={{ y: 8, duration: motionDuration(180) }} type="button" data-card-action="librarr" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" aria-label={`${book.librarr_problem ? "Search again" : "Find"}: ${book.title} by ${book.author}`} aria-busy={librarrChunkLoadingBookId === book.id || undefined} onclick={() => openLibrarrSearch(book)}>{#if librarrChunkLoadingBookId === book.id}<RefreshCw size={15} class="animate-spin" />{:else}<Search size={15} class="hidden @min-[19.75rem]:block" />{/if} {book.librarr_problem ? "Search again" : "Find"}</button>
                    {/if}
                    {@render snoozeButton()}
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(3, 20) }} method="POST" action="?/decide" {@attach enhance(setPending(`restore-${book.id}`, optimisticDecision))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="recommended" /><button type="submit" data-card-action="restore" class="btn btn-sm min-h-10 preset-tonal-surface" aria-label={`Remove ${book.title} from your shortlist`} aria-busy={isPending(`restore-${book.id}`)}>Remove</button>
                    </form>
                  {:else if book.status === "recommended"}
                    {#if librarrConnected}<button in:fly={{ y: 8, duration: motionDuration(180) }} type="button" data-card-action="librarr" class="btn btn-sm btn-reflow min-h-10 preset-filled-secondary-500" aria-label={`Find: ${book.title} by ${book.author}`} aria-busy={librarrChunkLoadingBookId === book.id || undefined} onclick={() => openLibrarrSearch(book)}>{#if librarrChunkLoadingBookId === book.id}<RefreshCw size={15} class="animate-spin" />{:else}<Search size={15} class="hidden @min-[19.75rem]:block" />{/if} Find</button>{/if}
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }} method="POST" action="?/decide" {@attach enhance(setPending(`save-${book.id}`, optimisticDecision))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="saved" />{#if view === "discover" && book.recommendation_run_id}<input type="hidden" name="run_id" value={book.recommendation_run_id} />{/if}<button type="submit" data-card-action="save" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Shortlist: ${book.title} by ${book.author}`} aria-busy={isPending(`save-${book.id}`)}>{#if isPending(`save-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Bookmark size={15} class="hidden @min-[19.75rem]:block" />{/if} Shortlist</button>
                    </form>
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(2, 20) }} method="POST" action="?/decide" {@attach enhance(setPending(`pass-${book.id}`, optimisticDecision))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="rejected" />{#if view === "discover" && book.recommendation_run_id}<input type="hidden" name="run_id" value={book.recommendation_run_id} />{/if}<button type="submit" data-card-action="pass" class="btn btn-icon btn-sm min-h-10 min-w-10 preset-tonal-surface" aria-label={`Pass on ${book.title}`} title="Pass" aria-busy={isPending(`pass-${book.id}`)}>{#if isPending(`pass-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ThumbsDown size={16} />{/if}</button>
                    </form>
                    {@render snoozeButton()}
                    <PopoverDialog
                      bind:open={() => openReadMenuId === book.id, (next) => {
                        if (next) openReadMenuId = book.id;
                        else if (openReadMenuId === book.id) openReadMenuId = null;
                      }}
                      topLayer
                      panelId={`read-menu-panel-${book.id}`}
                      class="relative shrink-0"
                      triggerClass="btn btn-icon btn-sm min-h-10 min-w-9 preset-tonal-surface"
                      triggerLabel={`More options for ${book.title}`}
                      triggerTitle="More options"
                      triggerCardAction="read-menu"
                      triggerBusy={markReadChunkLoadingBookId === book.id}
                      dialogLabel={`More options for ${book.title}`}
                      panelClass="fixed left-0 top-0 right-auto bottom-auto z-50 m-0 min-w-0 w-[min(14rem,calc(100vw-2rem))] overflow-x-hidden overflow-y-auto rounded-container border border-surface-200-800 preset-filled-surface-50-950 p-3 text-left normal-case shadow-xl"
                    >
                      {#snippet trigger()}
                        {#if markReadChunkLoadingBookId === book.id}
                          <RefreshCw size={15} class="animate-spin" aria-hidden="true" />
                        {:else}
                          <EllipsisVertical size={15} aria-hidden="true" />
                        {/if}
                      {/snippet}
                      {#snippet children({ close, panelId })}
                        <div {@attach fromAction(positionReadMenu, () => ({ open: openReadMenuId === book.id, panelId }))}>
                          <p class="text-reflow text-sm font-semibold text-surface-950-50">Already read this?</p>
                          <button
                            type="button"
                            class="btn btn-sm btn-reflow mt-3 min-h-10 w-full preset-filled-primary-500"
                            aria-label={`Mark Read: ${book.title} by ${book.author}`}
                            onclick={() => {
                              close(true);
                              openMarkRead(book, { historical: true });
                            }}
                          ><BookOpen size={14} aria-hidden="true" /> Mark Read</button>
                          <button
                            type="button"
                            data-card-action="dnf"
                            class="btn btn-sm btn-reflow mt-2 min-h-10 w-full preset-tonal-warning"
                            aria-label={`Did not finish: ${book.title} by ${book.author}`}
                            aria-expanded={openDnfSelectorBookId === book.id}
                            aria-busy={isPending(`dnf-${book.id}`)}
                            onclick={() => toggleDnfSelector(book.id)}
                          >{#if isPending(`dnf-${book.id}`)}<RefreshCw size={14} class="animate-spin" aria-hidden="true" />{:else}<BookX size={14} aria-hidden="true" />{/if} Did not finish</button>
                          {#if openDnfSelectorBookId === book.id}
                            <form
                              method="POST"
                              action="?/decide"
                              data-dnf-reason-form={book.id}
                              class="mt-2 space-y-2.5 rounded-container bg-surface-500/10 p-2.5"
                              {@attach enhance(setPending(`dnf-${book.id}`, (formData) => {
                                close(true);
                                return optimisticDecision(formData);
                              }))}
                            >
                              <ProfileField profileId={data.user?.profile_id} view={activeView} />
                              <input type="hidden" name="id" value={book.id} />
                              <input type="hidden" name="status" value="dnf" />
                              {#if view === "discover" && book.recommendation_run_id}<input type="hidden" name="run_id" value={book.recommendation_run_id} />{/if}
                              {#if dnfDraftReason}<input type="hidden" name="dnf_reason" value={dnfDraftReason} />{/if}
                              <input type="hidden" name="affects_taste" value={String(dnfDraftAffectsTaste)} />
                              <p class="text-xs font-medium text-surface-700-300">Why did you stop? (optional)</p>
                              <div class="flex flex-wrap gap-1.5" role="group" aria-label="Did not finish reason">
                                {#each DNF_REASON_OPTIONS as option (option.value)}
                                  <button
                                    type="button"
                                    data-dnf-reason-option={option.value}
                                    aria-pressed={dnfDraftReason === option.value}
                                    class={`btn btn-sm min-h-8 px-2.5 text-xs ${dnfDraftReason === option.value ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                                    onclick={() => selectDnfDraftReason(option.value)}
                                  >{option.label}</button>
                                {/each}
                              </div>
                              <div class="flex items-center justify-between gap-2 pt-0.5">
                                <span class="text-xs text-surface-700-300">
                                  {dnfDraftAffectsTaste ? "Counts against taste profile" : "Neutral pause (revisit later)"}
                                </span>
                                <button
                                  type="button"
                                  data-dnf-affects-taste-toggle
                                  aria-pressed={dnfDraftAffectsTaste}
                                  aria-label="Affects taste recommendations"
                                  class={`btn btn-sm min-h-8 px-2.5 text-xs ${dnfDraftAffectsTaste ? "preset-filled-warning-500" : "preset-tonal-secondary"}`}
                                  onclick={toggleDnfDraftAffectsTaste}
                                >{dnfDraftAffectsTaste ? "Taste: On" : "Taste: Off"}</button>
                              </div>
                              {#if !dnfDraftAffectsTaste}
                                {const retryPresets = $derived(dnfRetryPresets())}
                                {#if dnfDraftDeferUntil}
                                  <input type="hidden" name="defer_reason" value="date" />
                                  <input type="hidden" name="timezone" value={Intl.DateTimeFormat().resolvedOptions().timeZone} />
                                {/if}
                                <div class="space-y-2 border-t border-surface-300-700/60 pt-2">
                                  <div class="space-y-1">
                                    <label class="block text-xs font-medium text-surface-700-300" for={`dnf-stopped-at-menu-${book.id}`}>
                                      Where did you stop? (optional)
                                    </label>
                                    <input
                                      id={`dnf-stopped-at-menu-${book.id}`}
                                      type="text"
                                      name="dnf_stopped_at"
                                      data-dnf-stopped-at-input={book.id}
                                      maxlength={MAX_DNF_STOPPED_AT_LENGTH}
                                      placeholder="e.g. Chapter 8 or 45%"
                                      class="input min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface focus-ring"
                                      value={dnfDraftStoppedAt}
                                      oninput={(event) => (dnfDraftStoppedAt = event.currentTarget.value)}
                                    />
                                  </div>
                                  <div class="space-y-1">
                                    <label class="block text-xs font-medium text-surface-700-300" for={`dnf-retry-date-menu-${book.id}`}>
                                      Retry date (optional)
                                    </label>
                                    <div class="flex flex-wrap gap-1" role="group" aria-label="Retry date presets">
                                      {#each retryPresets as preset (preset.key)}
                                        <button
                                          type="button"
                                          data-dnf-retry-preset={preset.key}
                                          aria-pressed={dnfDraftDeferUntil === preset.deferUntil}
                                          class={`btn btn-xs min-h-7 ${dnfDraftDeferUntil === preset.deferUntil ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                                          onclick={() =>
                                            (dnfDraftDeferUntil =
                                              dnfDraftDeferUntil === preset.deferUntil ? "" : preset.deferUntil)}
                                        >{preset.label}</button>
                                      {/each}
                                    </div>
                                    <div class="flex flex-wrap items-center gap-1.5">
                                      <input
                                        id={`dnf-retry-date-menu-${book.id}`}
                                        type="date"
                                        name="defer_until"
                                        data-dnf-retry-date-input={book.id}
                                        min={localDayIso(1)}
                                        class="input min-h-8 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface focus-ring"
                                        value={dnfDraftDeferUntil}
                                        oninput={(event) => (dnfDraftDeferUntil = event.currentTarget.value)}
                                      />
                                      {#if dnfDraftDeferUntil}
                                        <button
                                          type="button"
                                          class="btn btn-xs min-h-7 preset-tonal-surface"
                                          onclick={() => (dnfDraftDeferUntil = "")}
                                        >Clear date</button>
                                      {/if}
                                    </div>
                                  </div>
                                </div>
                              {/if}
                              <div class="flex flex-wrap items-center gap-2 pt-0.5">
                                <button
                                  type="submit"
                                  data-dnf-submit={book.id}
                                  class="btn btn-sm btn-reflow min-h-9 flex-1 preset-filled-warning-500"
                                  aria-disabled={isPending(`dnf-${book.id}`)}
                                  aria-busy={isPending(`dnf-${book.id}`)}
                                >Save Did not finish</button>
                                <button
                                  type="button"
                                  class="btn btn-sm min-h-9 preset-tonal-surface"
                                  onclick={() => (openDnfSelectorBookId = null)}
                                >Cancel</button>
                              </div>
                            </form>
                          {/if}
                              {#if book.series_name?.trim()}
                                <form
                                  method="POST"
                                  action="?/muteSeries"
                                  {@attach enhance(setPending(
                                    `mute-series-${book.id}`,
                                    optimisticMuteSeries(book.series_name, book.author, () => close(true)),
                                  ))}
                                >
                                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                  <input type="hidden" name="series" value={book.series_name} />
                                  {#if book.author.trim()}<input type="hidden" name="author" value={book.author} />{/if}
                                  <button
                                    type="submit"
                                    data-card-action="mute-series"
                                    class="btn btn-sm btn-reflow min-h-10 w-full preset-tonal-error"
                                    aria-label={`Mute series ${book.series_name}`}
                                    aria-busy={isPending(`mute-series-${book.id}`)}
                                  >{#if isPending(`mute-series-${book.id}`)}<RefreshCw size={14} class="animate-spin" aria-hidden="true" />{:else}<VolumeX size={14} aria-hidden="true" />{/if} Mute series</button>
                                </form>
                              {/if}
                              {#each book.genres.slice(0, 2) as genre (genre)}
                                {const genreKey = $derived(canonicalGenreKey(genre))}
                                <form
                                  method="POST"
                                  action="?/muteGenre"
                                  {@attach enhance(setPending(
                                    `mute-genre-${book.id}-${genreKey}`,
                                    optimisticMuteGenre(genre, () => close(true)),
                                  ))}
                                >
                                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                  <input type="hidden" name="genre" value={genre} />
                                  <button
                                    type="submit"
                                    data-card-action="mute-genre"
                                    data-mute-genre={genre}
                                    class="btn btn-sm btn-reflow min-h-10 w-full preset-tonal-error"
                                    aria-label={`Mute genre ${genre}`}
                                    aria-busy={isPending(`mute-genre-${book.id}-${genreKey}`)}
                                  >{#if isPending(`mute-genre-${book.id}-${genreKey}`)}<RefreshCw size={14} class="animate-spin" aria-hidden="true" />{:else}<VolumeX size={14} aria-hidden="true" />{/if} Mute {genre}</button>
                                </form>
                              {/each}
                          {#if book.author.trim()}
                            {const primaryBookAuthor = $derived(extractPrimaryFollowedAuthor(book.author))}
                            {const cardAuthorFollowed = $derived(isAuthorFollowed(book.author, followedAuthorKeys))}
                            {const matchedCardFollowed = $derived(findMatchedFollowedAuthor(book.author, followedAuthors))}
                            {const unfollowTargetKey = $derived(matchedCardFollowed?.key ?? primaryBookAuthor?.key ?? book.author)}
                            {const unfollowTargetName = $derived(matchedCardFollowed?.name ?? primaryBookAuthor?.name ?? book.author)}
                            <div class="mt-3 space-y-2 border-t border-surface-200-800 pt-3">
                              {#if cardAuthorFollowed}
                                <form
                                  method="POST"
                                  action="?/unfollowAuthor"
                                  {@attach enhance(setPending(
                                    `unfollow-author-${book.id}`,
                                    optimisticUnfollowAuthor(
                                      unfollowTargetKey,
                                      () => close(true),
                                    ),
                                  ))}
                                >
                                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                  <input type="hidden" name="key" value={unfollowTargetKey} />
                                  <input type="hidden" name="name" value={unfollowTargetName} />
                                  <button
                                    type="submit"
                                    data-card-action="unfollow-author"
                                    class="btn btn-sm btn-reflow min-h-10 w-full preset-tonal-primary"
                                    aria-label={`Unfollow author ${unfollowTargetName}`}
                                    aria-busy={isPending(`unfollow-author-${book.id}`)}
                                  >{#if isPending(`unfollow-author-${book.id}`)}<RefreshCw size={14} class="animate-spin" aria-hidden="true" />{:else}<UserMinus size={14} aria-hidden="true" />{/if} Unfollow author</button>
                                </form>
                              {:else}
                                <form
                                  method="POST"
                                  action="?/followAuthor"
                                  {@attach enhance(setPending(
                                    `follow-author-${book.id}`,
                                    optimisticFollowAuthor(book.author, () => close(true)),
                                  ))}
                                >
                                  <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                  <input type="hidden" name="author" value={book.author} />
                                  <button
                                    type="submit"
                                    data-card-action="follow-author"
                                    class="btn btn-sm btn-reflow min-h-10 w-full preset-tonal-primary"
                                    aria-label={`Follow author ${book.author}`}
                                    aria-busy={isPending(`follow-author-${book.id}`)}
                                  >{#if isPending(`follow-author-${book.id}`)}<RefreshCw size={14} class="animate-spin" aria-hidden="true" />{:else}<UserPlus size={14} aria-hidden="true" />{/if} Follow author</button>
                                </form>
                              {/if}
                              <form
                                method="POST"
                                action="?/muteAuthor"
                                {@attach enhance(setPending(
                                  `mute-author-${book.id}`,
                                  optimisticMuteAuthor(book, () => close(true)),
                                ))}
                              >
                                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                <input type="hidden" name="author" value={book.author} />
                                <button
                                  type="submit"
                                  data-card-action="mute-author"
                                  class="btn btn-sm btn-reflow min-h-10 w-full preset-tonal-error"
                                  aria-label={`Mute author ${book.author}`}
                                  aria-busy={isPending(`mute-author-${book.id}`)}
                                >{#if isPending(`mute-author-${book.id}`)}<RefreshCw size={14} class="animate-spin" aria-hidden="true" />{:else}<VolumeX size={14} aria-hidden="true" />{/if} Mute author</button>
                              </form>
                            </div>
                          {/if}
                        </div>
                      {/snippet}
                    </PopoverDialog>
                  {:else}
                    {#if book.series_held && book.series_name}
                      {const heldSeriesKey = $derived(book.held_series_key ?? canonicalSeriesKey(book.series_name))}
                      <form method="POST" action="?/releaseSeriesHold" {@attach enhance(setPending(`release-series-${book.id}`))}>
                        <ProfileField profileId={data.user?.profile_id} view={activeView} />
                        <input type="hidden" name="key" value={heldSeriesKey} />
                        <input type="hidden" name="name" value={book.series_name} />
                        <button
                          type="submit"
                          data-card-action="wake-series"
                          class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                          aria-label={`Wake ${book.title} by releasing hold on ${book.series_name}`}
                          aria-disabled={isPending(`release-series-${book.id}`)}
                          aria-busy={isPending(`release-series-${book.id}`)}
                        >{#if isPending(`release-series-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ArrowRight size={15} />{/if} Wake now</button>
                      </form>
                    {:else if isPastDecision}
                    {const isTimedDeferral = $derived((book.status === "maybe_later" || book.status === "dnf") && Boolean(book.defer_until))}
                    {const returnsToShortlist = $derived(isTimedDeferral && (book.defer_return_status === "saved" || book.defer_return_status === "imported"))}
                    {#if !returnsToShortlist}
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }} method="POST" action="?/decide" {@attach enhance(setPending(`save-${book.id}`, optimisticDecision))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="saved" />{#if view === "discover" && book.recommendation_run_id}<input type="hidden" name="run_id" value={book.recommendation_run_id} />{/if}<button type="submit" data-card-action="save" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Shortlist: ${book.title} by ${book.author}`} aria-busy={isPending(`save-${book.id}`)}>{#if isPending(`save-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Bookmark size={15} class="hidden @min-[19.75rem]:block" />{/if} Shortlist</button>
                    </form>
                    {/if}
                    <button
                      in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }}
                      type="button"
                      data-card-action="mark-read"
                      class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                      aria-label={`Mark Read: ${book.title} by ${book.author}`}
                      aria-busy={markReadChunkLoadingBookId === book.id || undefined}
                      onclick={() => openMarkRead(book)}
                    >{#if markReadChunkLoadingBookId === book.id}<RefreshCw size={15} class="animate-spin" />{:else}<Check size={15} class="hidden @min-[19.75rem]:block" />{/if} Mark Read</button>
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(2, 20) }} method="POST" action="?/decide" {@attach enhance(setPending(`restore-${book.id}`, optimisticDecision))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="recommended" /><button type="submit" data-card-action="restore" class={`btn btn-sm btn-reflow min-h-10 ${isTimedDeferral ? "preset-filled-primary-500" : "preset-tonal-surface"}`} aria-label={isTimedDeferral ? `Wake now: ${book.title}` : `Return to Discover: ${book.title}`} title={returnsToShortlist ? "Return to Shortlist now" : isBookRestorable(book) ? "Return to Discover" : disabledRestoreMessage(book)} disabled={!isBookRestorable(book)} aria-disabled={isPending(`restore-${book.id}`)} aria-busy={isPending(`restore-${book.id}`)}>{#if isPending(`restore-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ArrowRight size={15} />{/if} {isTimedDeferral ? "Wake now" : "Return"}</button>
                    </form>
                    {#if isTimedDeferral}
                      <button
                        type="button"
                        data-card-action="reschedule"
                        class={`btn btn-sm btn-reflow min-h-10 ${openDeferBookId === book.id ? "preset-tonal-warning" : "preset-tonal-surface"}`}
                        aria-label={`Change date for ${book.title}`}
                        aria-expanded={openDeferBookId === book.id}
                        onclick={() => toggleDeferPicker(book)}
                      ><Clock size={15} aria-hidden="true" /> Change date</button>
                    {/if}
                    {/if}
                  {/if}
                </div>
                </div>
                {#if openDeferBookId === book.id}
                  {const presets = $derived(deferralPresets(book.published_on))}
                  <form
                    method="POST"
                    action="?/decide"
                    data-defer-picker={book.id}
                    class="mt-2 flex flex-col gap-2.5 rounded-container bg-surface-500/10 p-3"
                    {@attach enhance(setPending(`later-${book.id}`, optimisticDecision))}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <input type="hidden" name="id" value={book.id} />
                    <input type="hidden" name="status" value={book.status === "dnf" ? "dnf" : "maybe_later"} />
                    {#if book.status === "dnf"}
                      {#if book.dnf_reason}<input type="hidden" name="dnf_reason" value={book.dnf_reason} />{/if}
                      <input type="hidden" name="affects_taste" value="false" />
                      {#if book.dnf_stopped_at}<input type="hidden" name="dnf_stopped_at" value={book.dnf_stopped_at} />{/if}
                    {/if}
                    <input type="hidden" name="defer_reason" value={deferDraftReason} />
                    <input type="hidden" name="timezone" value={Intl.DateTimeFormat().resolvedOptions().timeZone} />
                    <span class="text-xs font-semibold text-surface-900-100">Change return date</span>
                    <div class="flex flex-wrap gap-1.5">
                      {#each presets as preset (preset.key)}
                        <button
                          type="button"
                          data-defer-preset={preset.key}
                          aria-pressed={deferDraftDate === preset.deferUntil && deferDraftReason === preset.deferReason}
                          class={`btn btn-xs min-h-8 ${deferDraftDate === preset.deferUntil && deferDraftReason === preset.deferReason ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
                          onclick={() => {
                            deferDraftDate = preset.deferUntil;
                            deferDraftReason = preset.deferReason;
                          }}
                        >{preset.label}</button>
                      {/each}
                    </div>
                    <div class="flex flex-wrap items-center gap-2">
                      <input
                        type="date"
                        name="defer_until"
                        data-defer-date-input={book.id}
                        min={localDayIso(1)}
                        required
                        aria-label={`Return date for ${book.title}`}
                        class="input min-h-9 w-44 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface focus-ring"
                        value={deferDraftDate}
                        oninput={(event) => {
                          deferDraftDate = event.currentTarget.value;
                          deferDraftReason = "date";
                        }}
                      />
                      <button
                        type="submit"
                        data-defer-submit={book.id}
                        class="btn btn-sm btn-reflow min-h-9 preset-filled-primary-500"
                        aria-disabled={isPending(`later-${book.id}`)}
                        aria-busy={isPending(`later-${book.id}`)}
                      >Update date</button>
                      <button
                        type="button"
                        class="btn btn-sm min-h-9 preset-tonal-surface"
                        onclick={() => (openDeferBookId = null)}
                      >Cancel</button>
                    </div>
                  </form>
                {/if}
                {#if librarrChunkError && librarrChunkErrorBook?.id === book.id && librarrConnected}
                  <div class="flex flex-wrap items-center justify-between gap-2 pt-1">
                    <InlineAlert size="sm" message={librarrChunkError} />
                    <button
                      type="button"
                      class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                      onclick={retryLibrarrSearch}
                    >
                      <RefreshCw size={14} /> Try again
                    </button>
                  </div>
                {/if}
                {#if markReadChunkError && markReadChunkErrorRequest?.book.id === book.id}
                  <div class="flex flex-wrap items-center justify-between gap-2 pt-1">
                    <InlineAlert size="sm" message={markReadChunkError} />
                    <button
                      type="button"
                      class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                      onclick={retryMarkRead}
                    >
                      <RefreshCw size={14} /> Try again
                    </button>
                  </div>
                {/if}
                {#if detailsBookId === book.id && BookDetailsModalComponent}
                  {const BookDetailsModal = $derived(BookDetailsModalComponent)}
                  {const detailsOpenLibraryBadge = $derived(getOpenLibraryAvailabilityBadge(
                    openLibraryAvailabilityByIsbn[resolveBookCanonicalIsbn(book)],
                  ))}
                  {const openingLineText = $derived((book.opening_sentence ?? "").trim())}
                  {const showOpeningLine = $derived(shouldShowOpeningLine(openingLineText, synopsisText))}
                  {const detailsFallbackPreviewUrl = $derived(
                    !detailsOpenLibraryBadge && isSafePreviewUrl(book.preview_url)
                      ? book.preview_url.trim()
                      : "",
                  )}
                  <BookDetailsModal
                    bookId={book.id}
                    title={book.title}
                    author={book.author}
                    coverUrl={book.cover_url}
                    matchScore={matchScore}
                    opener={detailsOpener}
                    notice={transientNotice ? { id: transientNotice.id, message: transientNotice.message, isError: formIsError } : null}
                    onClose={closeBookDetails}
                  >
                    <div class="flex flex-col gap-3">
                      <div class="flex flex-wrap items-center gap-2 text-xs font-medium text-surface-700-300 sm:text-sm">
                {@render bookBadges()}
                      </div>
                {@render bookFacts()}
                      {#if showOpeningLine}
                        <blockquote
                          data-book-details-opening-line
                          class="rounded-r-container border-l-2 border-primary-500 bg-surface-100-900/70 px-4 py-3"
                        >
                          <p class="mb-1 text-[11px] font-semibold uppercase tracking-wider text-surface-700-300">Opening line</p>
                          <p class="text-reflow font-serif text-base italic leading-6 text-surface-950-50">{openingLineText}</p>
                        </blockquote>
                      {/if}
                      {#if synopsisText}<p class="text-reflow text-sm leading-6 text-surface-800-200">{synopsisText}</p>{/if}
                {@render bookRationale()}
                      <div class="flex flex-wrap items-center gap-2">
                    {#if !isPastDecision}
                      {#if view === "discover" && hasActiveBookSimilar}
                        {const activeCardSeedRole = $derived(
                          isSeedInActiveSimilar("candidate", book.id),
                        )}
                        {#if activeCardSeedRole !== "positive" && canAddPositiveSimilarSeed}
                          <button
                            in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }}
                            type="button"
                            data-card-action="add-to-blend"
                            class="btn btn-sm btn-reflow min-h-10 preset-tonal-primary"
                            aria-label={`Add ${book.title} by ${book.author} to similarity blend`}
                            onclick={() =>
                              leaveBookDetails(() =>
                                addDiscoverSimilarSeed("positive", {
                                  entityType: "candidate",
                                  entityId: book.id,
                                  title: book.title,
                                  author: book.author,
                                }),
                              )}
                          ><Plus size={15} aria-hidden="true" /> Add to blend</button>
                        {/if}
                        {#if activeCardSeedRole !== "negative" && canAddNegativeSimilarSeed}
                          <button
                            in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }}
                            type="button"
                            data-card-action="less-like-this"
                            class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                            aria-label={`Show books less like ${book.title} by ${book.author}`}
                            onclick={() =>
                              leaveBookDetails(() =>
                                addDiscoverSimilarSeed("negative", {
                                  entityType: "candidate",
                                  entityId: book.id,
                                  title: book.title,
                                  author: book.author,
                                }),
                              )}
                          ><Minus size={15} aria-hidden="true" /> Less like this</button>
                        {/if}
                        {#if (!canAddPositiveSimilarSeed && !canAddNegativeSimilarSeed) || activeCardSeedRole !== null}
                          <button
                            in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }}
                            type="button"
                            data-card-action="find-similar"
                            class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                            aria-label={`Find similar books to ${book.title} by ${book.author}`}
                            onclick={() =>
                              leaveBookDetails(() =>
                                selectDiscoverSimilar({
                                  entityType: "candidate",
                                  entityId: book.id,
                                  title: book.title,
                                  author: book.author,
                                }),
                              )}
                          ><Sparkles size={15} aria-hidden="true" /> Find similar</button>
                        {/if}
                      {:else}
                        <button
                          in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }}
                          type="button"
                          data-card-action="find-similar"
                          class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                          aria-label={`Find similar books to ${book.title} by ${book.author}`}
                          onclick={() =>
                            leaveBookDetails(() =>
                              selectDiscoverSimilar({
                                entityType: "candidate",
                                entityId: book.id,
                                title: book.title,
                                author: book.author,
                              }),
                            )}
                        ><Sparkles size={15} aria-hidden="true" /> Find similar</button>
                      {/if}
                    {/if}
                    {#if view === "decisions" && (book.status === "maybe_later")}
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(2, 20) }} method="POST" action="?/decide" {@attach enhance(setPending(`pass-${book.id}`, optimisticDecision))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="rejected" /><button type="submit" data-card-action="pass" class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface" aria-label={`Pass on ${book.title}`} aria-disabled={isPending(`pass-${book.id}`)} aria-busy={isPending(`pass-${book.id}`)}>{#if isPending(`pass-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ThumbsDown size={15} />{/if} Pass</button>
                    </form>
                    {/if}
                    {#if view === "saved" || book.status === "maybe_later" || book.status === "rejected"}
                    <button
                      in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(2, 20) }}
                      type="button"
                      data-card-action="dnf"
                      class={`btn btn-sm btn-reflow min-h-10 ${openDnfSelectorBookId === book.id ? "preset-tonal-warning" : "preset-tonal-surface"}`}
                      aria-label={`Did not finish: ${book.title} by ${book.author}`}
                      aria-expanded={openDnfSelectorBookId === book.id}
                      aria-disabled={isPending(`dnf-${book.id}`)}
                      aria-busy={isPending(`dnf-${book.id}`)}
                      onclick={() => toggleDnfSelector(book.id)}
                    >{#if isPending(`dnf-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<BookX size={15} />{/if} Did not finish</button>
                    {/if}
                    {#if view === "saved"}
                    {#if librarrConnected}
                      {#if book.status === "saved"}
                        <form in:fly={{ y: 8, duration: motionDuration(180) }} method="POST" action="?/importLibrar" {@attach enhance(setPending(`import-${book.id}`, optimisticDetailsImport))}>
                          <ProfileField profileId={data.user?.profile_id} view={activeView} />
                          <input type="hidden" name="id" value={book.id} />{#if getBookAttributionRunId(book.id)}<input type="hidden" name="run_id" value={getBookAttributionRunId(book.id)} />{/if}<button type="submit" data-card-action="import" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Add ${configuredLibrarrMediaType === "ebook" ? "ebook" : "audiobook"} to waitlist: ${book.title} by ${book.author}`} aria-disabled={isPending(`import-${book.id}`)} aria-busy={isPending(`import-${book.id}`)}>{#if isPending(`import-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Library size={15} />{/if} Add {configuredLibrarrMediaType === "ebook" ? "ebook" : "audiobook"} to waitlist</button>
                        </form>
                      {/if}
                    {:else if book.status === "saved"}
                      <button type="button" data-card-action="librarr-setup" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => leaveBookDetails(goToLibrarrSettings)}><Library size={15} /> Set up Librarr</button>
                    {/if}
                    <AssignToPromptControl
                      mode="shortlist"
                      bookId={book.id}
                      bookTitle={book.title}
                      challenges={workspaceReadingChallenges}
                      profileId={data.user?.profile_id}
                      {activeView}
                      onChallengesUpdated={handleReadingChallengesUpdated}
                      onSuccess={announceActionSuccess}
                      onError={announceActionError}
                    />
                    {/if}
                    {#if detailsOpenLibraryBadge}
                      <a
                        href={detailsOpenLibraryBadge.href}
                        target="_blank"
                        rel="noreferrer"
                        data-openlibrary-availability-detail-link={detailsOpenLibraryBadge.status}
                        class={`btn btn-sm btn-reflow min-h-10 no-underline ${
                          detailsOpenLibraryBadge.status === "free_to_read"
                            ? "preset-tonal-success"
                            : "preset-tonal-secondary"
                        }`}
                        aria-label={`${detailsOpenLibraryBadge.label}: ${book.title}`}
                      ><BookOpen size={15} aria-hidden="true" /> {detailsOpenLibraryBadge.label} <ExternalLink size={13} aria-hidden="true" /></a>
                    {:else if detailsFallbackPreviewUrl}
                      <a
                        href={detailsFallbackPreviewUrl}
                        target="_blank"
                        rel="noreferrer"
                        data-book-details-preview-link="stored"
                        class="btn btn-sm btn-reflow min-h-10 no-underline preset-tonal-surface"
                        aria-label={`Read preview: ${book.title}`}
                      ><BookOpen size={15} aria-hidden="true" /> Read preview <ExternalLink size={13} aria-hidden="true" /></a>
                    {/if}
                    <ExternalLookupControl
                      book={book}
                      templates={externalLinkTemplates}
                      controlId={`${view}-${book.id}`}
                      onManageLinks={() => leaveBookDetails(goToExternalLinksSettings)}
                      class="ml-auto"
                    />
                      </div>
                {#if isPastDecision && !isBookRestorable(book)}
                  <p class="text-xs leading-5 text-surface-700-300">{disabledRestoreMessage(book)}</p>
                {/if}
                {#if view === "discover" && (book.awards?.length ?? 0) > 0}
                  <div class="flex flex-wrap items-center gap-1.5 pt-1" data-discover-book-awards={book.id}>
                    {#each book.awards as award (award.id)}
                      <span
                        data-book-award-badge={`discover-${book.id}-${award.id}`}
                        data-award-honor-level={award.honor_level}
                        class="inline-flex min-h-8 max-w-full items-center rounded-container px-2.5 py-0.5 text-xs font-medium preset-tonal-warning text-warning-950-50"
                      >
                        <span class="truncate max-w-56">{formatAwardBadgeText(award)}</span>
                      </span>
                    {/each}
                  </div>
                {/if}
                {@render bookDnfForm()}
                    </div>
                {#if view !== "saved"}
                    <section class="flex flex-col gap-3 border-t border-surface-300-700/50 pt-4" aria-label="Your edits">
                {@render bookNote()}
                {@render bookCoverPicker()}
                    </section>
                {:else}
                  {const bookOwned = $derived(Boolean(book.owned))}
                  {const bookFormat = $derived(normalizeBookFormat(book.book_format) ?? "")}
                  {const bookMetaPending = $derived(pendingBookMetadataIds.has(book.id))}
                  {const bookMetaError = $derived(bookMetadataErrors[book.id] ?? "")}
                  {const showBookAudioDuration =
                    $derived(bookFormat === "audiobook" || book.audio_minutes != null)}
                    <section class="border-t border-surface-300-700/50 pt-4">
                      <h3 class="mb-3 text-sm font-semibold text-surface-950-50">Notes</h3>
                <div class="flex flex-col gap-3">
                {@render bookNote()}
                {#if book.status === "saved" || book.status === "imported"}
                  {const savedCwNote = $derived(normalizeContentWarningsNote(book.content_warnings) ?? "")}
                  {const cwEditorOpen = $derived(openBookContentWarningsIds.has(book.id))}
                  {const cwDraft = $derived(Object.prototype.hasOwnProperty.call(bookContentWarningsDrafts, book.id) ? bookContentWarningsDrafts[book.id] : savedCwNote)}
                  {const cwPending = $derived(pendingBookContentWarningsIds.has(book.id))}
                  {const cwError = $derived(bookContentWarningsErrors[book.id])}
                  {const cwUnchanged = $derived((normalizeContentWarningsNote(cwDraft) ?? "") === savedCwNote)}
                  {#if cwEditorOpen}
                    <form
                      novalidate
                      data-book-content-warnings-form={book.id}
                      class="border-t border-surface-300-700/40 pt-3"
                      onsubmit={(event) => {
                        event.preventDefault();
                        void saveBookContentWarnings(book);
                      }}
                    >
                      <FormField
                        id={`book-content-warnings-${book.id}`}
                        label="Content warning note"
                        class="grid gap-1.5"
                        labelClass="text-xs font-semibold text-surface-950-50"
                        error={cwError}
                        errorRole="alert"
                        errorClass="text-xs font-medium leading-4 text-error-700-300"
                      >
                        {#snippet children(field)}
                          <textarea
                            {...field}
                            rows="2"
                            maxlength={MAX_CONTENT_WARNINGS_NOTE_LENGTH}
                            placeholder="Record sensitive themes to remember (kept inside collapsed badge)…"
                            value={cwDraft}
                            readonly={cwPending}
                            aria-busy={cwPending}
                            onkeydown={(event) => {
                              if (event.key === "Escape" && !cwPending) {
                                event.preventDefault();
                                closeBookContentWarningsEditor(book.id);
                              }
                            }}
                            oninput={(event) => {
                              if (cwPending) return;
                              bookContentWarningsDrafts = {
                                ...bookContentWarningsDrafts,
                                [book.id]: (event.currentTarget as HTMLTextAreaElement).value,
                              };
                              clearBookContentWarningsError(book.id);
                            }}
                            class="textarea w-full resize-y rounded-lg px-2.5 py-2 text-xs leading-5 preset-tonal-surface"
                          ></textarea>
                        {/snippet}
                      </FormField>
                      <div class="mt-2 flex flex-wrap items-center gap-1.5">
                        <button
                          type="submit"
                          class="btn btn-xs btn-reflow min-h-9 preset-tonal-warning"
                          aria-label={`Save content warning note for ${book.title}`}
                          data-save-book-content-warnings={book.id}
                          disabled={cwUnchanged && !cwPending}
                          aria-disabled={cwPending}
                          aria-busy={cwPending}
                        >Save content note</button>
                        <button
                          type="button"
                          class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                          aria-label={`Clear content warning note for ${book.title}`}
                          data-clear-book-content-warnings={book.id}
                          disabled={!savedCwNote && !cwDraft && !cwPending}
                          aria-disabled={cwPending}
                          aria-busy={cwPending}
                          onclick={(event) => {
                            if (cwPending) {
                              event.preventDefault();
                              return;
                            }
                            void saveBookContentWarnings(book, "");
                          }}
                        >Clear</button>
                        <button
                          type="button"
                          class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                          aria-label={`Cancel editing content warning note for ${book.title}`}
                          data-cancel-book-content-warnings={book.id}
                          disabled={cwPending}
                          onclick={() => closeBookContentWarningsEditor(book.id)}
                        >Cancel</button>
                      </div>
                    </form>
                  {:else}
                    <div>
                      <button
                        type="button"
                        data-edit-book-content-warnings={book.id}
                        class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                        aria-label={savedCwNote
                          ? `Edit content warning note for ${book.title}`
                          : `Add content warning note for ${book.title}`}
                        onclick={() => void openBookContentWarningsEditor(book)}
                      >
                        <TriangleAlert size={13} aria-hidden="true" />
                        {savedCwNote ? "Edit content note" : "Add content note"}
                      </button>
                    </div>
                  {/if}
                {/if}
                </div>
                    </section>
                    <section class="border-t border-surface-300-700/50 pt-4">
                      <h3 class="mb-3 text-sm font-semibold text-surface-950-50">Tags and lists</h3>
                <div class="flex flex-col gap-3">
                {#if book.status === "saved" || book.status === "imported"}
                  {const bookTags = $derived(book.tags ?? [])}
                  {const tagsEditorOpen = $derived(openBookTagsIds.has(book.id))}
                  {const tagInputValue = $derived(bookTagInputs[book.id] ?? "")}
                  {const tagsPending = $derived(pendingBookTagsIds.has(book.id))}
                  {const tagError = $derived(bookTagErrors[book.id])}
                  <div
                    data-book-tags-section={book.id}
                    class="min-w-0"
                  >
                    <div class="flex flex-wrap items-center gap-1.5">
                      {#each bookTags as tag (tag)}
                        <span
                          data-book-tag-chip={tag}
                          class="inline-flex items-center gap-1 rounded-container bg-surface-500/10 px-2 py-0.5 text-xs font-medium text-surface-900-100"
                        >
                          <Tag size={11} class="shrink-0 text-surface-700-300" aria-hidden="true" />
                          <span>{tag}</span>
                          <button
                            type="button"
                            data-remove-book-tag={`${book.id}:${tag}`}
                            aria-label={`Remove ${tag} tag from ${book.title}`}
                            disabled={tagsPending}
                            class="focus-ring -mr-0.5 inline-flex size-6 items-center justify-center rounded text-surface-700-300 transition-colors hover:text-surface-950-50 disabled:opacity-50"
                            onclick={() => void handleRemoveBookTag(book, tag)}
                          >
                            <X size={12} aria-hidden="true" />
                          </button>
                        </span>
                      {/each}
                      {#if !tagsEditorOpen && bookTags.length < MAX_PERSONAL_TAGS}
                        <button
                          type="button"
                          data-add-book-tag={book.id}
                          disabled={tagsPending}
                          class="focus-ring inline-flex min-h-7 items-center gap-1 rounded-lg border border-dashed border-surface-400-600 px-2 py-0.5 text-xs font-medium text-surface-700-300 transition-colors hover:border-primary-500 hover:text-surface-950-50 disabled:opacity-50"
                          aria-label={`Add tag to ${book.title}`}
                          onclick={() => void openBookTagsEditor(book)}
                        >
                          <Plus size={12} aria-hidden="true" />
                          <span>Add tag</span>
                        </button>
                      {/if}
                    </div>
                    {#if tagsEditorOpen}
                      <form
                        novalidate
                        data-book-tags-form={book.id}
                        class="mt-2 rounded-container bg-surface-500/10 p-2.5"
                        onsubmit={(event) => {
                          event.preventDefault();
                          void submitBookTagAdd(book);
                        }}
                      >
                        <FormField
                          id={`book-tag-input-${book.id}`}
                          label={`Add a personal tag for ${book.title}`}
                          labelClass="sr-only"
                          class="grid gap-1"
                          error={tagError}
                          errorRole="alert"
                          errorClass="text-xs font-medium leading-4 text-error-700-300"
                        >
                          {#snippet children(field)}
                            <input
                              {...field}
                              type="text"
                              list="shortlist-tag-suggestions"
                              maxlength={MAX_PERSONAL_TAG_LENGTH}
                              placeholder="Add a tag…"
                              value={tagInputValue}
                              readonly={tagsPending}
                              aria-busy={tagsPending}
                              onkeydown={(event) => {
                                if (event.key === "Escape" && !tagsPending) {
                                  event.preventDefault();
                                  void closeBookTagsEditor(book.id);
                                }
                              }}
                              oninput={(event) => {
                                if (tagsPending) return;
                                bookTagInputs = {
                                  ...bookTagInputs,
                                  [book.id]: (event.currentTarget as HTMLInputElement).value,
                                };
                                clearBookTagError(book.id);
                              }}
                              class="input min-h-9 w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
                            />
                          {/snippet}
                        </FormField>
                        <div class="mt-2 flex flex-wrap items-center justify-end gap-1.5">
                          <button
                            type="button"
                            class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                            data-cancel-book-tag={book.id}
                            disabled={tagsPending}
                            onclick={() => void closeBookTagsEditor(book.id)}
                          >Cancel</button>
                          <button
                            type="submit"
                            class="btn btn-xs btn-reflow min-h-8 preset-filled-primary-500"
                            data-save-book-tag={book.id}
                            disabled={tagsPending}
                            aria-busy={tagsPending}
                          >Save</button>
                        </div>
                      </form>
                    {:else if tagError}
                      <p role="alert" class="mt-1 text-xs font-medium leading-4 text-error-700-300">{tagError}</p>
                    {/if}
                  </div>
                {/if}
                  <CustomListPicker
                    target={{ kind: "candidate", id: book.id, title: book.title }}
                    lists={customLists}
                    {profileHeaders}
                    onListsChanged={() => loadCustomLists(true)}
                    onOpenList={(listId) => {
                      leaveBookDetails(() => openCustomListDetail(listId));
                    }}
                  />
                  <BookRelationshipsControl
                    target={{ kind: "candidate", id: book.id, title: book.title, author: book.author }}
                    relationships={bookRelationships}
                    {profileHeaders}
                    onRelationshipsChanged={() => loadBookRelationships()}
                    onNavigateToBook={(linked) => {
                      leaveBookDetails(() => navigateToLinkedBook(linked));
                    }}
                  />
                  <BookCompanionLinksControl
                    itemId={book.id}
                    scope="shortlist"
                    bookTitle={book.title}
                    links={book.companion_links ?? []}
                    {profileHeaders}
                    onLinksChange={(nextLinks) => {
                      bookCompanionLinkOverrides = {
                        ...bookCompanionLinkOverrides,
                        [book.id]: nextLinks,
                      };
                    }}
                  />
                </div>
                    </section>
                    <details class="group/tools border-t border-surface-300-700/50 pt-2" data-details-group>
                      <summary class="focus-ring flex min-h-11 cursor-pointer list-none items-center gap-3 rounded-base">
                        <h3 class="text-sm font-semibold text-surface-950-50">Your copy</h3>
                        <span class="truncate text-xs text-surface-700-300">Ownership, format, loans and shelf</span>
                        <ChevronDown size={16} class="ml-auto shrink-0 transition group-open/tools:rotate-180" aria-hidden="true" />
                      </summary>
                      <div class="pb-2 pt-2">
                  <div class="flex flex-wrap items-center gap-2 pt-1" data-book-owned-format-controls={book.id}>
                    <button
                      type="button"
                      data-book-owned-toggle={book.id}
                      aria-pressed={bookOwned}
                      aria-busy={bookMetaPending}
                      disabled={bookMetaPending}
                      aria-label={bookOwned
                        ? `Owned · Mark ${book.title} as not owned`
                        : `Mark ${book.title} as owned`}
                      class={`btn btn-xs btn-reflow min-h-9 ${
                        bookOwned
                          ? "preset-tonal-primary"
                          : "preset-tonal-surface"
                      }`}
                      onclick={() => void updateBookOwnedAndFormat(book, { owned: !bookOwned })}
                    >
                      {bookOwned ? "Owned" : "Not owned"}
                    </button>
                    <select
                      data-book-format-select={book.id}
                      aria-label={`Format for ${book.title}`}
                      disabled={bookMetaPending}
                      value={bookFormat}
                      onchange={(event) => {
                        const nextVal = (event.currentTarget as HTMLSelectElement).value;
                        void updateBookOwnedAndFormat(book, {
                          book_format: normalizeBookFormat(nextVal),
                        });
                      }}
                      class="select min-h-9 max-w-36 rounded-lg px-2 py-1 text-xs preset-tonal-surface"
                    >
                      <option value="">Format…</option>
                      {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                        <option value={opt.value}>{opt.label}</option>
                      {/each}
                    </select>
                    <BookLoanControls
                      itemId={book.id}
                      scope="shortlist"
                      bookTitle={book.title}
                      owned={bookOwned}
                      activeLoan={book.active_loan}
                      pending={pendingBookLoanIds.has(book.id)}
                      error={bookLoanErrors[book.id] ?? ""}
                      onSave={(input) => saveBookLoan(book, input)}
                      onReturn={() => returnBookLoan(book)}
                      onCheckoutHold={(input) => checkoutBookHold(book, input)}
                    />
                    <BookShelfAcquisitionControls
                      itemId={book.id}
                      scope="shortlist"
                      bookTitle={book.title}
                      shelfLocation={book.shelf_location}
                      acquisitionSource={book.acquisition_source}
                      acquiredAt={book.acquired_at}
                      purchasePrice={book.purchase_price}
                      replacementValue={book.replacement_value}
                      copyCondition={book.copy_condition}
                      inventoryStatus={book.inventory_status}
                      lastVerifiedAt={book.last_verified_at}
                      dispositionStatus={book.disposition_status}
                      deaccessionedAt={book.deaccessioned_at}
                      disposalProceeds={book.disposal_proceeds}
                      activeLoan={book.active_loan}
                      shelfDatalistId="shortlist-shelf-locations"
                      sourceDatalistId="shortlist-acquisition-sources"
                      pending={bookMetaPending}
                      onSave={(input: ShelfAcquisitionMetadata) =>
                        updateBookOwnedAndFormat(book, input)}
                      copies={book.copies ?? []}
                      copyCount={book.copy_count ?? (book.copies?.length ?? 0)}
                      bookFormat={bookFormat || null}
                      isbn={book.isbn13 ?? book.isbn10 ?? null}
                      workDdc={book.work_ddc ?? null}
                      workLcc={book.work_lcc ?? null}
                      effectiveDdc={book.ddc ?? null}
                      effectiveLcc={book.lcc ?? null}
                      effectiveCallNumber={book.call_number ?? null}
                      copiesPending={pendingBookCopyIds.has(book.id)}
                      copiesError={bookCopyErrors[book.id] ?? ""}
                      onCreateCopy={(input) => createBookCopy(book, input)}
                      onUpdateCopy={(copyId, input) => updateBookCopy(book, copyId, input)}
                      onPromoteCopy={(copyId) => promoteBookCopy(book, copyId)}
                      onDeleteCopy={(copyId) => deleteBookCopy(book, copyId)}
                    />
                  </div>
                <div class="mt-3">
                {@render bookCoverPicker()}
                </div>
                      </div>
                    </details>
                    <details class="group/tools border-t border-surface-300-700/50 pt-2" data-details-group>
                      <summary class="focus-ring flex min-h-11 cursor-pointer list-none items-center gap-3 rounded-base">
                        <h3 class="text-sm font-semibold text-surface-950-50">About this book</h3>
                        <span class="truncate text-xs text-surface-700-300">Mood, awards, credits, origin and citation</span>
                        <ChevronDown size={16} class="ml-auto shrink-0 transition group-open/tools:rotate-180" aria-hidden="true" />
                      </summary>
                      <div class="pb-2 pt-2">
                  <div class="mb-4 flex flex-wrap items-center gap-2">
                    <BookMoodPaceControls
                      itemId={book.id}
                      scope="shortlist"
                      bookTitle={book.title}
                      moods={book.moods ?? []}
                      pace={book.pace ?? null}
                      pending={bookMetaPending}
                      onSave={(input: BookMoodPaceMetadata) =>
                        updateBookOwnedAndFormat(book, input)}
                    />
                    <BookAwardControls
                      itemId={book.id}
                      scope="shortlist"
                      bookTitle={book.title}
                      awards={book.awards ?? []}
                      pending={pendingBookAwardIds.has(book.id)}
                      error={bookAwardErrors[book.id] ?? ""}
                      onCreate={(input) => createBookAward(book, input)}
                      onUpdate={(awardId, input) => updateBookAward(book, awardId, input)}
                      onDelete={(awardId) => deleteBookAward(book, awardId)}
                    />
                    <BookComponentsControl
                      itemId={book.id}
                      scope="shortlist"
                      bookTitle={book.title}
                      components={book.components ?? []}
                      pending={pendingBookComponentIds.has(book.id)}
                      error={bookComponentErrors[book.id] ?? ""}
                      onCreate={(input) => createBookComponent(book, input)}
                      onUpdate={(componentId, input) =>
                        updateBookComponent(book, componentId, input)}
                      onReorder={(orderedIds) =>
                        reorderBookComponents(book, orderedIds)}
                      onDelete={(componentId) =>
                        deleteBookComponent(book, componentId)}
                    />
                    <CopyCitationControl
                      book={book}
                      controlId={`shortlist-${book.id}`}
                      onSuccess={announceActionSuccess}
                      onError={announceActionError}
                    />
                  </div>
                  <div
                    class="grid grid-cols-1 gap-3 sm:grid-cols-2"
                    data-book-contributor-controls={book.id}
                  >
                    <label class="block min-w-0 text-xs font-medium text-surface-700-300">
                      <span>Narrator</span>
                      <input
                        type="text"
                        data-book-narrator-input={book.id}
                        aria-label={`Narrator for ${book.title}`}
                        maxlength={MAX_CONTRIBUTOR_CREDIT_LENGTH}
                        disabled={bookMetaPending}
                        value={book.narrator ?? ""}
                        onchange={(event) => {
                          const nextVal = normalizeContributorCredit(
                            (event.currentTarget as HTMLInputElement).value,
                          );
                          if (nextVal === normalizeContributorCredit(book.narrator)) return;
                          void updateBookOwnedAndFormat(book, { narrator: nextVal });
                        }}
                        onkeydown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            (event.currentTarget as HTMLInputElement).blur();
                          }
                        }}
                        class="input mt-1 w-full min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                    </label>
                    <label class="block min-w-0 text-xs font-medium text-surface-700-300">
                      <span>Translator</span>
                      <input
                        type="text"
                        data-book-translator-input={book.id}
                        aria-label={`Translator for ${book.title}`}
                        maxlength={MAX_CONTRIBUTOR_CREDIT_LENGTH}
                        disabled={bookMetaPending}
                        value={book.translator ?? ""}
                        onchange={(event) => {
                          const nextVal = normalizeContributorCredit(
                            (event.currentTarget as HTMLInputElement).value,
                          );
                          if (nextVal === normalizeContributorCredit(book.translator)) return;
                          void updateBookOwnedAndFormat(book, { translator: nextVal });
                        }}
                        onkeydown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            (event.currentTarget as HTMLInputElement).blur();
                          }
                        }}
                        class="input mt-1 w-full min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                    </label>
                    {#if showBookAudioDuration}
                      <label class="block min-w-0 text-xs font-medium text-surface-700-300">
                        <span>Audio duration</span>
                        <input
                          type="text"
                          data-book-audio-minutes-input={book.id}
                          aria-label={`Audio duration for ${book.title}`}
                          placeholder="Duration (e.g. 12h 30m)…"
                          maxlength={32}
                          disabled={bookMetaPending}
                          value={formatAudioDuration(book.audio_minutes)}
                          onchange={(event) => {
                            const inputEl = event.currentTarget as HTMLInputElement;
                            const parsed = parseAudioDurationInput(inputEl.value);
                            if (!parsed.ok) {
                              bookMetadataErrors = {
                                ...bookMetadataErrors,
                                [book.id]: parsed.message,
                              };
                              return;
                            }
                            if (book.id in bookMetadataErrors) {
                              const nextErrors = { ...bookMetadataErrors };
                              delete nextErrors[book.id];
                              bookMetadataErrors = nextErrors;
                            }
                            if (parsed.value === normalizeAudioMinutes(book.audio_minutes)) {
                              inputEl.value = formatAudioDuration(parsed.value);
                              return;
                            }
                            inputEl.value = formatAudioDuration(parsed.value);
                            void updateBookOwnedAndFormat(book, {
                              audio_minutes: parsed.value,
                            });
                          }}
                          onkeydown={(event) => {
                            if (event.key === "Enter") {
                              event.preventDefault();
                              (event.currentTarget as HTMLInputElement).blur();
                            }
                          }}
                          class="input mt-1 w-full focus-ring min-h-9 rounded-lg px-2.5 py-1 text-xs tabular-nums preset-tonal-surface"
                        />
                      </label>
                    {/if}
                    <label class="block min-w-0 text-xs font-medium text-surface-700-300">
                      <span>Recommended by</span>
                      <input
                        type="text"
                        list="shortlist-recommenders"
                        data-book-recommended-by-input={book.id}
                        aria-label={`Recommended by for ${book.title}`}
                        maxlength={MAX_RECOMMENDED_BY_LENGTH}
                        disabled={bookMetaPending}
                        value={book.recommended_by ?? ""}
                        onchange={(event) => {
                          const nextVal = normalizeRecommendedBy(
                            (event.currentTarget as HTMLInputElement).value,
                          );
                          if (nextVal === normalizeRecommendedBy(book.recommended_by)) return;
                          void updateBookOwnedAndFormat(book, { recommended_by: nextVal });
                        }}
                        onkeydown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            (event.currentTarget as HTMLInputElement).blur();
                          }
                        }}
                        class="input mt-1 w-full min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                    </label>
                  </div>
                  <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <label class="block min-w-0 text-xs font-medium text-surface-700-300">
                      <span>Original language</span>
                      <input
                        type="text"
                        list="bookward-languages"
                        data-book-language-input={book.id}
                        aria-label={`Original language for ${book.title}`}
                        maxlength={MAX_ORIGINAL_LANGUAGE_LENGTH}
                        disabled={bookMetaPending}
                        value={book.original_language ?? ""}
                        onchange={(event) => {
                          const inputEl = event.currentTarget as HTMLInputElement;
                          const nextVal = normalizeOriginalLanguage(inputEl.value);
                          inputEl.value = nextVal ?? "";
                          if (nextVal === normalizeOriginalLanguage(book.original_language)) return;
                          void updateBookOwnedAndFormat(book, { original_language: nextVal });
                        }}
                        onkeydown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            (event.currentTarget as HTMLInputElement).blur();
                          }
                        }}
                        class="input mt-1 w-full min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                    </label>
                    <label class="block min-w-0 text-xs font-medium text-surface-700-300">
                      <span>Country</span>
                      <input
                        type="text"
                        list="bookward-countries"
                        data-book-country-input={book.id}
                        aria-label={`Country for ${book.title}`}
                        maxlength={MAX_COUNTRY_LENGTH}
                        disabled={bookMetaPending}
                        value={book.country ?? ""}
                        onchange={(event) => {
                          const inputEl = event.currentTarget as HTMLInputElement;
                          const nextVal = normalizeCountry(inputEl.value);
                          inputEl.value = nextVal ?? "";
                          if (nextVal === normalizeCountry(book.country)) return;
                          void updateBookOwnedAndFormat(book, { country: nextVal });
                        }}
                        onkeydown={(event) => {
                          if (event.key === "Enter") {
                            event.preventDefault();
                            (event.currentTarget as HTMLInputElement).blur();
                          }
                        }}
                        class="input mt-1 w-full min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
                      />
                    </label>
                  </div>
                  {#if bookMetaError}
                    <p role="alert" class="text-xs font-medium leading-4 text-error-700-300">{bookMetaError}</p>
                  {/if}
                      </div>
                    </details>
                {/if}
                  </BookDetailsModal>
                {/if}
              </div>
                  </article>
            </div>
          {:else}
            {#if viewUnhydratedLoading}<div class="card col-span-full flex min-h-48 items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-sm text-surface-700-300" aria-busy="true">
                <RefreshCw size={17} class="animate-spin" />{view === "decisions" ? "Loading past decisions…" : view === "saved" ? "Loading your shortlist…" : "Loading recommendations…"}
              </div>
            {:else if viewHydrationError}<div class="card col-span-full flex min-h-48 flex-col items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-center">
                <InlineAlert message={viewHydrationError} />
                <button type="button" data-slice-retry={viewHydrationTarget} class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" onclick={() => retrySliceHydration(viewHydrationTarget)}><RefreshCw size={14} /> Try again</button>
              </div>
            {:else if viewInitialLoading}<div class="card col-span-full flex min-h-48 items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-sm text-surface-700-300" aria-busy="true">
                <RefreshCw size={17} class="animate-spin" />{view === "decisions" ? "Loading past decisions…" : view === "saved" ? "Searching your shortlist…" : viewHasFilter ? "Searching recommendations…" : "Loading recommendations…"}
              </div>
            {:else if viewHasMoreBooks}
              {#if !viewPaginationError}<div class="card col-span-full flex min-h-48 flex-col items-center justify-center gap-2 bg-surface-50-950/60 p-8 text-center">
                  <h2 class="text-reflow text-lg font-semibold text-surface-950-50">{view === "decisions" ? (decisionFilter === "waiting" ? "More waiting books available" : decisionFilter === "rejected" ? "More passed books available" : decisionFilter === "dnf" ? "More did not finish books available" : "More past decisions available") : view === "saved" ? "More matching shortlist books available" : viewHasFilter ? "More matching recommendations available" : "More recommendations available"}</h2>
                  <p class="max-w-md text-sm leading-6 text-surface-700-300">{view === "decisions" ? "You cleared this loaded page. Load the next page of decisions below to keep browsing." : view === "saved" ? "You cleared this loaded page. Load the next page of shortlist results below to keep browsing." : "You cleared this loaded page. Load the next page of recommendations below to keep browsing."}</p>
                </div>{/if}
            {:else if viewEmptyError}<div class="card col-span-full flex min-h-48 flex-col items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-center">
                <InlineAlert message={viewEmptyError} />
                <button
                  type="button"
                  data-empty-view-retry={view}
                  class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                  onclick={(event) => {
                    if (
                      (view === "discover" && (discoverSessionStarting || discoverLoading)) ||
                      (view === "decisions" && decisionsLoading) ||
                      (view === "saved" && (savedSemanticLoading || savedSemanticPending))
                    ) {
                      event.preventDefault();
                      return;
                    }
                    if (view === "decisions") reloadQueriedDecisions();
                    else if (view === "saved") retrySavedSemantic();
                    else void retryDiscover();
                  }}
                  aria-disabled={view === "discover" ? discoverSessionStarting || discoverLoading : view === "decisions" ? decisionsLoading : view === "saved" ? savedSemanticLoading || savedSemanticPending : false}
                  aria-busy={view === "discover" ? discoverSessionStarting || discoverLoading : view === "decisions" ? decisionsLoading : view === "saved" ? savedSemanticLoading || savedSemanticPending : false}
                ><RefreshCw size={14} class={(view === "discover" && (discoverSessionStarting || discoverLoading)) || (view === "decisions" && decisionsLoading) || (view === "saved" && (savedSemanticLoading || savedSemanticPending)) ? "animate-spin" : ""} aria-hidden="true" /> Try again</button>
              </div>
            {:else if !(view === "decisions" && decisionFilter === "dnf" && (importedDnfLoading || Boolean(importedDnfError) || filteredImportedDnfItems.length > 0))}<div in:scale={{ duration: motionDuration(260) }} class="card col-span-full flex min-h-72 flex-col items-center justify-center gap-4 border-dashed bg-surface-50-950/60 p-8 text-center">
                <span class="grid size-14 place-items-center rounded-full preset-tonal-primary">
                  {#if view === "discover" && !viewHasFilter && !digestRequested && !digestVisible && isPreparingDiscover}
                    <RefreshCw size={24} class="animate-spin" />
                  {:else}
                    <BookOpen size={24} />
                  {/if}
                </span>
                <div>
                  {#if view === "discover" && hasActiveDiscoverSimilar && discoverSimilarAnchor?.cache_status === "cached" && !(viewAuthorFamiliarity === "followed_authors" && followedAuthors.length === 0)}
                    <h2 class="text-reflow text-lg font-semibold text-surface-950-50">No similar books found</h2>
                    <p class="mt-1 max-w-md text-sm leading-6 text-surface-700-300">
                      {#if activeNegativeSimilarSeeds.length > 0}
                        Try removing a book from “Less like” or clearing the filters.
                      {:else}
                        Try a different book or list, or clear the filters to see more recommendations.
                      {/if}
                    </p>
                  {:else}
                    <h2 class="text-reflow text-lg font-semibold text-surface-950-50">{view === "saved" && shortlistTotalCount === 0 ? "Your shortlist is empty" : (view === "discover" || view === "saved") && viewAuthorFamiliarity === "followed_authors" && followedAuthors.length === 0 ? "No followed authors yet" : view === "saved" && viewHasFilter ? "No shortlist books match these filters" : view === "discover" && hasActiveDiscoverSimilar && discoverSimilarAnchor?.cache_status === "uncached" ? (discoverSimilarAnchor.entity_type === "list" && discoverSimilarAnchor.total_seed_count === 0 ? "Personal list is empty" : "Similarity data is not cached yet") : view === "discover" && hasActiveDiscoverSimilar && discoverSimilarAnchor?.cache_status === "not_found" ? (discoverSimilarAnchor.entity_type === "list" ? "Personal list not found" : "Anchor book not found") : viewHasFilter ? "No books match these filters" : view === "decisions" && decisionFilter === "waiting" ? "No books are waiting" : view === "decisions" && decisionFilter === "rejected" ? "No passed books" : view === "decisions" && decisionFilter === "dnf" ? "No did not finish books" : view === "decisions" ? "No past decisions" : digestPeriodRequested ? "No unread digest picks left" : digestVisible ? "No digest picks yet" : emptyDiscoverState === "preparing_score" ? "Preparing recommendations" : emptyDiscoverState === "preparing_scan" ? (hasPriorDiscoverActivity ? "Scanning your feeds" : "Scanning starter feeds") : emptyDiscoverState === "cold_start" ? "Set up your recommendations" : "You are all caught up"}</h2>
                    <p class="mt-1 max-w-md text-sm leading-6 text-surface-700-300">{view === "saved" && shortlistTotalCount === 0 ? "Shortlist a recommendation when one catches your eye." : (view === "discover" || view === "saved") && viewAuthorFamiliarity === "followed_authors" && followedAuthors.length === 0 ? "Follow favorite authors from More options on any Discover book card, or from Top authors in Reading History, to track their releases here." : view === "saved" && viewHasFilter ? "Change the shortlist search or genre filter to see your saved books." : view === "discover" && hasActiveDiscoverSimilar && discoverSimilarAnchor?.cache_status === "uncached" ? (discoverSimilarAnchor.entity_type === "list" ? (discoverSimilarAnchor.total_seed_count === 0 ? `${discoverSimilarAnchor.title || "This personal list"} has no books yet. Add books from your Shortlist or Reading History, or clear the similar filter to return to Discover.` : `Bookward has not cached embeddings for any books in ${discoverSimilarAnchor.title || "this personal list"} under the active embedding model yet. Run scoring or clear the similar filter to return to Discover.`) : `Bookward has not cached an embedding for ${discoverSimilarAnchor.title || "this book"} under the active embedding model yet. Run scoring or check back once scoring finishes.`) : view === "discover" && hasActiveDiscoverSimilar && discoverSimilarAnchor?.cache_status === "not_found" ? (discoverSimilarAnchor.entity_type === "list" ? "That personal list is no longer available. Clear the similar filter to return to Discover." : "That book is no longer available in your library or catalog. Clear the similar filter to return to Discover.") : viewHasFilter ? (view === "discover" && hasActiveDiscoverSimilar ? "Try clearing the search, genre, source, or similar filter to see more books." : view === "discover" && activeDiscoverSource ? "Change the search, genre, or source filter to see more books." : "Change the search or genre filter to see more books.") : view === "decisions" && decisionFilter === "waiting" ? "Snooze a book and it waits here until its return date." : view === "decisions" && decisionFilter === "rejected" ? "Books you pass on will appear here." : view === "decisions" && decisionFilter === "dnf" ? "Books you mark as Did not finish—or import from a tracker's did-not-finish shelf—will appear here." : view === "decisions" ? "Books you pass on, set aside for later, or mark as Did not finish will appear here." : digestPeriodRequested ? "You have already acted on the books from this digest, or open View all to browse Discover." : digestVisible ? "The next digest will appear here when a new book clears your match threshold." : emptyDiscoverState === "preparing_score" ? (hasPriorDiscoverActivity ? "Bookward is scoring your catalog books in the background. Recommendations will appear here automatically." : "Bookward is scoring your catalog books to starter rankings in the background. Import reading history in Settings anytime for personalized matches.") : emptyDiscoverState === "preparing_scan" ? (hasPriorDiscoverActivity ? "Bookward is scanning your enabled book feeds and auditing new candidates in the background. Picks will appear here automatically." : "Bookward is scanning starter book feeds in the background. Import a CSV or TSV library export or add a Goodreads shelf feed in Settings to personalize rankings.") : emptyDiscoverState === "cold_start" ? "Import a CSV or TSV library export or connect a Goodreads shelf feed in Settings to personalize rankings, or manage your book feeds in Sources." : "Refresh your sources or check back when your next set of books is ready."}</p>
                  {/if}
                </div>
                {#if view === "saved" && shortlistTotalCount === 0}<button in:fly={{ y: 8, duration: motionDuration(220) }} type="button" class="btn btn-reflow preset-filled-primary-500" onclick={() => go("discover")}>Browse recommendations <ArrowRight size={16} /></button>{/if}
                {#if viewHasFilter && !(view === "saved" && shortlistTotalCount === 0)}
                  <div class="flex min-w-0 max-w-full flex-wrap items-center justify-center gap-3">
                    <button
                      type="button"
                      data-clear-filters
                      class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                      onclick={() => clearFiltersForView(view)}
                    >
                      Clear filters
                    </button>
                    {#if (view === "discover" || view === "saved") && viewAuthorFamiliarity === "followed_authors" && followedAuthors.length === 0}
                      <button
                        type="button"
                        data-empty-followed-history
                        class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                        onclick={() => {
                          decisionFilter = "read";
                          go("decisions");
                        }}
                      >
                        Browse Top authors in History
                      </button>
                      <button
                        type="button"
                        data-empty-followed-settings
                        class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                        onclick={goToFollowedAuthorsSettings}
                      >
                        Manage in Settings
                      </button>
                    {/if}
                    {#if view === "discover" && !digestVisible && activeDiscoverSource && (Boolean(viewSearch.trim()) || viewIncludedGenres.length > 0)}
                      <button
                        type="button"
                        data-show-all-sources
                        class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                        onclick={() => selectDiscoverSource(null)}
                      >
                        Show all sources
                      </button>
                    {/if}
                  </div>
                {/if}
                {#if view === "discover" && !viewHasFilter && !digestVisible && !effectiveDiscoverHasMore && !discoverLoadError}
                  {#if !hasPriorDiscoverActivity}
                    <div class="flex min-w-0 max-w-full flex-wrap items-center justify-center gap-3">
                      <button type="button" class="btn btn-reflow min-h-11 preset-filled-primary-500" onclick={goToCsvImportSettings}>
                        <Upload size={15} /> Import reading history
                      </button>
                      <button type="button" class="btn btn-reflow min-h-11 preset-tonal-surface" onclick={() => go("sources")}>
                        <Compass size={15} /> Manage sources
                      </button>
                      {#if !isPreparingDiscover}
                        <form method="POST" action="?/runSync" {@attach enhance(setPending("sync"))}>
                          <ProfileField profileId={data.user?.profile_id} view={activeView} />
                          <button type="submit" class="btn btn-reflow min-h-11 preset-tonal-surface" aria-disabled={isPending("sync")} aria-busy={isPending("sync")}>
                            {#if isPending("sync")}<RefreshCw size={15} class="animate-spin" />{:else}<RefreshCw size={15} />{/if} Scan feeds
                          </button>
                        </form>
                      {/if}
                    </div>
                  {:else if isPreparingDiscover}
                    <button type="button" class="btn btn-reflow min-h-11 preset-tonal-surface" onclick={() => go("sources")}>
                      <Compass size={15} /> View sources
                    </button>
                  {:else}
                    <form method="POST" action="?/runSync" {@attach enhance(setPending("sync"))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <button type="submit" class="btn btn-reflow preset-filled-primary-500" aria-disabled={isPending("sync")} aria-busy={isPending("sync")}>
                        {#if isPending("sync")}<RefreshCw size={15} class="animate-spin" />{:else}<RefreshCw size={15} />{/if} Refresh recommendations
                      </button>
                    </form>
                  {/if}
                {/if}
              </div>{/if}{/each}
          {#if viewShowDiscoverFooter && !digestVisible}
            <DiscoverLoadMoreFooter
              observeEnabled={hasMoreDiscoverBooks && !discoverQueryPending && !discoverSessionStarting && !hasUncommittedBookStatusOverrides && !hasPendingMuteAuthor}
              loading={discoverLoading || discoverSessionStarting}
              error={discoverLoadError}
              resetKey={`${discoverViewVisibleBooks.length}:${hasActiveDiscoverFilter ? filteredDiscoverOffset : unfilteredDiscoverOffset}`}
              onLoadMore={() => (discoverLoadError ? void retryDiscover() : void loadMoreDiscover())}
            />
          {:else if view === "discover" && viewVisibleBooks.length > 0 && discoverLoadError}
            <div class="col-span-full flex flex-col items-center gap-2 pt-1">
              <InlineAlert message={discoverLoadError} />
              <button
                type="button"
                data-discover-footer-retry
                class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                onclick={(event) => {
                  if (discoverSessionStarting || discoverLoading) {
                    event.preventDefault();
                    return;
                  }
                  retryDiscover();
                }}
                aria-disabled={discoverSessionStarting || discoverLoading}
                aria-busy={discoverSessionStarting || discoverLoading}
              >
                <RefreshCw
                  size={14}
                  class={discoverSessionStarting || discoverLoading ? "animate-spin" : ""}
                  aria-hidden="true"
                />
                Try again
              </button>
            </div>
          {/if}
          {#if viewShowDecisionFooter}<div data-pagination-footer class="col-span-full flex flex-col items-center gap-2 pt-1">
              <InlineAlert message={decisionsLoadError} />
              <button type="button" class="btn btn-sm btn-reflow preset-tonal-secondary" onclick={() => loadMoreDecisions()} aria-disabled={decisionsLoading} aria-busy={decisionsLoading}>
                {#if decisionsLoading}<RefreshCw size={14} class="animate-spin" />{:else if decisionsLoadError}<RefreshCw size={14} />{:else}<ArrowRight size={14} />{/if} {decisionsLoadError ? "Try again" : "Load more decisions"}
              </button>
            </div>{/if}
          {#if viewShowSavedSemanticFooter}<div data-pagination-footer class="col-span-full flex flex-col items-center gap-2 pt-1">
              <InlineAlert message={savedSemanticError} />
              <button
                type="button"
                class="btn btn-sm btn-reflow preset-tonal-secondary"
                onclick={(event) => {
                  if (savedSemanticLoading || savedSemanticPending) {
                    event.preventDefault();
                    return;
                  }
                  void loadMoreSavedSemantic();
                }}
                aria-disabled={savedSemanticLoading || savedSemanticPending}
                aria-busy={savedSemanticLoading || savedSemanticPending}
              >
                {#if savedSemanticLoading}<RefreshCw size={14} class="animate-spin" />{:else if savedSemanticError}<RefreshCw size={14} />{:else}<ArrowRight size={14} />{/if} {savedSemanticError ? "Try again" : "Load more shortlist results"}
              </button>
            </div>{/if}
        </section>
        {#if view === "decisions" && decisionFilter === "dnf"}
          {#if importedDnfLoading}
            <section
              class={viewVisibleBooks.length > 0 ? "mt-8 border-t border-surface-300-700/60 pt-8" : "mt-2"}
              aria-label="Imported from trackers"
              aria-busy="true"
              data-imported-dnf-section
            >
              <div class="card flex min-h-24 items-center justify-center gap-3 bg-surface-50-950/60 p-6 text-sm text-surface-700-300">
                <RefreshCw size={16} class="animate-spin" aria-hidden="true" />
                Loading imported did not finish books…
              </div>
            </section>
          {:else if importedDnfError}
            <section
              class={viewVisibleBooks.length > 0 ? "mt-8 border-t border-surface-300-700/60 pt-8" : "mt-2"}
              aria-label="Imported from trackers"
              data-imported-dnf-section
            >
              <div class="card flex flex-col items-center justify-center gap-3 bg-surface-50-950/60 p-6 text-center">
                <InlineAlert message={importedDnfError} />
                <button
                  type="button"
                  data-imported-dnf-retry
                  class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                  onclick={() => void loadImportedDnfItems(true)}
                ><RefreshCw size={14} aria-hidden="true" /> Try again</button>
              </div>
            </section>
          {:else if filteredImportedDnfItems.length > 0}
            <section
              class={viewVisibleBooks.length > 0 ? "mt-8 border-t border-surface-300-700/60 pt-8" : "mt-2"}
              aria-label="Imported from trackers"
              data-imported-dnf-section
            >
              <div class="mb-4">
                <h2 class="text-reflow text-lg font-semibold text-surface-950-50">
                  Imported from trackers ({filteredImportedDnfItems.length})
                </h2>
                <p class="mt-1 text-sm leading-6 text-surface-700-300">
                  Synced read-only from your reading trackers and hidden from Discover.
                </p>
              </div>
              <ul class="card divide-y divide-surface-200-800 border border-surface-300-700/60 preset-filled-surface-50-950 overflow-hidden">
                {#each filteredImportedDnfItems as shelfItem (shelfItem.id)}
                  {const trackerLabel = $derived(shelfItem.source_label || formatReadingSourceProvider(shelfItem.source))}
                  <li
                    data-imported-dnf-item={shelfItem.id}
                    class="flex flex-wrap items-center justify-between gap-3 px-5 py-4"
                  >
                    <div class="min-w-0 flex-1">
                      <p class="text-reflow font-semibold text-surface-950-50">{shelfItem.title}</p>
                      <p class="text-reflow text-sm text-surface-700-300">
                        {shelfItem.author}{shelfItem.additional_authors ? `, ${shelfItem.additional_authors}` : ""}
                      </p>
                    </div>
                    <span class="badge shrink-0 preset-tonal-surface">{trackerLabel}</span>
                  </li>
                {/each}
              </ul>
            </section>
          {/if}
        {/if}
        {:else if ReadingHistoryPanelComponent}
          {const ReadingHistoryPanel = $derived(ReadingHistoryPanelComponent)}
          {#if authorModalChunkError && authorModalChunkErrorTarget}
            <div class="mb-4 flex flex-wrap items-center justify-between gap-2" data-author-modal-chunk-error>
              <InlineAlert message={authorModalChunkError} />
              <button
                type="button"
                class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                onclick={retryAuthorBacklistModal}
              >
                <RefreshCw size={14} aria-hidden="true" /> Try again
              </button>
            </div>
          {/if}
          <ReadingHistoryPanel
            cacheKey={readingHistoryCacheKey}
            {sessionKey}
            isOpen={activeView === "decisions" && decisionFilter === "read"}
            serverHistory={workspaceHistory}
            {decisionsSearch}
            bind:visibleCount={readingHistoryVisibleCount}
            bind:statusMessage={readingHistoryStatusMessage}
            bind:immediate={readingHistoryImmediate}
            {todayIsoDate}
            {browserTimeZone}
            onRefreshToday={refreshLocalToday}
            {profileHeaders}
            scoreRefreshVersion={readingHistoryScoreRefreshVersion}
            {announceActionSuccess}
            {announceActionError}
            onHistoryItemRated={handleHistoryItemRated}
            onHistoryItemDateChanged={handleHistoryItemDateChanged}
            onDuplicatesMerged={handleDuplicatesMerged}
            onRequestRemoveRead={openRemoveRead}
            onFindSimilar={(book) =>
              selectDiscoverSimilar({
                entityType: "read",
                entityId: book.id,
                title: book.title,
                author: book.author,
              })}
            onFindSimilarList={(list) =>
              selectDiscoverSimilar({
                entityType: "list",
                entityId: list.id,
                title: list.name,
              })}
            onOpenSeriesInView={openStartedSeriesInView}
            onDiscoverUnreadCountries={openUnreadCountriesInDiscover}
            onOpenAuthorModal={openAuthorBacklistModal}
            onOpenContributorModal={openContributorProfile}
            mutedSeries={workspaceProfile.muted_series ?? []}
            readingGoals={workspaceProfile.reading_goals ?? {}}
            readingChallenges={workspaceReadingChallenges}
            challengeShortlistBooks={workspaceChallengeShortlistBooks}
            onReadingChallengesUpdated={handleReadingChallengesUpdated}
            onSearchChallengePrompt={handleChallengePromptSearch}
            onOptimisticMuteSeries={optimisticMuteSeries}
            {externalLinkTemplates}
            onManageExternalLinks={goToExternalLinksSettings}
            onManageTags={goToPersonalTagsSettings}
            {followedAuthors}
            profileId={data.user?.profile_id}
            {activeView}
            {setPending}
            {isPending}
            optimisticFollowAuthor={(authorName) => optimisticFollowAuthor(authorName)}
            optimisticUnfollowAuthor={(key) => optimisticUnfollowAuthor(key)}
            beginScoreMutation={beginReaderScoreMutation}
            onScoreJobQueued={handleReaderScoreJobQueued}
            {customLists}
            {customListsLoading}
            {customListsError}
            onRefreshCustomLists={() => loadCustomLists(true)}
            {bookRelationships}
            onRefreshBookRelationships={() => loadBookRelationships()}
            {focusReadId}
            detailsNotice={transientNotice ? { id: transientNotice.id, message: transientNotice.message, isError: formIsError } : null}
            onReadFocused={() => (focusReadId = null)}
            onClearSearch={() => clearFiltersForView("decisions")}
            onNavigateToLinkedBook={navigateToLinkedBook}
            dnfDecisions={wrapUpDnfDecisions}
            decisionsHasMore={unfilteredDecisionsHasMore}
            shortlistBooks={workspaceShortlistBooks}
            shortlistCount={workspaceShortlistCount}
            shortlistLoaded={hydratedSlices.saved}
            duplicateReviewOpenRequestVersion={readingHistoryDuplicateOpenVersion}
            {savedFilterPresets}
            onSetSearch={(query) => {
              decisionsSearch = query;
            }}
          />
        {:else}
          <section
            aria-label="Read books"
            aria-busy={readingHistoryChunkError ? undefined : "true"}
            class="min-w-0"
          >
            {#if readingHistoryChunkError}
              <div
                class="card flex min-h-48 flex-col items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-center"
              >
                <InlineAlert message={readingHistoryChunkError} />
                <button
                  type="button"
                  data-chunk-retry="reading-history"
                  class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                  onclick={retryReadingHistoryPanel}
                >
                  <RefreshCw size={14} /> Try again
                </button>
              </div>
            {:else}
              <div
                class="card flex min-h-48 items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-sm text-surface-700-300"
                aria-busy="true"
              >
                <RefreshCw size={17} class="animate-spin" />Loading your read books…
              </div>
            {/if}
          </section>
        {/if}
      {/snippet}

      <StatusRegion
        message={shellRecommendationStatus.message}
        immediate={recommendationsImmediate}
        contextKey={activeView}
        announceOnMount={shellRecommendationStatus.loading}
      />
      <StatusRegion
        message={activeView === "decisions" && decisionFilter === "read" ? readingHistoryStatusMessage : ""}
        immediate={readingHistoryImmediate}
        contextKey={activeView === "decisions" ? "decisions-read" : activeView}
        announceOnMount={activeView === "decisions" && decisionFilter === "read" && readingHistoryStatusMessage === "Loading your read books…"}
      />
      <StatusRegion
        message={spotlightPickAnnouncement}
        immediate={true}
        contextKey={`shortlist-pick-${spotlightPickAnnouncementSeq}`}
        announceOnMount={true}
        paused={activeView !== "saved"}
      />
      <StatusRegion
        message={shortlistPositionAnnouncement}
        immediate={true}
        contextKey={`shortlist-position-${shortlistPositionAnnouncementSeq}`}
        announceOnMount={true}
        paused={activeView !== "saved"}
      />
      <StatusRegion
        message={shortlistChecklistAnnouncement}
        immediate={true}
        contextKey={`shortlist-checklist-${shortlistChecklistAnnouncementSeq}`}
        announceOnMount={true}
        paused={activeView !== "saved"}
      />
      <StatusRegion
        message={upcomingCalendarExporting ? "Preparing upcoming releases (.ics) calendar export…" : ""}
        immediate={true}
        contextKey={activeView}
        paused={activeView !== "discover" && activeView !== "saved"}
      />
      <!-- Layer each view in the same grid cell so fade intros/outros overlap instead of leaving a blank frame. -->
      <div class="grid min-h-[20rem] min-w-0">

        {#if activeView === "discover"}
          <div
            data-view="recommendations"
            class="col-start-1 row-start-1 min-w-0 w-full"
            in:fade={{ duration: motionDuration(420) }}
            out:fade={{ duration: motionDuration(420) }}
          >
            {@render recommendationView("discover")}
          </div>
        {:else if activeView === "saved"}
          <div
            data-view="recommendations"
            class="col-start-1 row-start-1 min-w-0 w-full"
            in:fade={{ duration: motionDuration(420) }}
            out:fade={{ duration: motionDuration(420) }}
          >
            {@render recommendationView("saved")}
          </div>
        {:else if activeView === "decisions"}
          <div
            data-view="recommendations"
            class="col-start-1 row-start-1 min-w-0 w-full"
            in:fade={{ duration: motionDuration(420) }}
            out:fade={{ duration: motionDuration(420) }}
          >
            {@render recommendationView("decisions")}
          </div>
        {:else if activeView === "sources"}
          <div
            data-view="sources"
            class="col-start-1 row-start-1 min-w-0 w-full"
            in:fade={{ duration: motionDuration(420) }}
            out:fade={{ duration: motionDuration(420) }}
          >
            {#if ResolvedSourcesView}
              {const SourcesView = $derived(ResolvedSourcesView)}
              <SourcesView
                {data}
                sources={workspaceSources}
                profile={workspaceProfile}
                {formState}
                {activeView}
                {restoreFenced}
                {defaultSourceEnabled}
                {activeSourceCount}
                {sourceEnabled}
                {optimisticDefaultToggle}
                {optimisticSourceToggle}
                {optimisticBulkSourceToggle}
                {setPending}
                {withPending}
                {isPending}
                {isSourceScanning}
                {announceActionError}
                onSourceEditSuccess={handleSourceEditSuccess}
                {librarrConnected}
                candidateStatusOverrides={checkedBookStatusOverrides}
                onOpenMarkRead={openMarkRead}
                onOpenLibrarrSearch={openLibrarrSearch}
                onBrowseSource={selectDiscoverSource}
                onNavigateView={go}
                {motionDuration}
                {motionDelay}
              />
            {:else}
              <section class="mb-6 min-w-0 max-w-2xl">
                <h1
                  tabindex="-1"
                  data-view-heading
                  class="text-reflow text-4xl font-semibold tracking-tight text-surface-950-50 sm:text-5xl"
                >
                  Sources.
                </h1>
              </section>
              {#if sourcesChunkError}
                <div
                  class="card flex min-h-48 flex-col items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-center"
                >
                  <InlineAlert message={sourcesChunkError} />
                  <button
                    type="button"
                    data-chunk-retry="sources"
                    class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                    onclick={retrySourcesView}
                  >
                    <RefreshCw size={14} /> Try again
                  </button>
                </div>
              {:else}
                <div
                  class="card flex min-h-48 items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-sm text-surface-700-300"
                  aria-busy="true"
                >
                  <RefreshCw size={17} class="animate-spin" />Loading sources…
                </div>
              {/if}
            {/if}
          </div>
        {:else}
          <div
            data-view="settings"
            class="col-start-1 row-start-1 min-w-0 w-full"
            in:fade={{ duration: motionDuration(420) }}
            out:fade={{ duration: motionDuration(420) }}
          >
            {#if ResolvedSettingsView}
              {const SettingsView = $derived(ResolvedSettingsView)}
              <SettingsView
                {data}
                profile={workspaceProfile}
                history={workspaceHistory}
                {formState}
                bind:backupStatus={workspaceBackupStatus}
                bind:catalogQuality={workspaceCatalogQuality}
                bind:hasLoadedCatalogQuality
                bind:digestDeliveries={workspaceDigestDeliveries}
                historyHydrated={hydratedSlices.history}
                historyHydrationError={sliceHydrationErrors.settings}
                onRetryHistoryHydration={() => retrySliceHydration("settings")}
                {activeView}
                {sessionKey}
                {readingHistoryCacheKey}
                {profileHeaders}
                {librarrUrl}
                {librarrConnected}
                {configuredLibrarrMediaType}
                {optimisticLibrarr}
                {revealedApiToken}
                bind:apiTokenCopyStatus
                {revealedFeedToken}
                bind:feedTokenCopyStatus
                {setPending}
                {isPending}
                onOptimisticUnmuteSeries={optimisticUnmuteSeries}
                onOptimisticMuteGenre={optimisticMuteGenre}
                onOptimisticUnmuteGenre={optimisticUnmuteGenre}
                onOptimisticAddContentWarning={optimisticAddContentWarning}
                onOptimisticRemoveContentWarning={optimisticRemoveContentWarning}
                onOptimisticSetContentWarningMode={optimisticSetContentWarningMode}
                {go}
                {announceActionSuccess}
                {announceActionError}
                onHistoryItemRated={handleHistoryItemRated}
                onRequestRemoveRead={openRemoveRead}
                onPersonalTagsMutated={handlePersonalTagsMutated}
                onOpenFindDuplicates={openFindDuplicatesInReadingHistory}
                beginScoreMutation={beginReaderScoreMutation}
                onScoreJobQueued={handleReaderScoreJobQueued}
                catalogAuditJobRunning={jobTrackerState.catalogAuditRunning}
                onCatalogAuditCompleted={handleCatalogAuditCompleted}
                {restoreFenced}
                {restoreFenceDetail}
                bind:activeTab={settingsTab}
                bind:backupRecoverySection
                onRegisterCatalogPoller={(controls) => {
                  catalogPollerControls = controls;
                }}
                {motionDuration}
                {motionDelay}
              />
            {:else}
              <section class="mb-6 min-w-0 max-w-2xl">
                <h1
                  tabindex="-1"
                  data-view-heading
                  class="text-reflow text-4xl font-semibold tracking-tight text-surface-950-50 sm:text-5xl"
                >
                  Settings.
                </h1>
              </section>
              {#if settingsChunkError}
                <div
                  class="card flex min-h-48 flex-col items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-center"
                >
                  <InlineAlert message={settingsChunkError} />
                  <button
                    type="button"
                    data-chunk-retry="settings"
                    class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                    onclick={retrySettingsView}
                  >
                    <RefreshCw size={14} /> Try again
                  </button>
                </div>
              {:else}
                <div
                  class="card flex min-h-48 items-center justify-center gap-3 bg-surface-50-950/60 p-8 text-sm text-surface-700-300"
                  aria-busy="true"
                >
                  <RefreshCw size={17} class="animate-spin" />Loading settings…
                </div>
              {/if}
            {/if}
          </div>
        {/if}
      </div>
    </div>
  </main>

  <nav
    class="sticky inset-x-0 bottom-0 z-40 mt-auto flex flex-wrap bg-surface-50-950/70 text-surface-950-50 backdrop-blur-xl pb-[env(safe-area-inset-bottom)] md:hidden"
    aria-label="Mobile navigation"
  >
    {#each navItems as item}{const Icon = $derived(item.icon)}<button
        type="button"
        class={`relative flex min-h-16 flex-1 flex-col items-center justify-center gap-1 px-0.5 py-1.5 text-xs disabled:pointer-events-none disabled:opacity-45 sm:px-1.5 ${activeView === item.id ? "font-semibold text-secondary-700-300" : "text-surface-800-200"}`}
        aria-current={activeView === item.id ? "page" : undefined}
        disabled={restoreFenced && item.id !== "settings"}
        onclick={() => go(item.id)}
        ><Icon
          size={19}
          strokeWidth={activeView === item.id ? 2.2 : 1.8}
        /><span class="flex max-w-full flex-wrap items-center justify-center gap-x-0.5">{item.shortLabel}{#if item.id === "saved"}<span class="badge badge-sm px-1 preset-tonal-secondary">{shortlistTotalCount}</span>{/if}</span>{#if activeView === item.id}<span
            in:scale={{ duration: motionDuration(150) }}
            out:fade={{ duration: motionDuration(90) }}
            class="absolute bottom-1 size-1 rounded-full preset-filled-secondary-500"
            aria-hidden="true"
          ></span>{/if}</button
      >{/each}
  </nav>
  {#if authorModalTarget && AuthorBacklistModalComponent}
    {const AuthorBacklistModal = $derived(AuthorBacklistModalComponent)}
    <AuthorBacklistModal
      open={Boolean(authorModalTarget)}
      role={authorModalTarget.role}
      author={authorModalTarget.author}
      authorKey={authorModalTarget.key ?? null}
      opener={authorModalOpener}
      profileId={data.user?.profile_id}
      {activeView}
      {profileHeaders}
      {followedAuthors}
      mutedAuthors={workspaceProfile.muted_authors ?? []}
      {setPending}
      {isPending}
      {announceActionError}
      optimisticFollowAuthor={(authorName) => optimisticFollowAuthor(authorName)}
      optimisticUnfollowAuthor={(key) => optimisticUnfollowAuthor(key)}
      optimisticMuteAuthor={(authorName) => optimisticMuteAuthorByName(authorName)}
      optimisticUnmuteAuthor={(key) => optimisticUnmuteAuthor(key)}
      {optimisticDecision}
      onFilterCurrentTab={
        activeView === "discover" || activeView === "saved" || activeView === "decisions"
          ? (authorName) =>
              leaveProfile(() => {
                if (
                  activeView === "discover" ||
                  activeView === "saved" ||
                  activeView === "decisions"
                ) {
                  setSearchForView(activeView, authorName);
                }
              })
          : undefined
      }
      onFilterInView={(target, name) => leaveProfile(() => filterAuthorInView(target, name))}
      onShortlistWorkAdded={(_candidate, alreadyShortlisted) => {
        if (!alreadyShortlisted) {
          workspaceShortlistCount += 1;
        }
        if (hydratedSlices.saved) {
          hydratedSlices = { ...hydratedSlices, saved: false };
        }
      }}
      onClose={closeAuthorBacklistModal}
    />
  {/if}
  {#if markReadBook && MarkReadModalComponent}
    {const MarkReadModal = $derived(MarkReadModalComponent)}
    <MarkReadModal
      book={markReadBook}
      initialHistorical={markReadInitialHistorical}
      bind:error={markReadError}
      bind:fieldErrors={markReadFieldErrors}
      opener={markReadOpener}
      {resolveMarkReadFallback}
      profileId={data.user?.profile_id}
      view={activeView}
      runId={markReadBook ? getBookAttributionRunId(markReadBook.id) : ""}
      onRefreshToday={refreshLocalToday}
      {isPending}
      getEpoch={() => discoverSession.getEpoch()}
      isModalOpen={() => markReadBook !== null}
      setPending={withPending}
      beginScoreMutation={beginReaderScoreMutation}
      startOptimistic={optimisticShortlistRead}
      {announceActionError}
      onMarkReadSuccess={handleMarkReadSuccess}
      flushTelemetry={() => telemetry.flush()}
      {motionDuration}
      onClose={closeMarkRead}
    />
  {/if}
  {#if librarrSearchOpen && LibrarrModalComponent}
    {const LibrarrModal = $derived(LibrarrModalComponent)}
    <LibrarrModal
      open={librarrSearchOpen}
      book={librarrSearchBook}
      searchTrigger={librarrSearchTrigger}
      configuredMediaType={configuredLibrarrMediaType}
      opener={librarrOpener}
      {resolveLibrarrFallback}
      profileId={data.user?.profile_id}
      view={activeView}
      {profileHeaders}
      getRunId={getBookAttributionRunId}
      {isPending}
      getEpoch={() => discoverSession.getEpoch()}
      isModalOpen={() => librarrSearchOpen}
      setPending={withPending}
      startOptimisticWaitlist={optimisticImport}
      flushTelemetry={() => telemetry.flush()}
      onBeforeWaitlistReload={handleBeforeLibrarrWaitlistReload}
      reloadWorkspace={runCoordinatedWorkspaceRefresh}
      onWaitlistSuccess={handleLibrarrWaitlistSuccess}
      {recordBookEvent}
      {announceActionSuccess}
      {announceActionError}
      onBookImported={handleLibrarrBookImported}
      onBulkFinished={flushLibrarrInvalidate}
      {motionDuration}
      {motionDelay}
      onClose={closeLibrarrSearch}
    />
  {/if}
  {#if removeReadItem && RemoveReadModalComponent}
    {const RemoveReadModal = $derived(RemoveReadModalComponent)}
    <RemoveReadModal
      item={removeReadItem}
      surface={removeReadSurface}
      nextFocusId={removeReadNextFocusId}
      bind:targetStatus={removeReadTargetStatus}
      bind:pending={removeReadPending}
      bind:error={removeReadError}
      goodreadsUrl={workspaceProfile.goodreads_url}
      bind:restoreFocus={removeReadRestoreFocus}
      opener={removeReadOpener}
      {profileHeaders}
      getEpoch={() => discoverSession.getEpoch()}
      beginScoreMutation={beginReaderScoreMutation}
      onScoreJobQueued={handleReaderScoreJobQueued}
      onDeleted={handleRemoveReadDeleted}
      {announceActionSuccess}
      onAfterDeleteRefresh={refreshAfterRemoveRead}
      {isFocusLost}
      onClose={closeRemoveRead}
    />
  {/if}
  {#if LibrarySearchModalComponent}
    {const LibrarySearchModal = $derived(LibrarySearchModalComponent)}
    <LibrarySearchModal
      open={librarySearchOpen}
      opener={librarySearchOpener}
      {profileHeaders}
      onClose={closeLibrarySearch}
      onSelect={handleLibrarySearchSelect}
    />
  {/if}
</div>

<style>
  /* Two lines set the card's height; any spare height shows more, 1.5rem per line. */
  .synopsis-fill {
    container-type: size;
  }

  @container (min-height: 4.5rem) {
    .synopsis-fill > p {
      -webkit-line-clamp: 3;
      line-clamp: 3;
    }
  }

  @container (min-height: 6rem) {
    .synopsis-fill > p {
      -webkit-line-clamp: 4;
      line-clamp: 4;
    }
  }

  @container (min-height: 7.5rem) {
    .synopsis-fill > p {
      -webkit-line-clamp: 5;
      line-clamp: 5;
    }
  }

  @container (min-height: 9rem) {
    .synopsis-fill > p {
      -webkit-line-clamp: 6;
      line-clamp: 6;
    }
  }

  @container (min-height: 10.5rem) {
    .synopsis-fill > p {
      -webkit-line-clamp: 7;
      line-clamp: 7;
    }
  }

  @container (min-height: 12rem) {
    .synopsis-fill > p {
      -webkit-line-clamp: 8;
      line-clamp: 8;
    }
  }
</style>
