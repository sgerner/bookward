<script lang="ts">
  import { applyAction, deserialize, enhance, type SubmitFunction } from "$app/forms";
  import { fallbackBackupStatus, type BackupStatus } from "#lib/backup-status.js";
  import { goto, refreshAll } from "$app/navigation";
  import { page } from "$app/state";
  import { onMount, tick, untrack } from "svelte";
  import { flip } from "svelte/animate";
  import { fade, fly, scale, slide } from "svelte/transition";
  import {
    ArrowRight,
    Bell,
    BookOpen,
    Bookmark,
    Check,
    ChevronDown,
    CircleQuestionMark,
    CircleUserRound,
    Clock,
    Compass,
    Copy,
    Database,
    Download,
    EllipsisVertical,
    ExternalLink,
    KeyRound,
    Library,
    Link2,
    Mail,
    MessageCircle,
    RefreshCw,
    RotateCcwClock,
    Search,
    Send,
    Settings2,
    Sparkles,
    ThumbsDown,
    Trash,
    TriangleAlert,
    Upload,
    X,
  } from "@lucide/svelte";
  import BookCoverTrigger from "#lib/components/BookCoverTrigger.svelte";
  import ChipToggle from "#lib/components/ChipToggle.svelte";
  import DiscoverLoadMoreFooter from "#lib/components/DiscoverLoadMoreFooter.svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import LabeledSelect from "#lib/components/LabeledSelect.svelte";
  import LogoutMenuForm from "#lib/components/LogoutMenuForm.svelte";
  import MarkReadErrorAlert from "#lib/components/MarkReadErrorAlert.svelte";
  import PopoverDialog from "#lib/components/PopoverDialog.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import StarRating from "#lib/components/StarRating.svelte";
  import StarRatingBadge from "#lib/components/StarRatingBadge.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import SwitchControl from "#lib/components/SwitchControl.svelte";
  import ThemePicker from "#lib/components/ThemePicker.svelte";
  import {
    copyApiTokenText,
    type ApiTokenCopyStatus,
  } from "#lib/api-token-clipboard.js";
  import { actionResultMessage } from "#lib/action-result-message.js";
  import {
    createCatalogQualityPoller,
    EMPTY_CATALOG_QUALITY,
    normalizeCatalogQuality,
    shouldPollCatalogAudit,
    type CatalogAuditStatus,
    type CatalogQuality,
  } from "#lib/catalog-quality.js";
  import {
    createLogoutSubmit,
    createMarkReadSubmit,
    createPendingActionSubmit,
    createSourceEditSubmit,
    createUndoDecisionSubmit,
  } from "#lib/reader-form-actions.js";
  import { tokenForView } from "#lib/api-token-ui.js";
  import { payloadErrorMessage } from "#lib/client-errors.js";
  import {
    canRunDigestNow,
    canTestDigestChannel,
    hasUnsavedDigestChanges,
    shouldShowDigestTestButton,
  } from "#lib/digest-ui.js";
  import {
    createNotificationChannels,
    type TransientNotice,
    type UndoBanner,
  } from "#lib/notification-channels.js";
  import {
    isFocusableTarget,
    resolveFocusTarget,
    type FocusTarget,
  } from "#lib/actions/modal-focus.js";
  import {
    formatLibrarrSearchStatus,
    formatLlmCatalogStatus,
    formatReadingHistoryStatus,
    formatRecommendationStatus,
    formatUndoBannerStatus,
    type EmptyDiscoverState,
  } from "#lib/live-status.js";
  import {
    applyRatingOverrides,
    createReadingHistoryRatingController,
    formatRatingConfirmation,
  } from "#lib/reading-history-ratings.js";
  import { formatReadingSourceLabel } from "#lib/reading-sources.js";
  import { createTelemetryClient } from "#lib/telemetry.js";
  import {
    buildLibrarrDownloadPayload,
    canRetryLibrarrSearch,
    finalizeLibrarrStreamState,
    librarrFormatChangeAction,
    readLibrarrSearchStream,
    resolveLibrarrResultFormat,
    shouldShowLibrarrEmptyBanner,
  } from "#lib/librarr-stream.js";
  import {
    appendPagedBooks,
    applyBookStatusDeltas,
    applyReadHistoryDelta,
    applySourceEnabledToBookSlices,
    buildActiveWorkspaceReloadUrl,
    collectShortlistBookIds,
    computeShortlistTotalCount,
    createReadingHistoryScoreController,
    createUrlNavigationController,
    isScoreReadingHistorySort,
    normalizeHydratedSlices,
    READING_HISTORY_SCORE_BATCH_SIZE,
    readUrlViewState,
    reconcilePagedBooks,
    resolveNeededHydrationTarget,
    runPagedRecommendationsRequest,
    shouldNavigateForWorkspaceReload,
    shouldReloadForSourceToggle,
    sortReadingHistory,
    splitOverviewBooks,
    type BookStatusDelta,
    type DecisionFilter,
    type HydratedOverviewSlices,
    type HydrationTarget,
    type ReadHistoryDelta,
    type ReadingHistoryScorePatch,
    type ReadingHistorySort,
    type RecommendationsStatus,
    type SourceToggleDelta,
    type View,
  } from "#lib/page-state.js";
  import type { MappedOverviewSlicePayload } from "#lib/server/overview.js";
  import { formatSourceScanStatus, sourceScanTone } from "#lib/source-health.js";
  import {
    motionDelay,
    motionDuration,
    motionScrollBehavior,
  } from "#lib/motion.js";
  import bookwardMark from "#lib/assets/bookward-mark.svg";

  type FilterableView = "discover" | "saved" | "decisions";
  type NavItem = {
    id: View;
    label: string;
    icon: typeof Compass;
    shortLabel: string;
  };
  type FormState = {
    message?: string;
    error?: boolean;
    token?: string;
    id?: number;
    undo_id?: number;
    undo_decisions?: Array<{ id: number; decision_id: number }>;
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
      duplicates: number;
      skipped: number;
      skipReasons: Array<{ url: string; reason: string }>;
    };
  } | null | undefined;
  function formatSourcePreviewSummary(
    preview: NonNullable<NonNullable<FormState>["sourcePreview"]>,
  ): string {
    const untaggedCount = preview.untaggedCount ?? 0;
    const hasInclude = preview.includeGenres.trim().length > 0;
    if (hasInclude && untaggedCount > 0 && preview.rawCount > 0) {
      return preview.count === 0
        ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} directly; ${untaggedCount} untagged book${untaggedCount === 1 ? "" : "s"} will be verified in catalog audits.`
        : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} (${untaggedCount} untagged queued for catalog verification).`;
    }
    return preview.count === 0
      ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}. Saving zero-match filters will keep existing candidates.`
      : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}.`;
  }
  type MediaType = "ebook" | "audiobook";
  type SourceFilter = "all" | "permanent" | "one_time";
  type ReadingHistoryItem = {
    id: number;
    title: string;
    author: string;
    rating: number | null;
    read_at: string | null;
    source: string;
    created_at: string;
    rank_score: number | null;
    algorithm_score: number | null;
    algorithm_explanation: string[];
    metadata_confidence: number | null;
  };
  type LibrarrResult = Record<string, unknown>;
  type OptimisticChange = {
    commit?: () => void;
    rollback?: () => void;
  };
  type OptimisticContext = {
    action: URL;
    submitter: HTMLElement | null;
  };
  type OptimisticFactory = (
    formData: FormData,
    context?: OptimisticContext,
  ) => OptimisticChange | void;

  let { data, form } = $props();
  type PageBook = (typeof data.books)[number];
  const restoreFenced = $derived(Boolean(data.restoreFenced));
  const restoreFenceDetail = $derived(
    typeof data.restoreFenceDetail === "string" ? data.restoreFenceDetail : "",
  );
  type PageSource = (typeof data.sources)[number];
  type PageHistoryItem = (typeof data.history)[number];
  type PageProfile = typeof data.profile & {
    default_source_id?: number | null;
  };
  type PageBackupStatus = BackupStatus;
  type ApiTokenEntry = PageProfile["api_tokens"][number];
  type ActionDeltaPayload = {
    books?: BookStatusDelta[];
    read?: ReadHistoryDelta;
    sourceUpsert?: PageSource;
    sourcePatch?: Partial<PageSource> & { id: number };
    sourceToggle?: SourceToggleDelta;
    apiTokenAdded?: ApiTokenEntry;
    apiTokenRevokedId?: number;
    profile?: Partial<PageProfile>;
    backupStatus?: Partial<PageBackupStatus>;
    catalogQuality?: CatalogQuality;
    catalogAuditPatch?: Partial<CatalogAuditStatus>;
  };
  type ActionResponseData = {
    message?: string;
    delta?: ActionDeltaPayload;
    reloadWorkspace?: boolean;
  };
  const initialSplitBooks = untrack(() => splitOverviewBooks(data.books));
  let workspaceDiscoverBooks = $state<PageBook[]>(initialSplitBooks.discoverBooks);
  let workspaceShortlistBooks = $state<PageBook[]>(initialSplitBooks.shortlistBooks);
  let workspaceDecisions = $state<PageBook[]>(untrack(() => data.decisions));
  let workspaceDigestBooks = $state<PageBook[] | undefined>(
    untrack(() => data.digestReview.books),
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
  let hydratedSlices = $state<HydratedOverviewSlices>(
    untrack(() => normalizeHydratedSlices(data.hydrated)),
  );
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
        data.digestReview.books,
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
  let sliceHydrationAbortController: AbortController | null = null;
  let sliceHydrationGeneration = 0;
  let workspaceHistory = $state<PageHistoryItem[]>(untrack(() => data.history));
  let workspaceReadCount = $state<number>(untrack(() => data.readCount));
  let workspaceSources = $state<PageSource[]>(untrack(() => data.sources));
  let workspaceProfile = $state<PageProfile>(untrack(() => data.profile));
  let workspaceBackupStatus = $state<PageBackupStatus | null>(
    untrack(() => data.backupStatus),
  );
  let hasLoadedCatalogQuality = $state<boolean>(
    untrack(() => Boolean(data.catalogQuality)),
  );
  let workspaceCatalogQuality = $state<CatalogQuality>(
    untrack(() => data.catalogQuality ?? EMPTY_CATALOG_QUALITY),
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
  let backupRecoverySection = $state<HTMLElement | null>(null);
  let wasRestoreFenced = untrack(() => Boolean(data.restoreFenced));
  let markReadBook = $state<PageBook | null>(null);
  let markReadRating = $state<number | null>(0);
  let markReadHistorical = $state(false);
  let markReadDate = $state("");
  let markReadError = $state("");
  const todayIsoDate = new Date().toISOString().slice(0, 10);
  let readDateDrafts = $state<Record<number, string>>({});
  let pendingReadDateIds = $state(new Set<number>());
  let discoverSearch = $state("");
  let savedSearch = $state("");
  let decisionsSearch = $state("");
  let discoverGenre = $state("");
  let savedGenre = $state("");
  let decisionsGenre = $state("");
  let shortlistSort = $state<"score" | "title" | "author">("score");
  let profileMenuOpen = $state(false);
  let expandedRecommendationDetails = $state(new Set<number>());
  let expandedSynopses = $state(new Set<number>());
  let measuredSynopses = $state(new Set<number>());
  let overflowingSynopses = $state(new Set<number>());
  let openReadMenuId = $state<number | null>(null);
  const DISCOVER_PAGE_SIZE = 8;
  const DECISION_PAGE_SIZE = 24;
  const FILTER_DEBOUNCE_MS = 180;
  let discoverVisibleCount = $state(DISCOVER_PAGE_SIZE);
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
  let filteredDiscoverBooks = $state<PageBook[]>([]);
  let filteredDiscoverOffset = $state(0);
  let filteredDiscoverHasMore = $state(false);
  let filteredDiscoverLoadedKey = $state("");
  let filteredDiscoverPending = $state(false);
  let discoverFilterAbortController: AbortController | null = null;
  let discoverFilterDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let additionalDecisionBooks = $state<PageBook[]>([]);
  let unfilteredDecisionOffset = $state(untrack(() => workspaceDecisions.length));
  let queriedDecisionBooks = $state<PageBook[]>([]);
  let queriedDecisionOffset = $state(0);
  let queriedDecisionsHasMore = $state(false);
  let queriedDecisionLoadedKey = $state("");
  let queriedDecisionPending = $state(false);
  let decisionQueryAbortController: AbortController | null = null;
  let decisionQueryDebounceTimer: ReturnType<typeof setTimeout> | null = null;
  let previousQueriedDecisionStatus = "decisions";
  let discoverLoading = $state(false);
  let discoverLoadError = $state("");
  let recommendationsImmediate = $state(false);
  let decisionsHasMoreOverride = $state<boolean | null>(null);
  let decisionsLoading = $state(false);
  let decisionsLoadError = $state("");
  let decisionFilter = $state<DecisionFilter>(initialUrlState.decisionFilter);
  let readingHistory = $state<ReadingHistoryItem[]>([]);
  let readingHistoryState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let readingHistoryImmediate = $state(false);
  let readingHistoryScoreState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let readingHistoryError = $state("");
  let readingHistoryScoreError = $state("");
  let readingHistoryGeneration = 0;
  let scoredReadingHistoryCount = $state(0);
  let bufferedReadingHistoryScoreCount = $state(0);
  let attemptedReadingHistoryScoreIds = $state<ReadonlySet<number>>(new Set());
  let readingHistoryVisibleCount = $state(30);
  let readingHistoryRatingFilter = $state<"all" | "rated" | "unrated">("all");
  let readingHistorySourceFilter = $state("all");
  let readingHistorySort = $state<ReadingHistorySort>("recent");
  let expandedReadingDetails = $state<number[]>([]);
  let historyRatingOverrides = $state<Record<number, number | null>>({});
  let pendingRatingIds = $state(new Set<number>());
  // Keep identity sentinels outside `$state` to avoid proxying server arrays
  // and retriggering synchronization effects unnecessarily.
  let previousServerData: typeof data | null = untrack(() => data);
  let previousDataBooks: PageBook[] | null = untrack(() => data.books);
  let previousDataRecommendationsHasMore: boolean | null = untrack(() =>
    Boolean(data.recommendations_has_more),
  );
  let previousDataDecisions: PageBook[] | null = untrack(() => data.decisions);
  let previousDataDecisionsHasMore: boolean | null = untrack(() =>
    Boolean(data.decisions_has_more),
  );
  let previousDataDigestBooks: PageBook[] | undefined = untrack(
    () => data.digestReview.books,
  );
  let previousDataHistory: (typeof data.history) | null = null;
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
  let previousDiscoverSearch = "";
  let previousDiscoverGenre = "";
  const undoBookSnapshots = new Map<
    number,
    {
      book: PageBook;
      previousStatus: string;
      discoverIndex: number;
      decisionIndex: number;
    }
  >();
  let pendingActions = $state(new Set<string>());
  let sourceFilter = $state<SourceFilter>("all");
  let librarrSearchOpen = $state(false);
  let librarrSearchBook = $state<{
    id: number;
    title: string;
    author: string;
  } | null>(null);
  let librarrQuery = $state("");
  let librarrMediaType = $state<MediaType>("audiobook");
  let librarrSearchedMediaType = $state<MediaType>("audiobook");
  let librarrResults = $state<LibrarrResult[]>([]);
  let librarrSearchState = $state<"idle" | "searching" | "ready" | "error">(
    "idle",
  );
  let librarrSearchError = $state("");
  let librarrSearchMessage = $state("");
  let librarrAddingKey = $state<string | null>(null);
  let librarrBulkAdding = $state(false);
  let librarrAdded = $state<Set<string>>(new Set());
  let librarrSearchAbortController: AbortController | null = null;
  let digestMode = $state(initialUrlState.digestMode);
  let selectedDigestIds = $state<Set<number>>(new Set());
  let digestEnabledOverride = $state<boolean | null>(null);
  let digestOnlyNewOverride = $state<boolean | null>(null);
  let digestDiscordOverride = $state<boolean | null>(null);
  let digestEmailOverride = $state<boolean | null>(null);
  let digestDayOverride = $state<number | null>(null);
  let digestTimeOverride = $state<string | null>(null);
  let digestTimezoneOverride = $state<string | null>(null);
  let digestMinimumScoreOverride = $state<string | null>(null);
  let digestMaximumBooksOverride = $state<string | null>(null);
  let digestAppUrlOverride = $state<string | null>(null);
  let digestEmailToOverride = $state<string | null>(null);
  let digestEmailFromOverride = $state<string | null>(null);
  let digestSmtpHostOverride = $state<string | null>(null);
  let digestSmtpPortOverride = $state<string | null>(null);
  let digestSmtpSecurityOverride = $state<"none" | "starttls" | "ssl" | null>(null);
  let digestDiscordWebhook = $state("");
  let digestClearDiscord = $state(false);
  let digestSmtpUsername = $state("");
  let digestSmtpPassword = $state("");
  let digestClearSmtpCredentials = $state(false);
  let apiTokenCopyStatus = $state<ApiTokenCopyStatus | null>(null);
  let revealedApiToken = $state<string | null>(null);
  let transientNotice = $state<TransientNotice | null>(null);
  let undoBanner = $state<UndoBanner | null>(null);
  const notifications = createNotificationChannels((snapshot) => {
    transientNotice = snapshot.transientNotice;
    undoBanner = snapshot.undoBanner;
  });
  let defaultSourceEnabledOverride = $state<boolean | null>(null);
  let sourceEnabledOverrides = $state<Record<number, boolean>>({});
  let openSourceEditIds = $state(new Set<number>());
  let sourceEditDrafts = $state<Record<number, { label: string; url: string }>>({});
  let sourceScheduleOverride = $state<number | null>(null);
  let librarrUrlOverride = $state<string | null>(null);
  let librarrConnectedOverride = $state<boolean | null>(null);
  let librarrMediaTypeOverride = $state<MediaType | null>(null);
  let embeddingBackendOverride = $state<string | null>(null);
  let embeddingModelOverride = $state<string | null>(null);
  let embeddingUrlOverride = $state<string | null>(null);
  type LlmCatalogProvider = {
    id: string;
    name: string;
    api: string;
    npm: string;
    models: Array<{ id: string; name: string }>;
  };
  let llmCatalogProviders = $state<LlmCatalogProvider[]>([]);
  let llmCatalogLoaded = $state(false);
  let llmCatalogLoading = $state(false);
  let llmCatalogError = $state("");
  let llmCatalogImmediate = $state(false);
  let llmActiveFilter = $state<"none" | "provider" | "model">("none");
  let llmProviderSearch = $state("");
  let llmModelSearch = $state("");
  let llmEnabledOverride = $state<boolean | null>(null);
  let llmProviderOverride = $state<string | null>(null);
  let llmApiUrlOverride = $state<string | null>(null);
  let llmModelOverride = $state<string | null>(null);
  let catalogQualityPollStopped = $state(false);
  let initialCatalogQualityAbortController: AbortController | null = null;
  let revokedApiTokenIds = $state(new Set<number>());
  let bookStatusOverrides = $state<Record<number, string>>({});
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
  function setSearchForView(view: FilterableView, value: string) {
    if (view === "decisions" && decisionFilter === "read") {
      readingHistoryImmediate = false;
    } else {
      recommendationsImmediate = false;
    }
    if (view === "saved") savedSearch = value;
    else if (view === "decisions") decisionsSearch = value;
    else discoverSearch = value;
  }
  function genreForView(view: FilterableView) {
    if (view === "saved") return savedGenre;
    if (view === "decisions") return decisionsGenre;
    return discoverGenre;
  }
  function setGenreForView(view: FilterableView, value: string) {
    recommendationsImmediate = false;
    if (view === "saved") savedGenre = value;
    else if (view === "decisions") decisionsGenre = value;
    else discoverGenre = value;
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
  function matchesBookFilter(book: PageBook, searchQuery: string, selectedGenre: string) {
    const query = searchQuery.trim().toLowerCase();
    const genre = selectedGenre.trim().toLowerCase();
    return (
      (!query ||
        `${book.title} ${book.author} ${book.series_label ?? ""} ${book.genres.join(" ")} ${book.synopsis}`
          .toLowerCase()
          .includes(query)) &&
      (!genre ||
        book.genres.some((item) => item.trim().toLowerCase() === genre))
    );
  }
  function withStatusOverride(book: PageBook): PageBook {
    const status = bookStatusOverrides[book.id];
    return status === undefined ? book : { ...book, status };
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
  function isBookRestorable(book: PageBook) {
    return (
      isBookSourceEnabled(book) &&
      (!book.quality_status || book.quality_status === "accepted")
    );
  }
  function toDateInputValue(value: string | null): string {
    if (!value) return "";
    const match = value.trim().replace(/\//g, "-").match(/^(\d{4}-\d{2}-\d{2})/);
    return match ? match[1] : "";
  }
  const digestSettings = $derived(workspaceProfile.digest);
  const digestVisible = $derived(
    digestMode &&
      (!(page.shallow?.url ?? page.url).searchParams.has("digest_period") ||
        data.digestReview.requested),
  );
  const digestRequested = $derived(
    digestVisible && data.digestReview.requested,
  );
  const allBooks = $derived.by(() => {
    const byId = new Map<number, PageBook>();
    for (const book of [
      ...workspaceDiscoverBooks,
      ...workspaceShortlistBooks,
      ...(workspaceDigestBooks ?? []),
      ...workspaceDecisions,
      ...additionalDiscoverBooks,
      ...filteredDiscoverBooks,
      ...additionalDecisionBooks,
      ...queriedDecisionBooks,
      ...detachedBooks.values(),
    ]) {
      if (!byId.has(book.id)) {
        byId.set(book.id, withStatusOverride(book));
      }
    }
    return [...byId.values()];
  });
  const activeDigestReviewBooks = $derived.by(() => {
    if (Array.isArray(workspaceDigestBooks)) {
      return workspaceDigestBooks
        .map(withStatusOverride)
        .filter((book) => book.status === "recommended");
    }
    return allBooks.filter(
      (book) => book.status === "recommended" && data.digestReview.ids.includes(book.id),
    );
  });
  const unfilteredDiscoverBooks = $derived.by(() => {
    const seen = new Set<number>();
    const items: PageBook[] = [];
    for (const raw of [...workspaceDiscoverBooks, ...additionalDiscoverBooks]) {
      if (seen.has(raw.id)) continue;
      seen.add(raw.id);
      const book = withStatusOverride(raw);
      if (book.status === "recommended") items.push(book);
    }
    return items;
  });
  const hasActiveDiscoverFilter = $derived(
    !digestRequested && Boolean(discoverSearch.trim() || discoverGenre.trim()),
  );
  const activeDiscoverFilterKey = $derived(
    `${discoverSearch.trim().toLowerCase()}\u0000${discoverGenre.trim().toLowerCase()}`,
  );
  const discoverBooks = $derived.by(() => {
    if (!hasActiveDiscoverFilter) return unfilteredDiscoverBooks;
    if (filteredDiscoverLoadedKey === activeDiscoverFilterKey) {
      return filteredDiscoverBooks
        .map(withStatusOverride)
        .filter(
          (book) =>
            book.status === "recommended" &&
            matchesBookFilter(book, discoverSearch, discoverGenre),
        );
    }
    return unfilteredDiscoverBooks.filter((book) =>
      matchesBookFilter(book, discoverSearch, discoverGenre),
    );
  });
  const effectiveDiscoverHasMore = $derived(
    digestRequested
      ? false
      : hasActiveDiscoverFilter
        ? filteredDiscoverLoadedKey === activeDiscoverFilterKey && filteredDiscoverHasMore
        : unfilteredDiscoverHasMore,
  );
  const discoverViewBooks = $derived(
    digestVisible
      ? digestRequested
        ? activeDigestReviewBooks.filter((book) =>
            matchesBookFilter(book, discoverSearch, discoverGenre),
          )
        : discoverBooks.filter((book) => book.score >= digestSettings.minimum_score)
      : discoverBooks,
  );
  const discoverViewVisibleBooks = $derived(
    digestRequested
      ? discoverViewBooks
      : discoverViewBooks.slice(0, discoverVisibleCount),
  );
  const savedBooks = $derived(
    allBooks.filter((book) => book.status === "saved" || book.status === "imported"),
  );
  const shortlistTotalCount = $derived(
    computeShortlistTotalCount({
      hydratedSaved: hydratedSlices.saved,
      serverShortlistCount: workspaceShortlistCount,
      baselineShortlistIds,
      effectiveBooks: allBooks,
    }),
  );
  const shortlistBooks = $derived.by(() =>
    savedBooks
      .filter((book) => matchesBookFilter(book, savedSearch, savedGenre))
      .sort((left, right) => {
        if (shortlistSort === "title") return left.title.localeCompare(right.title);
        if (shortlistSort === "author") return left.author.localeCompare(right.author) || left.title.localeCompare(right.title);
        return right.score - left.score || left.title.localeCompare(right.title);
      }),
  );
  const isQueriedDecisionMode = $derived(
    decisionFilter !== "read" &&
      (decisionFilter !== "all" ||
        Boolean(decisionsSearch.trim() || decisionsGenre.trim())),
  );
  const activeDecisionApiStatus = $derived(
    decisionFilter === "maybe_later" || decisionFilter === "rejected"
      ? decisionFilter
      : "decisions",
  );
  const activeDecisionQueryKey = $derived(
    `${activeDecisionApiStatus}\u0000${decisionsSearch.trim().toLowerCase()}\u0000${decisionsGenre.trim().toLowerCase()}`,
  );
  const unfilteredDecisionBooks = $derived.by(() => {
    const decisionIdSet = new Set(
      [...workspaceDecisions, ...additionalDecisionBooks].map((book) => book.id),
    );
    const optimisticNewDecisions = allBooks.filter(
      (book) =>
        !decisionIdSet.has(book.id) &&
        ["rejected", "maybe_later"].includes(book.status),
    );
    const seen = new Set<number>(optimisticNewDecisions.map((book) => book.id));
    const ordered = [...optimisticNewDecisions];
    for (const raw of [...workspaceDecisions, ...additionalDecisionBooks]) {
      if (seen.has(raw.id)) continue;
      seen.add(raw.id);
      const book = withStatusOverride(raw);
      if (["rejected", "maybe_later"].includes(book.status)) {
        ordered.push(book);
      }
    }
    return ordered;
  });
  const discoverPreparation = $derived.by(() => {
    const base = workspacePreparation;
    const scanning = Boolean(base.scanning || localScanningQueued);
    const scoring = Boolean(base.scoring || workspaceCatalogQuality.audit.active);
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
  const decisionBooks = $derived.by(() => {
    if (!isQueriedDecisionMode) return unfilteredDecisionBooks;
    const matchesDecisionTab = (book: PageBook) =>
      ["rejected", "maybe_later"].includes(book.status) &&
      (decisionFilter === "all" || book.status === decisionFilter) &&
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
    return unfilteredDecisionBooks.filter(matchesDecisionTab);
  });
  const decisionsHasMore = $derived(
    isQueriedDecisionMode
      ? queriedDecisionLoadedKey === activeDecisionQueryKey && queriedDecisionsHasMore
      : decisionsHasMoreOverride ?? Boolean(data.decisions_has_more),
  );
  const discoverGenres = $derived(
    digestRequested
      ? mergeGenres(...activeDigestReviewBooks.map((book) => book.genres))
      : mergeGenres(
          workspaceRecommendationGenres,
          ...unfilteredDiscoverBooks.map((book) => book.genres),
          ...filteredDiscoverBooks.map((book) => book.genres),
        ),
  );
  const savedGenres = $derived(
    mergeGenres(...savedBooks.map((book) => book.genres)),
  );
  const decisionGenres = $derived(
    decisionFilter === "read"
      ? []
      : mergeGenres(
          workspaceDecisionGenres,
          ...workspaceDecisions.map((book) => book.genres),
          ...additionalDecisionBooks.map((book) => book.genres),
          ...queriedDecisionBooks.map((book) => book.genres),
        ),
  );
  function genresForView(view: FilterableView) {
    if (view === "saved") return savedGenres;
    if (view === "decisions") return decisionGenres;
    return discoverGenres;
  }
  function canonicalGenreForView(view: FilterableView, rawGenre: string) {
    const target = rawGenre.trim().toLowerCase();
    return (
      genresForView(view).find((genre) => genre.toLowerCase() === target) ??
      rawGenre.trim()
    );
  }
  const synchronizedReadingHistory = $derived(
    applyRatingOverrides(readingHistory, historyRatingOverrides),
  );
  const recentReads = $derived(
    applyRatingOverrides(workspaceHistory, historyRatingOverrides),
  );
  const matchingReadingHistory = $derived.by(() => {
    const query = decisionsSearch.trim().toLowerCase();
    const matchesRating = (item: ReadingHistoryItem) => {
      if (readingHistoryRatingFilter === "rated") return item.rating !== null && item.rating > 0;
      if (readingHistoryRatingFilter === "unrated") return item.rating === null || item.rating <= 0;
      return true;
    };
    const matchesSearch = (item: ReadingHistoryItem) =>
      !query || `${item.title} ${item.author} ${item.source}`.toLowerCase().includes(query);
    return synchronizedReadingHistory.filter(
      (item) =>
        matchesSearch(item) &&
        matchesRating(item) &&
        (readingHistorySourceFilter === "all" || item.source === readingHistorySourceFilter),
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
  const filteredReadingHistory = $derived(
    sortReadingHistory(
      matchingReadingHistory,
      readingHistorySort,
      readingHistoryScoresPending,
    ),
  );
  const readingHistorySources = $derived(
    [...new Set(readingHistory.map((item) => item.source).filter(Boolean))]
      .sort((left, right) => readingSourceLabel(left).localeCompare(readingSourceLabel(right))),
  );
  const visibleReadingHistory = $derived(
    filteredReadingHistory.slice(0, readingHistoryVisibleCount),
  );
  function isReadingHistoryItemScorePending(item: ReadingHistoryItem) {
    if (item.algorithm_score !== null) return false;
    if (readingHistoryScoreState === "loading") return true;
    if (readingHistoryScoreState === "error") return false;
    return !attemptedReadingHistoryScoreIds.has(item.id);
  }
  const selectedDigestCount = $derived(selectedDigestIds.size);
  const selectedDigestRunId = $derived.by(() => {
    if (!selectedDigestIds.size) return "";
    const booksById = new Map(allBooks.map((book) => [book.id, book]));
    let sharedRunId = "";
    for (const id of selectedDigestIds) {
      const runId = booksById.get(id)?.recommendation_run_id?.trim() ?? "";
      if (runId.length < 8) return "";
      if (!sharedRunId) sharedRunId = runId;
      else if (sharedRunId !== runId) return "";
    }
    return sharedRunId;
  });
  const defaultSourceEnabled = $derived(
    defaultSourceEnabledOverride ?? Boolean(workspaceProfile.default_source_enabled),
  );
  const sourceSyncIntervalHours = $derived(
    sourceScheduleOverride ?? workspaceProfile.source_sync_interval_hours,
  );
  const librarrUrl = $derived(librarrUrlOverride ?? workspaceProfile.librar_url);
  const librarrConnected = $derived(
    librarrConnectedOverride ?? Boolean(workspaceProfile.librar_connected),
  );
  const configuredLibrarrMediaType = $derived(
    librarrMediaTypeOverride ?? workspaceProfile.librarr_media_type,
  );
  const embeddingBackend = $derived(
    embeddingBackendOverride ?? workspaceProfile.embedding_backend,
  );
  const embeddingModel = $derived(
    embeddingModelOverride ?? workspaceProfile.embedding_model,
  );
  const embeddingUrl = $derived(
    embeddingUrlOverride ?? workspaceProfile.embedding_url,
  );
  const llmRerank = $derived(
    workspaceProfile.llm_rerank ?? {
      enabled: false,
      provider: "",
      api_url: "https://api.openai.com/v1/chat/completions",
      model: "gpt-4o-mini",
      api_key_set: false,
    },
  );
  const llmEnabled = $derived(llmEnabledOverride ?? llmRerank.enabled);
  const llmProvider = $derived(llmProviderOverride ?? llmRerank.provider);
  const llmApiUrl = $derived(llmApiUrlOverride ?? llmRerank.api_url);
  const llmModel = $derived(llmModelOverride ?? llmRerank.model);
  $effect(() => {
    if (activeView !== "settings") return;
    if (untrack(() => workspaceBackupStatus) !== null) return;
    const capturedProfileId = data.user?.profile_id ?? "";
    const headers = profileHeaders;
    const controller = new AbortController();
    void fetch("/api/backups", { headers, signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) throw new Error("Backup status unavailable");
        const status: BackupStatus = await response.json();
        if (
          !controller.signal.aborted &&
          (data.user?.profile_id ?? "") === capturedProfileId
        ) {
          workspaceBackupStatus = status;
        }
      })
      .catch(() => {
        if (
          !controller.signal.aborted &&
          (data.user?.profile_id ?? "") === capturedProfileId
        ) {
          workspaceBackupStatus = fallbackBackupStatus;
        }
      });
    return () => controller.abort();
  });
  $effect(() => {
    if (activeView !== "settings" || restoreFenced) return;
    if (untrack(() => hasLoadedCatalogQuality)) return;
    const capturedProfileId = data.user?.profile_id ?? "";
    const headers = profileHeaders;
    const controller = new AbortController();
    initialCatalogQualityAbortController = controller;
    void fetch("/api/candidates/quality", { headers, signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) return;
        const quality = normalizeCatalogQuality(await response.json());
        if (
          !controller.signal.aborted &&
          (data.user?.profile_id ?? "") === capturedProfileId
        ) {
          workspaceCatalogQuality = quality;
          hasLoadedCatalogQuality = true;
        }
      })
      .catch(() => {
        // Settings remains usable if catalog status is temporarily unavailable.
      })
      .finally(() => {
        if (initialCatalogQualityAbortController === controller) {
          initialCatalogQualityAbortController = null;
        }
      });
    return () => {
      controller.abort();
      if (initialCatalogQualityAbortController === controller) {
        initialCatalogQualityAbortController = null;
      }
    };
  });
  const catalogQuality = $derived(workspaceCatalogQuality);
  const catalogAudit = $derived(catalogQuality.audit);
  const isCatalogAuditActive = $derived(catalogAudit.active);
  const catalogStatusCounts = $derived.by(() => {
    const counts: Record<string, number> = {};
    for (const item of catalogQuality.statuses) {
      counts[item.quality_status] = item.count;
    }
    return {
      accepted: counts.accepted ?? 0,
      quarantine: counts.quarantine ?? 0,
      pending: counts.pending ?? 0,
    };
  });
  const catalogAuditPercent = $derived(
    Math.round(Math.max(0, Math.min(1, catalogAudit.progress)) * 100),
  );
  // State changes only: the remaining count changes on every poll and would be
  // re-announced every few seconds.
  const catalogAuditStatusMessage = $derived(
    catalogAudit.status === "failed"
      ? "Catalog audit needs retry."
      : catalogAudit.active
        ? `${catalogAudit.mode === "full" ? "Full" : "Incremental"} catalog audit ${
            catalogAudit.status === "queued" ? "queued" : "running"
          }.`
        : catalogAudit.status === "paused"
          ? "Catalog audit paused."
          : catalogAudit.remaining > 0
            ? "Catalog audit has books due."
            : "Catalog audit up to date.",
  );
  const catalogQualityPoller = createCatalogQualityPoller({
    getProfileHeaders: () => profileHeaders,
    onUpdate: (next) => {
      workspaceCatalogQuality = next;
    },
    onResetOverride: () => {
      catalogQualityPollStopped = false;
    },
    onStop: () => {
      catalogQualityPollStopped = true;
    },
    onInvalidate: async () => {
      await reloadActiveWorkspace();
      if (activeView === "discover" && hasActiveDiscoverFilter) reloadFilteredDiscover();
      if (activeView === "decisions" && isQueriedDecisionMode) reloadQueriedDecisions();
    },
  });
  $effect(() => {
    if (typeof window === "undefined") return;
    if (
      restoreFenced ||
      !shouldPollCatalogAudit(activeView, { active: isCatalogAuditActive }) ||
      catalogQualityPollStopped
    ) {
      return;
    }
    return catalogQualityPoller.start();
  });
  $effect(() => {
    if (typeof window === "undefined") return;
    if (
      activeView !== "discover" ||
      !hydratedSlices.discover ||
      discoverViewVisibleBooks.length > 0 ||
      !discoverPreparation.active
    ) {
      return;
    }
    if (untrack(() => localScanningQueued)) {
      localScanningQueued = false;
      void reloadActiveWorkspace();
    }
    const timer = window.setInterval(() => {
      void reloadActiveWorkspace();
    }, 4000);
    return () => window.clearInterval(timer);
  });
  const filteredLlmProviders = $derived.by(() => {
    const q = llmProviderSearch.trim().toLowerCase();
    if (!q) return llmCatalogProviders;
    return llmCatalogProviders.filter(
      (p) =>
        p.name.toLowerCase().includes(q) ||
        p.id.toLowerCase().includes(q),
    );
  });
  const selectedCatalogProvider = $derived(
    llmCatalogProviders.find((p) => p.id === llmProvider) ?? null,
  );
  const filteredLlmModels = $derived.by(() => {
    const models = selectedCatalogProvider?.models ?? [];
    const q = llmModelSearch.trim().toLowerCase();
    if (!q) return models;
    return models.filter(
      (m) =>
        m.name.toLowerCase().includes(q) ||
        m.id.toLowerCase().includes(q),
    );
  });

  const llmCatalogStatusMessage = $derived(
    formatLlmCatalogStatus({
      loaded: llmCatalogLoaded,
      loading: llmCatalogLoading,
      hasError: Boolean(llmCatalogError),
      totalProviders: llmCatalogProviders.length,
      matchedProviders: filteredLlmProviders.length,
      providerQuery: llmProviderSearch,
      selectedProviderName: selectedCatalogProvider?.name ?? null,
      totalModels: selectedCatalogProvider?.models.length ?? 0,
      matchedModels: filteredLlmModels.length,
      modelQuery: llmModelSearch,
      activeFilter: llmActiveFilter,
    }),
  );

  async function loadLlmCatalog() {
    if (llmCatalogLoading) return;
    llmCatalogLoading = true;
    llmCatalogError = "";
    try {
      const response = await fetch("/api/llm/models");
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        llmCatalogError = payloadErrorMessage(body, "Could not load models.dev catalog.");
        return;
      }
      llmCatalogProviders = Array.isArray(body?.providers) ? body.providers : [];
      llmCatalogLoaded = true;
      llmActiveFilter = "none";
      llmCatalogImmediate = true;
    } catch (error) {
      llmCatalogError =
        error instanceof Error
          ? error.message
          : "Could not load models.dev catalog.";
    } finally {
      llmCatalogLoading = false;
    }
  }

  function handleLlmProviderChange(providerId: string) {
    llmProviderOverride = providerId;
    llmModelSearch = "";
    llmActiveFilter = "none";
    llmCatalogImmediate = true;
    const match = llmCatalogProviders.find((p) => p.id === providerId);
    if (!match) return;
    if (match.api) {
      llmApiUrlOverride = match.api;
    }
    if (match.models.length > 0) {
      llmModelOverride = match.models[0].id;
    }
  }
  const apiTokens = $derived(
    workspaceProfile.api_tokens.filter((token) => !revokedApiTokenIds.has(token.id)),
  );
  const digestEnabled = $derived(
    digestEnabledOverride ?? digestSettings.enabled,
  );
  const digestOnlyNew = $derived(
    digestOnlyNewOverride ?? digestSettings.only_new,
  );
  const digestDiscord = $derived(
    digestDiscordOverride ?? digestSettings.channels.includes("discord"),
  );
  const digestEmail = $derived(
    digestEmailOverride ?? digestSettings.channels.includes("email"),
  );
  const digestDay = $derived(digestDayOverride ?? digestSettings.day);
  const digestTime = $derived(digestTimeOverride ?? digestSettings.time);
  const digestTimezone = $derived(digestTimezoneOverride ?? digestSettings.timezone);
  const digestMinimumScore = $derived(
    digestMinimumScoreOverride ?? String(digestSettings.minimum_score),
  );
  const digestMaximumBooks = $derived(
    digestMaximumBooksOverride ?? String(digestSettings.maximum_books),
  );
  const digestAppUrl = $derived(digestAppUrlOverride ?? digestSettings.app_url);
  const digestEmailTo = $derived(digestEmailToOverride ?? digestSettings.email_to);
  const digestEmailFrom = $derived(digestEmailFromOverride ?? digestSettings.email_from);
  const digestSmtpHost = $derived(digestSmtpHostOverride ?? digestSettings.smtp_host);
  const digestSmtpPort = $derived(
    digestSmtpPortOverride ?? String(digestSettings.smtp_port),
  );
  const digestSmtpSecurity = $derived(
    digestSmtpSecurityOverride ?? digestSettings.smtp_security,
  );
  const digestDraft = $derived({
    enabled: digestEnabled,
    discord: digestDiscord,
    email: digestEmail,
    day: digestDay,
    time: digestTime,
    timezone: digestTimezone,
    minimumScore: digestMinimumScore,
    maximumBooks: digestMaximumBooks,
    onlyNew: digestOnlyNew,
    appUrl: digestAppUrl,
    discordWebhook: digestDiscordWebhook,
    clearDiscord: digestClearDiscord,
    emailTo: digestEmailTo,
    emailFrom: digestEmailFrom,
    smtpHost: digestSmtpHost,
    smtpPort: digestSmtpPort,
    smtpSecurity: digestSmtpSecurity,
    smtpUsername: digestSmtpUsername,
    smtpPassword: digestSmtpPassword,
    clearSmtpCredentials: digestClearSmtpCredentials,
  });
  const digestDirty = $derived(hasUnsavedDigestChanges(digestSettings, digestDraft));
  const hasMoreDiscoverBooks = $derived(
    activeView === "discover" &&
      (discoverViewVisibleBooks.length < discoverViewBooks.length ||
        effectiveDiscoverHasMore),
  );
  const activeSourceCount = $derived(
    workspaceSources.filter(sourceEnabled).length + (defaultSourceEnabled ? 1 : 0),
  );
  const permanentSources = $derived(
    workspaceSources.filter((source) => source.lifecycle !== "one_time"),
  );
  const oneTimeSources = $derived(
    workspaceSources.filter((source) => source.lifecycle === "one_time"),
  );
  const activePermanentSourceCount = $derived(
    permanentSources.filter(sourceEnabled).length,
  );
  const activeOneTimeSourceCount = $derived(
    oneTimeSources.filter(sourceEnabled).length,
  );
  const sourceGroups = $derived([
    {
      key: "permanent" as const,
      label: "Permanent feeds",
      description: "Reviewed automatically on your cadence.",
      active: activePermanentSourceCount,
      sources: permanentSources,
    },
    {
      key: "one_time" as const,
      label: "One-time imports",
      description: "Scanned once, then kept for discovery.",
      active: activeOneTimeSourceCount,
      sources: oneTimeSources,
    },
  ]);
  const visibleSourceGroups = $derived(
    sourceFilter === "all"
      ? sourceGroups
      : sourceGroups.filter((group) => group.key === sourceFilter),
  );
  const sourceFilterOptions = $derived([
    {
      value: "all" as const,
      label: "All",
      count: permanentSources.length + oneTimeSources.length,
    },
    {
      value: "permanent" as const,
      label: "Permanent",
      count: permanentSources.length,
    },
    {
      value: "one_time" as const,
      label: "One-time",
      count: oneTimeSources.length,
    },
  ]);
  const formState = $derived((form ?? null) as FormState);
  const formIsError = $derived(Boolean(transientNotice?.error));

  function onNotificationFocusOut(event: FocusEvent) {
    const container = event.currentTarget as HTMLElement;
    if (event.relatedTarget instanceof Node && container.contains(event.relatedTarget)) return;
    notifications.setFocusInside(false);
  }

  $effect(() => {
    notifications.applyForm(form as FormState);
  });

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

        if (target === "discover") {
          const split = splitOverviewBooks(payload.books ?? []);
          workspaceDiscoverBooks = split.discoverBooks;
          additionalDiscoverBooks = [];
          unfilteredDiscoverOffset = split.discoverBooks.filter(
            (book) => book.status === "recommended",
          ).length;
          unfilteredDiscoverHasMore = Boolean(payload.recommendations_has_more);
          workspaceRecommendationGenres = payload.recommendation_genres ?? [];
          discoverLoadError = "";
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
          hydratedSlices = { ...hydratedSlices, saved: true };
          recommendationsImmediate = true;
        } else if (target === "decisions") {
          const nextDecisions = payload.decisions ?? [];
          workspaceDecisions = nextDecisions;
          additionalDecisionBooks = [];
          unfilteredDecisionOffset = nextDecisions.length;
          decisionsHasMoreOverride = Boolean(payload.decisions_has_more);
          workspaceDecisionGenres = payload.decision_genres ?? [];
          decisionsLoadError = "";
          hydratedSlices = { ...hydratedSlices, decisions: true };
          recommendationsImmediate = true;
        } else if (target === "settings") {
          workspaceHistory = payload.history ?? [];
          hydratedSlices = { ...hydratedSlices, history: true };
          ratingController.reconcileServerHistory();
        }

        if (target === "saved") {
          workspaceShortlistCount =
            typeof payload.shortlistCount === "number"
              ? payload.shortlistCount
              : workspaceShortlistBooks.length;
          baselineShortlistIds = collectCommittedShortlistIds();
        } else if (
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
      })
      .catch((error: unknown) => {
        if (
          controller.signal.aborted ||
          generation !== sliceHydrationGeneration ||
          (data.user?.profile_id ?? "") !== capturedProfileId
        ) {
          return;
        }
        const message =
          error instanceof Error && error.message
            ? error.message
            : fallbackHydrationErrorMessage(target);
        sliceHydrationErrors = {
          ...sliceHydrationErrors,
          [target]: message,
        };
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

  function retrySliceHydration(target: HydrationTarget) {
    sliceHydrationErrors = {
      ...sliceHydrationErrors,
      [target]: "",
    };
    sliceHydrationRetrySeq += 1;
  }

  async function reloadActiveWorkspace() {
    sliceHydrationGeneration += 1;
    sliceHydrationAbortController?.abort();
    sliceHydrationAbortController = null;
    discoverFilterAbortController?.abort();
    discoverFilterAbortController = null;
    decisionQueryAbortController?.abort();
    decisionQueryAbortController = null;

    if (typeof window === "undefined") {
      await refreshAll();
      return;
    }

    const currentLocation = new URL(window.location.href);
    const preserveDigestPeriod =
      activeView === "discover" &&
      digestMode &&
      currentLocation.searchParams.has("digest_period") &&
      data.digestReview.requested;
    const targetUrl = buildActiveWorkspaceReloadUrl({
      baseUrl: currentLocation,
      activeView,
      decisionFilter,
      digestMode,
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

  function resetClientPagination() {
    discoverFilterAbortController?.abort();
    discoverFilterAbortController = null;
    decisionQueryAbortController?.abort();
    decisionQueryAbortController = null;
    additionalDiscoverBooks = [];
    detachedBooks = new Map();
    unfilteredDiscoverOffset = workspaceDiscoverBooks.filter(
      (book) => book.status === "recommended",
    ).length;
    unfilteredDiscoverHasMore = Boolean(data.recommendations_has_more);
    filteredDiscoverBooks = [];
    filteredDiscoverOffset = 0;
    filteredDiscoverHasMore = false;
    filteredDiscoverLoadedKey = "";
    filteredDiscoverPending = false;
    discoverLoading = false;
    discoverLoadError = "";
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
    undoBookSnapshots.clear();
  }
  const readingHistoryScoreController =
    createReadingHistoryScoreController<ReadingHistoryItem>({
      getItems: () => readingHistory,
      setItems: (next) => {
        readingHistory = next;
      },
      getContext: () => ({
        isOpen: activeView === "decisions" && decisionFilter === "read",
        ready: readingHistoryState === "ready",
        sort: readingHistorySort,
        visibleItems: visibleReadingHistory,
        matchingItems: matchingReadingHistory,
      }),
      batchSize: READING_HISTORY_SCORE_BATCH_SIZE,
      fetchBatch: async (ids) => {
        const response = await fetch(
          `/api/reading-history/scores?ids=${ids.join(",")}`,
          { headers: profileHeaders },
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
            : payloadErrorMessage(payload, "Reading history scores could not be loaded."),
        };
      },
      onStateChange: (snapshot) => {
        readingHistoryScoreState = snapshot.state;
        readingHistoryScoreError = snapshot.error;
        scoredReadingHistoryCount = snapshot.scoredCount;
        bufferedReadingHistoryScoreCount = snapshot.bufferedCount;
        attemptedReadingHistoryScoreIds = snapshot.attemptedIds;
      },
    });

  function resetReadingHistory() {
    readingHistoryGeneration += 1;
    readingHistoryScoreController.reset();
    readingHistory = [];
    readingHistoryState = "idle";
    readingHistoryError = "";
  }

  async function loadReadingHistory() {
    if (readingHistoryState === "loading" || readingHistoryState === "ready") return;
    const generation = ++readingHistoryGeneration;
    const scoreGeneration = readingHistoryScoreController.nextGeneration();
    readingHistoryState = "loading";
    readingHistoryImmediate = true;
    readingHistoryError = "";
    try {
      const response = await fetch("/api/reading-history", { headers: profileHeaders });
      const payload = (await response.json().catch(() => ({}))) as {
        items?: ReadingHistoryItem[];
        message?: string;
        detail?: string;
      };
      if (generation !== readingHistoryGeneration) return;
      if (!response.ok || !Array.isArray(payload.items)) {
        throw new Error(payloadErrorMessage(payload, "Reading history could not be loaded."));
      }
      const syncedItems = applyRatingOverrides(
        payload.items,
        untrack(() => historyRatingOverrides),
      );
      readingHistory = syncedItems;
      readingHistoryImmediate = true;
      readingHistoryState = "ready";
      if (scoreGeneration === readingHistoryScoreController.getGeneration()) {
        void readingHistoryScoreController.onHistoryLoaded(syncedItems, scoreGeneration);
      } else {
        void readingHistoryScoreController.onHistoryLoaded(
          syncedItems,
          readingHistoryScoreController.getGeneration(),
        );
      }
    } catch (error) {
      if (generation !== readingHistoryGeneration) return;
      readingHistoryError = error instanceof Error
        ? error.message
        : "Reading history could not be loaded.";
      readingHistoryState = "error";
    }
  }

  function invalidateReadingHistoryScores() {
    void readingHistoryScoreController.invalidate();
  }
  const ratingController = createReadingHistoryRatingController({
    saveRating: async (id, nextRating) => {
      const response = await fetch(`/api/reading-history/${id}`, {
        method: "PUT",
        headers: { "content-type": "application/json", ...profileHeaders },
        body: JSON.stringify({ rating: nextRating }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: { rating?: number | null };
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(payload, "Rating could not be saved. Your change was reverted."),
        );
      }
      return payload.item && "rating" in payload.item ? (payload.item.rating ?? null) : nextRating;
    },
    onStateChange: ({ overrides, pendingIds }) => {
      historyRatingOverrides = overrides;
      pendingRatingIds = pendingIds;
    },
    onItemRatingChange: (id, rating) => {
      readingHistory = readingHistory.map((entry) =>
        entry.id === id ? { ...entry, rating } : entry,
      );
      workspaceHistory = workspaceHistory.map((entry) =>
        entry.id === id ? { ...entry, rating } : entry,
      );
    },
    onCommittedSuccess: ({ title, rating }) => {
      announceActionSuccess(formatRatingConfirmation(title, rating));
      invalidateReadingHistoryScores();
    },
    onRollbackError: ({ serverMutatedBeforeFailure, error }) => {
      if (serverMutatedBeforeFailure) {
        invalidateReadingHistoryScores();
      }
      announceActionError(
        error instanceof Error
          ? error.message
          : "Rating could not be saved. Your change was reverted.",
      );
    },
    afterDomUpdate: () => tick(),
  });
  const urlNavigation = createUrlNavigationController({
    getState: () =>
      untrack(() => ({
        view: activeView,
        decisionFilter,
        digestMode,
      })),
    setState: (patch) => {
      if (patch.view !== undefined) activeView = patch.view;
      if (patch.decisionFilter !== undefined) decisionFilter = patch.decisionFilter;
      if (patch.digestMode !== undefined) digestMode = patch.digestMode;
    },
    getDigestReviewRequested: () => data.digestReview.requested,
    getCurrentLocationUrl: () =>
      typeof window !== "undefined" ? new URL(window.location.href) : null,
    pushUrl: (nextUrl) => void goto(nextUrl, { shallow: true }),
    scrollToTop: () => {
      if (typeof window !== "undefined") {
        window.scrollTo(0, 0);
      }
    },
    onViewEvaluated: (view) => {
      const nextToken = tokenForView(view, untrack(() => revealedApiToken));
      if (!nextToken) apiTokenCopyStatus = null;
      revealedApiToken = nextToken;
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
    onRequestReadingHistoryLoad: () => {
      void loadReadingHistory();
    },
  });
  function syncFromUrl(url: Parameters<typeof readUrlViewState>[0]) {
    if (restoreFenced) {
      activeView = "settings";
      return;
    }
    urlNavigation.syncFromUrl(url);
  }
  function selectDecisionFilter(nextFilter: DecisionFilter) {
    const inDecisionsView = activeView === "decisions";
    recommendationsImmediate = inDecisionsView;
    readingHistoryImmediate = inDecisionsView;
    urlNavigation.selectDecisionFilter(nextFilter);
  }
  function toggleReadingDetails(id: number) {
    expandedReadingDetails = expandedReadingDetails.includes(id)
      ? expandedReadingDetails.filter((itemId) => itemId !== id)
      : [...expandedReadingDetails, id];
  }
  function toggleRecommendationDetails(id: number) {
    const next = new Set(expandedRecommendationDetails);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    expandedRecommendationDetails = next;
  }
  function toggleSynopsis(id: number) {
    const next = new Set(expandedSynopses);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    expandedSynopses = next;
  }
  function measureSynopsisOverflow(node: HTMLElement, id: number) {
    let currentId = id;
    const check = () => {
      if (untrack(() => expandedSynopses.has(currentId))) return;
      const overflows = node.scrollHeight > node.clientHeight + 1;
      untrack(() => {
        if (!measuredSynopses.has(currentId)) {
          const nextMeasured = new Set(measuredSynopses);
          nextMeasured.add(currentId);
          measuredSynopses = nextMeasured;
        }
        if (overflowingSynopses.has(currentId) !== overflows) {
          const nextOverflow = new Set(overflowingSynopses);
          if (overflows) nextOverflow.add(currentId);
          else nextOverflow.delete(currentId);
          overflowingSynopses = nextOverflow;
        }
      });
    };
    check();
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(check) : null;
    observer?.observe(node);
    return {
      update(nextId: number) {
        currentId = nextId;
        check();
      },
      destroy() {
        observer?.disconnect();
      },
    };
  }
  function readingSourceLabel(source: string) {
    return formatReadingSourceLabel(source);
  }
  function formatHistoryDate(value: string | null) {
    if (!value) return "Not provided";
    const date = new Date(value);
    return Number.isNaN(date.valueOf())
      ? value
      : date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }
  function go(view: View, nextDecisionFilter?: DecisionFilter) {
    if (restoreFenced && view !== "settings") {
      activeView = "settings";
      return;
    }
    urlNavigation.go(view, nextDecisionFilter);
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
      backupRecoverySection?.focus();
      return;
    }
    urlNavigation.goHome();
  }
  async function goToLibrarrSettings() {
    go("settings");
    await tick();
    const section = document.getElementById("librarr-settings");
    if (!section) return;
    section.scrollIntoView({
      behavior: motionScrollBehavior(),
      block: "start",
    });
    section.focus({ preventScroll: true });
  }
  async function goToCsvImportSettings() {
    go("settings");
    await tick();
    const section = document.getElementById("csv-import-settings");
    if (!section) return;
    section.scrollIntoView({
      behavior: motionScrollBehavior(),
      block: "start",
    });
    section.focus({ preventScroll: true });
  }
  function announceActionError(message: string) {
    notifications.announceError(message);
  }

  function announceActionSuccess(message: string) {
    notifications.announceSuccess(message);
  }

  function withPending(key: string, add: boolean) {
    const next = new Set(pendingActions);
    if (add) next.add(key);
    else next.delete(key);
    pendingActions = next;
  }

  const TRIAGE_KEY_PATTERN = /^(save|pass|later|restore|import)-(\d+)$/;
  type CardFocusSnapshot = {
    bookId: number | null;
    cardIndex: number;
    action: string | null;
  };
  let markReadFocusSnapshot: CardFocusSnapshot | null = null;

  function isFocusLost(): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!active || active === document.body || active === document.documentElement) {
      return true;
    }
    return !isFocusableTarget(active);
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
      (sourceEl?.closest("[data-read-menu-root]") ? "read-menu" : null);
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
      targets.push(`[data-read-menu-trigger="${snapshot.bookId}"]`);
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

  function dismissUndoNotification() {
    notifications.dismissUndo();
    void tick().then(() => {
      if (!isFocusLost()) return;
      resolveFocusTarget(
        resolveCardHandoffTargets(null, { preferPrimaryAction: true }),
      )?.focus({ preventScroll: true });
    });
  }

  function commitBookStatusDeltas(
    updates: readonly BookStatusDelta[],
    fallbackSnapshots?: ReadonlyMap<number, PageBook>,
  ) {
    if (!updates.length) return;
    const snapshots = new Map<number, PageBook>();
    for (const [id, snap] of undoBookSnapshots.entries()) {
      snapshots.set(id, snap.book);
    }
    if (fallbackSnapshots) {
      for (const [id, book] of fallbackSnapshots.entries()) {
        if (!snapshots.has(id)) snapshots.set(id, book);
      }
    }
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
      updates,
      {
        fallbackSnapshots: snapshots,
        queriedDecisionApiStatus: activeDecisionApiStatus,
        hasLoadedQueriedDecisions: queriedDecisionLoadedKey !== "",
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
    unfilteredDiscoverOffset = applied.unfilteredDiscoverOffset;
    unfilteredDecisionOffset = applied.unfilteredDecisionOffset;
    if (filteredDiscoverLoadedKey !== "") {
      filteredDiscoverOffset = applied.filteredDiscoverOffset;
    }
    if (queriedDecisionLoadedKey !== "") {
      queriedDecisionOffset = applied.queriedDecisionOffset;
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
  }

  function applyActionDelta(
    delta: ActionDeltaPayload | undefined,
    fallbackSnapshots?: ReadonlyMap<number, PageBook>,
  ) {
    if (!delta) return;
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
    }
    if (delta.books?.length) {
      commitBookStatusDeltas(delta.books, fallbackSnapshots);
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
    if (delta.sourceToggle) {
      const updatedSlices = applySourceEnabledToBookSlices(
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
        {
          id: delta.sourceToggle.id,
          enabled: Boolean(delta.sourceToggle.enabled),
          isDefault: delta.sourceToggle.isDefault,
        },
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
    }
    if (delta.profile) {
      workspaceProfile = {
        ...workspaceProfile,
        ...delta.profile,
      };
    }
    if (delta.apiTokenAdded) {
      const added = delta.apiTokenAdded;
      workspaceProfile = {
        ...workspaceProfile,
        api_tokens: [
          added,
          ...workspaceProfile.api_tokens.filter((token) => token.id !== added.id),
        ],
      };
    }
    if (
      typeof delta.apiTokenRevokedId === "number" &&
      !Array.isArray(delta.profile?.api_tokens)
    ) {
      workspaceProfile = {
        ...workspaceProfile,
        api_tokens: workspaceProfile.api_tokens.filter(
          (token) => token.id !== delta.apiTokenRevokedId,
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
      catalogQualityPoller.reset();
    } else if (delta.catalogAuditPatch) {
      workspaceCatalogQuality = {
        ...workspaceCatalogQuality,
        audit: {
          ...workspaceCatalogQuality.audit,
          ...delta.catalogAuditPatch,
        },
      };
      catalogQualityPoller.reset();
    }
  }

  function submitUndoDecision(key: string): SubmitFunction {
    type UndoFocusState = {
      restoredIds: number[];
      preUndoSnapshot: CardFocusSnapshot | null;
      optimisticFocusTarget: HTMLElement | null;
    };
    return createUndoDecisionSubmit<ActionResponseData, UndoFocusState>({
      key,
      setPending: withPending,
      startOptimistic: optimisticUndoDecision,
      clearUndoKey: (undoKey) => notifications.clearUndoKey(undoKey),
      announceError: announceActionError,
      onBeforeOptimistic: ({ formData }) => {
        const restoredIds = [
          ...new Set(
            formData
              .getAll("id")
              .map((value) => Number(value))
              .filter((id) => Number.isInteger(id)),
          ),
        ];
        const preUndoSnapshot =
          restoredIds
            .map((id) => captureCardFocusSnapshot(undefined, id))
            .find((item): item is CardFocusSnapshot => item !== null) ?? null;
        return {
          restoredIds,
          preUndoSnapshot,
          optimisticFocusTarget: null,
        };
      },
      onAfterOptimistic: (state) => {
        void tick().then(() => {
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
      onSuccess: (responseData) => {
        applyActionDelta(responseData?.delta);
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
              "[data-view-heading]",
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

  function submitMarkRead(bookId: number): SubmitFunction {
    const fallbackBook =
      markReadBook?.id === bookId
        ? { ...markReadBook }
        : allBooks.find((item) => item.id === bookId);
    const fallbackMap = fallbackBook
      ? new Map<number, PageBook>([[bookId, fallbackBook]])
      : undefined;
    return createMarkReadSubmit<ActionResponseData>({
      bookId,
      setError: (message) => {
        markReadError = message;
      },
      setPending: withPending,
      startOptimistic: optimisticShortlistRead,
      onSuccess: (responseData) => {
        applyActionDelta(responseData?.delta, fallbackMap);
        resetReadingHistory();
        notifications.clearUndoForBook(bookId);
      },
    });
  }

  const submitLogout: SubmitFunction = createLogoutSubmit({
    setPending: (pending) => withPending("logout", pending),
    closeMenu: () => {
      profileMenuOpen = false;
    },
    announceError: announceActionError,
  });

  function setPending(
    key: string,
    optimistic?: OptimisticFactory,
  ): SubmitFunction {
    type PendingFocusState = {
      cardSnapshot: CardFocusSnapshot | null;
      optimisticFocusTarget: HTMLElement | null;
    };
    return createPendingActionSubmit<ActionResponseData, PendingFocusState>({
      key,
      setPending: withPending,
      startOptimistic: optimistic,
      announceError: announceActionError,
      onBeforeOptimistic: ({ submitter }) => {
        if (key.startsWith("catalog-audit-")) {
          initialCatalogQualityAbortController?.abort();
          catalogQualityPoller.abortInFlight();
        }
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
        return {
          cardSnapshot,
          optimisticFocusTarget: null,
        };
      },
      onAfterOptimistic: (state) => {
        const snapshot = state.cardSnapshot;
        if (!snapshot) return;
        void tick().then(() => {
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
        return shouldReloadForSourceToggle({
          reloadWorkspace: typed?.reloadWorkspace,
          toggle: typed?.delta?.sourceToggle,
          activeBooks: [
            ...workspaceDiscoverBooks,
            ...additionalDiscoverBooks,
            ...filteredDiscoverBooks,
          ],
        });
      },
      reloadWorkspace: reloadActiveWorkspace,
      onSuccess: ({ key: actionKey, data: responseData, reloadedWorkspace }) => {
        if (!reloadedWorkspace) {
          applyActionDelta(responseData?.delta);
          if (
            actionKey === "source" ||
            actionKey.startsWith("refresh-source-") ||
            (typeof responseData?.message === "string" &&
              /\b(?:scan|refresh)\b.*\bqueued\b/i.test(responseData.message))
          ) {
            localScanningQueued = true;
          }
        } else {
          localScanningQueued = false;
          if (responseData?.delta?.catalogQuality) {
            workspaceCatalogQuality = responseData.delta.catalogQuality;
            hasLoadedCatalogQuality = true;
            catalogQualityPoller.reset();
          }
        }
        if (actionKey === "llm-rerank") {
          llmEnabledOverride = null;
          llmProviderOverride = null;
          llmApiUrlOverride = null;
          llmModelOverride = null;
        }
        if (actionKey === "sync") {
          resetClientPagination();
        }
        if (
          actionKey.startsWith("read-") ||
          actionKey.startsWith("shortlist-read-") ||
          (reloadedWorkspace && actionKey === "goodreads-rss") ||
          actionKey === "csv-import" ||
          actionKey === "goodreads-csv" ||
          actionKey === "restore-backup"
        ) {
          resetReadingHistory();
        }
        if (reloadedWorkspace) {
          if (activeView === "discover" && hasActiveDiscoverFilter) {
            reloadFilteredDiscover();
          }
          if (activeView === "decisions" && isQueriedDecisionMode) {
            reloadQueriedDecisions();
          }
        }
      },
      onFailureData: ({ data: failureData }) => {
        applyActionDelta(failureData?.delta);
      },
      onFinally: async ({ failed, submitter, state }) => {
        const snapshot = state.cardSnapshot;
        if (!snapshot) return;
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
      },
    });
  }

  function setPendingDigestBulk(): SubmitFunction {
    return setPending("shortlist-bulk", optimisticShortlistBulk);
  }

  function isPending(key: string) {
    return pendingActions.has(key);
  }

  function setSourceEditOpen(id: number, isOpen: boolean) {
    if (openSourceEditIds.has(id) === isOpen) return;
    const next = new Set(openSourceEditIds);
    if (isOpen) next.add(id);
    else next.delete(id);
    openSourceEditIds = next;
  }

  function sourceEditDraftValue(
    source: { id: number; label: string; url: string },
    field: "label" | "url",
  ) {
    const draft = sourceEditDrafts[source.id];
    if (draft) return draft[field];
    if (formState?.editSource?.id === source.id) return formState.editSource[field];
    return source[field];
  }

  function updateSourceEditDraft(
    source: { id: number; label: string; url: string },
    field: "label" | "url",
    value: string,
  ) {
    const existing = sourceEditDrafts[source.id] ?? {
      label: sourceEditDraftValue(source, "label"),
      url: sourceEditDraftValue(source, "url"),
    };
    sourceEditDrafts = {
      ...sourceEditDrafts,
      [source.id]: { ...existing, [field]: value },
    };
  }

  function enhanceSourceEdit(sourceId: number): SubmitFunction {
    return createSourceEditSubmit<ActionResponseData>({
      sourceId,
      setPending: withPending,
      saveDraft: (id, draft) => {
        sourceEditDrafts = {
          ...sourceEditDrafts,
          [id]: draft,
        };
      },
      clearDraft: (id) => {
        const nextDrafts = { ...sourceEditDrafts };
        delete nextDrafts[id];
        sourceEditDrafts = nextDrafts;
      },
      setOpen: setSourceEditOpen,
      announceError: announceActionError,
      onSuccess: (responseData) => {
        applyActionDelta(responseData?.delta);
        if (
          typeof responseData?.message === "string" &&
          /\bscan\b.*\bqueued\b/i.test(responseData.message)
        ) {
          localScanningQueued = true;
        }
      },
    });
  }

  function optimisticBookStatus(
    id: number,
    status: string,
    recordUndo = false,
  ): OptimisticChange | void {
    const discoverIndex = additionalDiscoverBooks.findIndex((item) => item.id === id);
    const decisionIndex = additionalDecisionBooks.findIndex((item) => item.id === id);
    const book = allBooks.find((item) => item.id === id);
    if (!book) return;
    if (recordUndo && ["saved", "rejected", "maybe_later"].includes(status)) {
      undoBookSnapshots.set(id, {
        book: { ...book },
        previousStatus: book.status,
        discoverIndex,
        decisionIndex,
      });
    } else if (status === "recommended" || status === "read") {
      undoBookSnapshots.delete(id);
    }
    const snapshot = { ...book };
    const previous = bookStatusOverrides[id];
    bookStatusOverrides = { ...bookStatusOverrides, [id]: status };
    return {
      commit: () => {
        if (bookStatusOverrides[id] !== status) return;
        commitBookStatusDeltas(
          [{ id, status }],
          new Map([[id, snapshot]]),
        );
      },
      rollback: () => {
        if (recordUndo) undoBookSnapshots.delete(id);
        if (bookStatusOverrides[id] !== status) return;
        const next = { ...bookStatusOverrides };
        if (previous === undefined) delete next[id];
        else next[id] = previous;
        bookStatusOverrides = next;
      },
    };
  }

  function optimisticDecision(formData: FormData) {
    const id = Number(formData.get("id"));
    const status = String(formData.get("status") ?? "");
    return Number.isInteger(id) && ["saved", "rejected", "maybe_later", "recommended"].includes(status)
      ? optimisticBookStatus(id, status, true)
      : undefined;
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
    const nextOverrides = { ...bookStatusOverrides };
    for (const entry of entries) {
      nextOverrides[entry.id] = entry.restoredStatus;
    }
    bookStatusOverrides = nextOverrides;
    return {
      commit: () => {
        const pendingCommits: BookStatusDelta[] = [];
        const fallbackMap = new Map<number, PageBook>();
        for (const entry of entries) {
          if (entry.snapshot) fallbackMap.set(entry.id, entry.snapshot);
          if (bookStatusOverrides[entry.id] === entry.restoredStatus) {
            pendingCommits.push({ id: entry.id, status: entry.restoredStatus });
          }
          undoBookSnapshots.delete(entry.id);
        }
        if (pendingCommits.length > 0) {
          commitBookStatusDeltas(pendingCommits, fallbackMap);
        }
      },
      rollback: () => {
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
      commit: () => {
        change?.commit?.();
        closeMarkRead();
      },
      rollback: () => change?.rollback?.(),
    };
  }

  async function saveReadHistoryDate(item: ReadingHistoryItem, explicitReadAt?: string | null) {
    if (pendingReadDateIds.has(item.id)) return;
    const rawDraft =
      explicitReadAt !== undefined
        ? explicitReadAt
        : (readDateDrafts[item.id] ?? toDateInputValue(item.read_at)).trim();
    const nextReadAt = rawDraft === null || rawDraft === "" ? null : rawDraft;
    if (nextReadAt !== null) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(nextReadAt)) {
        announceActionError("Enter a valid completion date (YYYY-MM-DD).");
        return;
      }
      if (nextReadAt > todayIsoDate) {
        announceActionError("Completion date cannot be in the future.");
        return;
      }
    }
    const snapshot = { ...item };
    const nextPending = new Set(pendingReadDateIds);
    nextPending.add(item.id);
    pendingReadDateIds = nextPending;
    readingHistory = readingHistory.map((entry) =>
      entry.id === item.id ? { ...entry, read_at: nextReadAt } : entry,
    );
    try {
      const response = await fetch(`/api/reading-history/${item.id}`, {
        method: "PUT",
        headers: { "content-type": "application/json", ...profileHeaders },
        body: JSON.stringify({ read_at: nextReadAt }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: Partial<ReadingHistoryItem> & { id: number };
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        throw new Error(payloadErrorMessage(payload, "Completion date could not be saved."));
      }
      const committed = payload.item;
      readingHistory = readingHistory.map((entry) =>
        entry.id === item.id
          ? {
              ...entry,
              read_at: committed && "read_at" in committed ? (committed.read_at ?? null) : nextReadAt,
              ...(committed?.source ? { source: committed.source } : {}),
            }
          : entry,
      );
      const nextDrafts = { ...readDateDrafts };
      delete nextDrafts[item.id];
      readDateDrafts = nextDrafts;
      announceActionSuccess(
        nextReadAt === null
          ? `Cleared completion date for "${item.title}".`
          : `Updated completion date for "${item.title}" to ${nextReadAt}.`,
      );
      invalidateReadingHistoryScores();
    } catch (error) {
      readingHistory = readingHistory.map((entry) =>
        entry.id === item.id ? snapshot : entry,
      );
      announceActionError(
        error instanceof Error
          ? error.message
          : "Completion date could not be saved. Your change was reverted.",
      );
    } finally {
      const donePending = new Set(pendingReadDateIds);
      donePending.delete(item.id);
      pendingReadDateIds = donePending;
    }
  }

  function optimisticImport(formData: FormData) {
    const id = Number(formData.get("id"));
    return Number.isInteger(id) ? optimisticBookStatus(id, "imported") : undefined;
  }

  function optimisticShortlistBulk(formData: FormData) {
    const ids = [...new Set(
      formData
        .getAll("ids")
        .map((value) => Number(value))
        .filter((id) => Number.isInteger(id)),
    )];
    const changes = ids.map((id) => optimisticBookStatus(id, "saved", true)).filter(Boolean) as OptimisticChange[];
    return {
      commit: () => {
        changes.forEach((change) => change.commit?.());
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

  function optimisticSourceSchedule(formData: FormData) {
    const nextValue = Number(formData.get("intervalHours"));
    if (!Number.isInteger(nextValue)) return;
    sourceScheduleOverride = nextValue;
    return {
      commit: () => {
        if (sourceScheduleOverride === nextValue) sourceScheduleOverride = null;
      },
      rollback: () => {
        if (sourceScheduleOverride === nextValue) sourceScheduleOverride = null;
      },
    };
  }

  const DEFAULT_EMBEDDING_MODELS: Record<string, string> = {
    local: "hashing-768",
    fastembed: "BAAI/bge-small-en-v1.5",
    ollama: "qwen3-embedding:0.6b",
    "openai-compatible": "",
  };

  function handleEmbeddingBackendChange(event: Event) {
    const nextBackend = (event.currentTarget as HTMLSelectElement).value;
    if (nextBackend === workspaceProfile.embedding_backend) {
      embeddingBackendOverride = null;
      embeddingModelOverride = null;
      return;
    }
    embeddingBackendOverride = nextBackend;
    embeddingModelOverride = DEFAULT_EMBEDDING_MODELS[nextBackend] ?? "";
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

  function optimisticEmbeddings(formData: FormData) {
    const nextBackend = String(formData.get("backend") ?? "");
    const nextModel = String(formData.get("model") ?? "");
    const nextUrl = String(formData.get("url") ?? "");
    embeddingBackendOverride = nextBackend;
    embeddingModelOverride = nextModel;
    embeddingUrlOverride = nextUrl;
    return {
      commit: () => {
        embeddingBackendOverride = null;
        embeddingModelOverride = null;
        embeddingUrlOverride = null;
      },
      rollback: () => {
        embeddingBackendOverride = null;
        embeddingModelOverride = null;
        embeddingUrlOverride = null;
      },
    };
  }

  function optimisticRevokeToken(formData: FormData) {
    const id = Number(formData.get("id"));
    if (!Number.isInteger(id)) return;
    const previous = revokedApiTokenIds.has(id);
    revokedApiTokenIds = new Set([...revokedApiTokenIds, id]);
    return {
      commit: () => {
        const next = new Set(revokedApiTokenIds);
        next.delete(id);
        revokedApiTokenIds = next;
      },
      rollback: () => {
        if (previous) return;
        const next = new Set(revokedApiTokenIds);
        next.delete(id);
        revokedApiTokenIds = next;
      },
    };
  }

  function optimisticDigestSettings(formData: FormData) {
    const previousOverrides = {
      enabled: digestEnabledOverride,
      onlyNew: digestOnlyNewOverride,
      discord: digestDiscordOverride,
      email: digestEmailOverride,
      day: digestDayOverride,
      time: digestTimeOverride,
      timezone: digestTimezoneOverride,
      minimumScore: digestMinimumScoreOverride,
      maximumBooks: digestMaximumBooksOverride,
      appUrl: digestAppUrlOverride,
      emailTo: digestEmailToOverride,
      emailFrom: digestEmailFromOverride,
      smtpHost: digestSmtpHostOverride,
      smtpPort: digestSmtpPortOverride,
      smtpSecurity: digestSmtpSecurityOverride,
    };
    const nextEnabled = formData.get("enabled") === "on";
    const nextOnlyNew = formData.get("onlyNew") === "on";
    const channels = formData.getAll("channels");
    const nextDiscord = channels.includes("discord");
    const nextEmail = channels.includes("email");
    digestEnabledOverride = nextEnabled;
    digestOnlyNewOverride = nextOnlyNew;
    digestDiscordOverride = nextDiscord;
    digestEmailOverride = nextEmail;
    return {
      commit: () => {
        digestEnabledOverride = null;
        digestOnlyNewOverride = null;
        digestDiscordOverride = null;
        digestEmailOverride = null;
        digestDayOverride = null;
        digestTimeOverride = null;
        digestTimezoneOverride = null;
        digestMinimumScoreOverride = null;
        digestMaximumBooksOverride = null;
        digestAppUrlOverride = null;
        digestEmailToOverride = null;
        digestEmailFromOverride = null;
        digestSmtpHostOverride = null;
        digestSmtpPortOverride = null;
        digestSmtpSecurityOverride = null;
        digestDiscordWebhook = "";
        digestClearDiscord = false;
        digestSmtpUsername = "";
        digestSmtpPassword = "";
        digestClearSmtpCredentials = false;
      },
      rollback: () => {
        digestEnabledOverride = previousOverrides.enabled;
        digestOnlyNewOverride = previousOverrides.onlyNew;
        digestDiscordOverride = previousOverrides.discord;
        digestEmailOverride = previousOverrides.email;
        digestDayOverride = previousOverrides.day;
        digestTimeOverride = previousOverrides.time;
        digestTimezoneOverride = previousOverrides.timezone;
        digestMinimumScoreOverride = previousOverrides.minimumScore;
        digestMaximumBooksOverride = previousOverrides.maximumBooks;
        digestAppUrlOverride = previousOverrides.appUrl;
        digestEmailToOverride = previousOverrides.emailTo;
        digestEmailFromOverride = previousOverrides.emailFrom;
        digestSmtpHostOverride = previousOverrides.smtpHost;
        digestSmtpPortOverride = previousOverrides.smtpPort;
        digestSmtpSecurityOverride = previousOverrides.smtpSecurity;
      },
    };
  }
  function formatRelease(value: string | null, kind: string | null = null) {
    if (!value) return "";
    const date = new Date(`${value}T00:00:00`);
    if (Number.isNaN(date.valueOf())) return "";
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const label = date.toLocaleDateString(
      "en-US",
      kind === "year"
        ? { year: "numeric" }
        : kind === "month"
          ? { month: "short", year: "numeric" }
          : { month: "short", day: "numeric", year: "numeric" },
    );
    return `${date < today ? "Published" : "Publishes"} ${label}`;
  }

  function formatBackupTime(value: string | null) {
    if (!value) return "No successful backup yet";
    const date = new Date(value);
    return Number.isNaN(date.valueOf()) ? "Unknown" : date.toLocaleString();
  }

  function formatBackupSize(bytes: number) {
    if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  }

  function formatStorageSize(bytes: number | undefined) {
    const safe = Math.max(0, Number(bytes ?? 0));
    if (safe === 0) return "0 KB";
    if (safe < 1024 * 1024) return `${Math.max(1, Math.round(safe / 1024))} KB`;
    if (safe < 1024 * 1024 * 1024) return `${(safe / (1024 * 1024)).toFixed(1)} MB`;
    return `${(safe / (1024 * 1024 * 1024)).toFixed(2)} GB`;
  }

  function evidencePercent(usedBytes: number | undefined, quotaBytes: number | undefined) {
    const quota = Math.max(1, Number(quotaBytes ?? 512 * 1024 * 1024));
    const used = Math.max(0, Number(usedBytes ?? 0));
    return Math.min(100, Math.round((used / quota) * 100));
  }

  async function fetchInitialFilteredDiscover(
    key: string,
    searchQuery: string,
    selectedGenre: string,
  ) {
    const capturedProfileId = data.user?.profile_id ?? "";
    await runPagedRecommendationsRequest<PageBook>({
      query: {
        status: "recommended",
        limit: DISCOVER_PAGE_SIZE,
        offset: 0,
        search: searchQuery,
        genre: selectedGenre,
      },
      headers: profileHeaders,
      fallbackError: "Recommendations could not be loaded.",
      getController: () => discoverFilterAbortController,
      setController: (controller) => {
        discoverFilterAbortController = controller;
      },
      setLoading: (loading) => {
        discoverLoading = loading;
      },
      setError: (message) => {
        discoverLoadError = message;
      },
      isCurrent: () =>
        activeView === "discover" &&
        activeDiscoverFilterKey === key &&
        (data.user?.profile_id ?? "") === capturedProfileId,
      onSuccess: (result) => {
        filteredDiscoverBooks = result.items;
        filteredDiscoverOffset = result.items.length;
        filteredDiscoverHasMore = result.hasMore;
        filteredDiscoverLoadedKey = key;
        filteredDiscoverPending = false;
        discoverVisibleCount = DISCOVER_PAGE_SIZE;
        recommendationsImmediate = true;
      },
      onError: () => {
        filteredDiscoverBooks = [];
        filteredDiscoverOffset = 0;
        filteredDiscoverHasMore = false;
        filteredDiscoverLoadedKey = key;
        filteredDiscoverPending = false;
      },
    });
  }

  function reloadFilteredDiscover() {
    if (!hasActiveDiscoverFilter) return;
    recommendationsImmediate = true;
    filteredDiscoverPending = true;
    void fetchInitialFilteredDiscover(
      activeDiscoverFilterKey,
      discoverSearch.trim(),
      discoverGenre.trim(),
    );
  }

  async function loadMoreDiscover() {
    if (discoverLoading || filteredDiscoverPending || digestRequested) return;
    if (discoverVisibleCount < discoverViewBooks.length) {
      recommendationsImmediate = true;
      discoverVisibleCount = Math.min(
        discoverVisibleCount + DISCOVER_PAGE_SIZE,
        discoverViewBooks.length,
      );
      return;
    }
    if (!effectiveDiscoverHasMore) return;

    const filteredMode = hasActiveDiscoverFilter;
    const expectedFilterKey = activeDiscoverFilterKey;
    const capturedProfileId = data.user?.profile_id ?? "";
    const offset = filteredMode ? filteredDiscoverOffset : unfilteredDiscoverOffset;
    await runPagedRecommendationsRequest<PageBook>({
      query: {
        status: "recommended",
        limit: DISCOVER_PAGE_SIZE,
        offset,
        ...(filteredMode
          ? {
              search: discoverSearch.trim(),
              genre: discoverGenre.trim(),
            }
          : {}),
      },
      headers: profileHeaders,
      fallbackError: "Recommendations could not be loaded.",
      getController: () => discoverFilterAbortController,
      setController: (controller) => {
        discoverFilterAbortController = controller;
      },
      setLoading: (loading) => {
        discoverLoading = loading;
      },
      setError: (message) => {
        discoverLoadError = message;
      },
      isCurrent: () =>
        activeView === "discover" &&
        (data.user?.profile_id ?? "") === capturedProfileId &&
        (!filteredMode || activeDiscoverFilterKey === expectedFilterKey),
      onSuccess: (result) => {
        if (filteredMode) {
          const appended = appendPagedBooks({
            current: filteredDiscoverBooks,
            incoming: result.items,
            offset,
          });
          filteredDiscoverBooks = appended.items;
          filteredDiscoverOffset = appended.nextOffset;
          filteredDiscoverHasMore = result.hasMore;
        } else {
          const appended = appendPagedBooks({
            current: additionalDiscoverBooks,
            incoming: result.items,
            offset,
            exclude: workspaceDiscoverBooks,
          });
          additionalDiscoverBooks = appended.items;
          unfilteredDiscoverOffset = appended.nextOffset;
          unfilteredDiscoverHasMore = result.hasMore;
        }
        recommendationsImmediate = true;
        discoverVisibleCount += DISCOVER_PAGE_SIZE;
      },
    });
  }

  async function fetchInitialQueriedDecisions(
    key: string,
    apiStatus: RecommendationsStatus,
    searchQuery: string,
    selectedGenre: string,
  ) {
    const capturedProfileId = data.user?.profile_id ?? "";
    await runPagedRecommendationsRequest<PageBook>({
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
        queriedDecisionsHasMore = result.hasMore;
        queriedDecisionLoadedKey = key;
        queriedDecisionPending = false;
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
    recommendationsImmediate = true;
    queriedDecisionPending = true;
    void fetchInitialQueriedDecisions(
      activeDecisionQueryKey,
      activeDecisionApiStatus,
      decisionsSearch.trim(),
      decisionsGenre.trim(),
    );
  }

  async function loadMoreDecisions() {
    if (decisionsLoading || queriedDecisionPending || !decisionsHasMore) return;
    const queriedMode = isQueriedDecisionMode;
    const expectedKey = activeDecisionQueryKey;
    const capturedProfileId = data.user?.profile_id ?? "";
    const apiStatus = activeDecisionApiStatus;
    const offset = queriedMode ? queriedDecisionOffset : unfilteredDecisionOffset;
    await runPagedRecommendationsRequest<PageBook>({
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
        if (queriedMode) {
          const appended = appendPagedBooks({
            current: queriedDecisionBooks,
            incoming: result.items,
            offset,
          });
          queriedDecisionBooks = appended.items;
          queriedDecisionOffset = appended.nextOffset;
          queriedDecisionsHasMore = result.hasMore;
        } else {
          const appended = appendPagedBooks({
            current: additionalDecisionBooks,
            incoming: result.items,
            offset,
            exclude: workspaceDecisions,
          });
          additionalDecisionBooks = appended.items;
          unfilteredDecisionOffset = appended.nextOffset;
          decisionsHasMoreOverride = result.hasMore;
        }
        recommendationsImmediate = true;
      },
    });
  }

  function toggleDigestBook(id: number) {
    const next = new Set(selectedDigestIds);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    selectedDigestIds = next;
  }

  function selectVisibleDigestBooks(books: Array<{ id: number; status: string }>) {
    selectedDigestIds = new Set(
      books.filter((book) => book.status === "recommended").map((book) => book.id),
    );
  }

  function clearDigestSelection() {
    selectedDigestIds = new Set();
  }

  function exitDigestMode() {
    digestMode = false;
    clearDigestSelection();
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.delete("digest");
      url.searchParams.delete("digest_period");
      void goto(url, { shallow: true });
    }
  }

  function formatSourceScan(value: string | null, status: string | null) {
    return formatSourceScanStatus(value, status);
  }

  function formatDeliveryDate(value: string | null | undefined) {
    if (!value) return "";
    const date = new Date(value.includes("T") ? value : `${value.replace(" ", "T")}Z`);
    return Number.isNaN(date.valueOf()) ? "" : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }

  function resultText(result: LibrarrResult, keys: string[], fallback: string) {
    for (const key of keys) {
      const value = result[key];
      if (typeof value === "string" && value.trim()) return value.trim();
      if (typeof value === "number") return String(value);
      if (Array.isArray(value)) {
        const values = value
          .filter(
            (item) => typeof item === "string" || typeof item === "number",
          )
          .map(String)
          .filter(Boolean);
        if (values.length) return values.join(", ");
      }
      if (value && typeof value === "object") {
        for (const nestedKey of ["url", "href", "name", "title"]) {
          const nested = (value as Record<string, unknown>)[nestedKey];
          if (typeof nested === "string" && nested.trim()) return nested.trim();
        }
      }
    }
    return fallback;
  }
  function resultCover(result: LibrarrResult) {
    const value = resultText(
      result,
      ["cover_url", "coverUrl", "cover", "image", "thumbnail", "poster"],
      "",
    );
    try {
      const parsed = new URL(value);
      return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : "";
    } catch {
      return "";
    }
  }
  function resultTitle(result: LibrarrResult) {
    return resultText(result, ["title", "name"], "Untitled result");
  }
  function resultAuthor(result: LibrarrResult) {
    return resultText(
      result,
      ["author", "authors", "artist"],
      "Author unavailable",
    );
  }
  function resultFormat(result: LibrarrResult) {
    return resolveLibrarrResultFormat(result, librarrSearchedMediaType);
  }
  function resultScore(result: LibrarrResult) {
    const value = result.score;
    return typeof value === "number" && Number.isFinite(value)
      ? Math.max(0, Math.min(100, value))
      : null;
  }
  const highConfidenceLibrarrResults = $derived(
    librarrResults
      .map((result, index) => ({ result, index, score: resultScore(result) }))
      .filter((item): item is { result: LibrarrResult; index: number; score: number } => item.score !== null && item.score >= 90),
  );
  const librarrStatusMessage = $derived(
    formatLibrarrSearchStatus({
      state: librarrSearchState,
      resultCount: librarrResults.length,
      mediaType: librarrSearchedMediaType,
    }),
  );
  const librarrSearchImmediate = $derived(
    librarrSearchState === "ready" ||
      (librarrSearchState === "searching" && librarrResults.length === 0),
  );
  function resultKey(result: LibrarrResult, index: number) {
    return `${resultIdentity(result)}-${index}`;
  }
  function resultIdentity(result: LibrarrResult) {
    return resultText(
      result,
      ["id", "guid", "isbn", "asin"],
      `${resultTitle(result)}-${resultAuthor(result)}-${resultFormat(result)}`,
    ).trim().toLocaleLowerCase();
  }
  function openLibrarrSearch(book: {
    id: number;
    title: string;
    author: string;
  }) {
    if (!librarrConnected) return;
    librarrSearchBook = book;
    librarrQuery = `${book.title} ${book.author}`.trim().slice(0, 200);
    librarrMediaType = configuredLibrarrMediaType;
    librarrSearchedMediaType = configuredLibrarrMediaType;
    librarrResults = [];
    librarrSearchState = "idle";
    librarrSearchError = "";
    librarrSearchMessage = "";
    librarrAdded = new Set();
    librarrSearchOpen = true;
    void searchLibrarr();
  }
  function openMarkRead(book: PageBook, options: { historical?: boolean } = {}) {
    const snapshot = captureCardFocusSnapshot(undefined, book.id);
    markReadFocusSnapshot = {
      bookId: book.id,
      cardIndex: snapshot?.cardIndex ?? 0,
      action: options.historical ? "read-menu" : (snapshot?.action ?? "mark-read"),
    };
    openReadMenuId = null;
    markReadBook = book;
    markReadRating = 0;
    markReadHistorical = Boolean(options.historical);
    markReadDate = "";
    markReadError = "";
  }
  function closeMarkRead() {
    markReadBook = null;
    markReadRating = 0;
    markReadHistorical = false;
    markReadDate = "";
    markReadError = "";
  }
  function closeLibrarrSearch() {
    librarrSearchAbortController?.abort();
    librarrSearchAbortController = null;
    librarrSearchOpen = false;
  }

  function recordBookEvent(
    candidateId: number,
    eventType: "visible" | "detail_open" | "source_open" | "librarr_search" | "librarr_import",
    metadata: Record<string, unknown> = {},
  ) {
    const runId = String(allBooks.find((book) => book.id === candidateId)?.recommendation_run_id || "");
    telemetry.enqueue({
      candidate_id: candidateId,
      event_type: eventType,
      ...(runId.length >= 8 ? { run_id: runId } : {}),
      metadata,
    });
  }

  function trackRecommendation(
    node: HTMLElement,
    detail: { candidateId: number },
  ) {
    let sent = false;
    const markVisible = () => {
      if (sent) return;
      sent = true;
      recordBookEvent(detail.candidateId, "visible");
      observer?.disconnect();
    };
    const observer =
      typeof IntersectionObserver === "undefined"
        ? undefined
        : new IntersectionObserver(
            (entries) => {
              if (entries.some((entry) => entry.isIntersecting)) markVisible();
            },
            { threshold: 0.25 },
          );
    if (observer) observer.observe(node);
    else markVisible();
    return {
      destroy() {
        observer?.disconnect();
      },
    };
  }

  async function copyApiToken() {
    apiTokenCopyStatus = null;
    await tick();
    apiTokenCopyStatus = await copyApiTokenText(
      revealedApiToken ?? "",
      navigator.clipboard,
    );
  }

  $effect(() => {
    if (formState?.token) {
      revealedApiToken = formState.token;
      apiTokenCopyStatus = null;
    } else if (formState) {
      revealedApiToken = null;
      apiTokenCopyStatus = null;
    }
  });

  const neededHydrationTarget = $derived(
    resolveNeededHydrationTarget({
      activeView,
      decisionFilter,
      hydrated: hydratedSlices,
      restoreFenced,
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
    const nextProfileId = data.user?.profile_id;
    if (previousProfileId === nextProfileId) return;
    previousProfileId = nextProfileId;
    sliceHydrationGeneration += 1;
    sliceHydrationAbortController?.abort();
    sliceHydrationAbortController = null;
    sliceHydrationErrors = {
      discover: "",
      saved: "",
      decisions: "",
      settings: "",
    };
    workspaceBackupStatus = data.backupStatus;
    hasLoadedCatalogQuality = Boolean(data.catalogQuality);
    workspaceCatalogQuality = data.catalogQuality ?? EMPTY_CATALOG_QUALITY;
    catalogQualityPoller.reset();
    localScanningQueued = false;
    resetClientPagination();
    resetReadingHistory();
  });

  $effect(() => {
    const currentUrl = page.shallow?.url ?? page.url;
    syncFromUrl(currentUrl);
  });

  $effect(() => {
    if (
      activeView === "decisions" &&
      decisionFilter === "read" &&
      readingHistoryState === "idle"
    ) {
      void loadReadingHistory();
    }
  });

  $effect(() => {
    const isOpen = activeView === "decisions" && decisionFilter === "read";
    const ready = readingHistoryState === "ready";
    const sort = readingHistorySort;
    const visible = visibleReadingHistory;
    const matching = matchingReadingHistory;
    void sort;
    void visible;
    void matching;
    if (!ready) return;
    untrack(() => {
      if (isOpen || bufferedReadingHistoryScoreCount > 0) {
        void readingHistoryScoreController.sync();
      }
    });
  });

  $effect(() => {
    const nextData = data;
    const nextBooks = data.books;
    const nextRecommendationsHasMore = Boolean(data.recommendations_has_more);
    const nextDecisions = data.decisions;
    const nextDecisionsHasMore = Boolean(data.decisions_has_more);
    if (
      previousServerData === nextData &&
      previousDataBooks === nextBooks &&
      previousDataRecommendationsHasMore === nextRecommendationsHasMore &&
      previousDataDecisions === nextDecisions &&
      previousDataDecisionsHasMore === nextDecisionsHasMore
    ) {
      return;
    }
    const serverDataChanged = previousServerData !== nextData;
    const prevDiscover = untrack(() => additionalDiscoverBooks);
    const prevDecisions = untrack(() => additionalDecisionBooks);
    const prevDiscoverHasMore = untrack(() => unfilteredDiscoverHasMore);
    const prevDecisionsOverride = untrack(() => decisionsHasMoreOverride);
    previousServerData = nextData;
    previousDataBooks = nextBooks;
    previousDataRecommendationsHasMore = nextRecommendationsHasMore;
    previousDataDecisions = nextDecisions;
    previousDataDecisionsHasMore = nextDecisionsHasMore;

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
        catalogQualityPoller.reset();
      }
      if (untrack(() => readingHistoryState) !== "idle") {
        untrack(() => resetReadingHistory());
      }
    }
    workspaceDiscoverBooks = nextHydrated.discover ? split.discoverBooks : [];
    workspaceShortlistBooks = nextHydrated.saved ? split.shortlistBooks : [];
    workspaceDecisions = nextHydrated.decisions ? nextDecisions : [];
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
    detachedBooks = new Map();
    bookStatusOverrides = {};

    if (nextHydrated.discover || nextHydrated.decisions) {
      const reconciled = reconcilePagedBooks(
        nextHydrated.discover ? split.discoverBooks : [],
        nextHydrated.decisions ? nextDecisions : [],
        nextHydrated.discover ? prevDiscover : [],
        nextHydrated.decisions ? prevDecisions : [],
      );
      additionalDiscoverBooks = reconciled.additionalDiscoverBooks;
      additionalDecisionBooks = reconciled.additionalDecisionBooks;
      unfilteredDiscoverOffset = nextHydrated.discover
        ? split.discoverBooks.filter((book) => book.status === "recommended")
            .length + reconciled.additionalDiscoverBooks.length
        : 0;
      unfilteredDiscoverHasMore = nextHydrated.discover
        ? nextRecommendationsHasMore &&
          (prevDiscover.length > 0 ? prevDiscoverHasMore : true)
        : false;
      unfilteredDecisionOffset = nextHydrated.decisions
        ? nextDecisions.length + reconciled.additionalDecisionBooks.length
        : 0;
      decisionsHasMoreOverride = !nextHydrated.decisions || !nextDecisionsHasMore
        ? false
        : prevDecisions.length > 0 && prevDecisionsOverride === false
          ? false
          : null;
    } else {
      additionalDiscoverBooks = [];
      additionalDecisionBooks = [];
      unfilteredDiscoverOffset = 0;
      unfilteredDiscoverHasMore = false;
      unfilteredDecisionOffset = 0;
      decisionsHasMoreOverride = false;
    }

    if (!nextHydrated.discover) {
      filteredDiscoverBooks = [];
      filteredDiscoverOffset = 0;
      filteredDiscoverHasMore = false;
      filteredDiscoverLoadedKey = "";
      filteredDiscoverPending = false;
    } else {
      filteredDiscoverLoadedKey = "";
    }

    if (!nextHydrated.decisions) {
      queriedDecisionBooks = [];
      queriedDecisionOffset = 0;
      queriedDecisionsHasMore = false;
      queriedDecisionLoadedKey = "";
      queriedDecisionPending = false;
    } else {
      queriedDecisionLoadedKey = "";
    }

    workspaceShortlistCount =
      typeof data.shortlistCount === "number"
        ? data.shortlistCount
        : split.shortlistBooks.length;
    baselineShortlistIds = collectShortlistBookIds([
      workspaceShortlistBooks,
      workspaceDiscoverBooks,
      workspaceDecisions,
      data.digestReview.books,
    ]);
    discoverLoadError = "";
    decisionsLoadError = "";
  });

  $effect(() => {
    const nextDigestBooks = data.digestReview.books;
    if (previousDataDigestBooks === nextDigestBooks) return;
    previousDataDigestBooks = nextDigestBooks;
    workspaceDigestBooks = nextDigestBooks;
  });

  $effect(() => {
    const nextHistory = data.history;
    const nextReadCount = data.readCount;
    if (previousDataHistory === nextHistory && previousDataReadCount === nextReadCount) {
      return;
    }
    const historyChanged = previousDataHistory !== nextHistory;
    previousDataHistory = nextHistory;
    previousDataReadCount = nextReadCount;
    workspaceHistory = nextHistory;
    workspaceReadCount = nextReadCount;
    if (historyChanged) {
      untrack(() => ratingController.reconcileServerHistory());
    }
  });

  $effect(() => {
    const nextSources = data.sources;
    if (previousDataSources === nextSources) return;
    previousDataSources = nextSources;
    workspaceSources = nextSources;
  });

  $effect(() => {
    const nextProfile = data.profile;
    if (previousDataProfile === nextProfile) return;
    previousDataProfile = nextProfile;
    workspaceProfile = nextProfile;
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
    catalogQualityPoller.reset();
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
    const nextSearch = discoverSearch;
    const nextGenre = discoverGenre;
    if (
      previousDiscoverSearch === nextSearch &&
      previousDiscoverGenre === nextGenre
    ) {
      return;
    }
    previousDiscoverSearch = nextSearch;
    previousDiscoverGenre = nextGenre;
    discoverVisibleCount = DISCOVER_PAGE_SIZE;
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
    const selectedGenre = discoverGenre.trim();
    if (!filtered) {
      discoverFilterAbortController?.abort();
      discoverFilterAbortController = null;
      filteredDiscoverPending = false;
      filteredDiscoverBooks = [];
      filteredDiscoverOffset = 0;
      filteredDiscoverHasMore = false;
      filteredDiscoverLoadedKey = "";
      discoverLoading = false;
      discoverLoadError = "";
      return;
    }
    if (!inDiscover) {
      discoverFilterAbortController?.abort();
      discoverFilterAbortController = null;
      filteredDiscoverPending = false;
      discoverLoading = false;
      return;
    }
    if (loadedKey === key) return;
    filteredDiscoverPending = true;
    discoverLoadError = "";
    discoverFilterDebounceTimer = setTimeout(() => {
      discoverFilterDebounceTimer = null;
      void fetchInitialFilteredDiscover(key, searchQuery, selectedGenre);
    }, FILTER_DEBOUNCE_MS);
    return () => {
      if (discoverFilterDebounceTimer) {
        clearTimeout(discoverFilterDebounceTimer);
        discoverFilterDebounceTimer = null;
      }
    };
  });

  $effect(() => {
    if (decisionQueryDebounceTimer) {
      clearTimeout(decisionQueryDebounceTimer);
      decisionQueryDebounceTimer = null;
    }
    const inDecisions = activeView === "decisions";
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
    if (!inDecisions) {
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
    if (!hydratedSlices.discover) return;
    const selected = discoverGenre.trim().toLowerCase();
    if (selected && !discoverGenres.some((genre) => genre.toLowerCase() === selected)) {
      discoverGenre = "";
    }
  });

  $effect(() => {
    if (!hydratedSlices.saved) return;
    const selected = savedGenre.trim().toLowerCase();
    if (selected && !savedGenres.some((genre) => genre.toLowerCase() === selected)) {
      savedGenre = "";
    }
  });

  $effect(() => {
    if (decisionFilter === "read" || !hydratedSlices.decisions) return;
    const selected = decisionsGenre.trim().toLowerCase();
    if (selected && !decisionGenres.some((genre) => genre.toLowerCase() === selected)) {
      decisionsGenre = "";
    }
  });
  function handleLibrarrMediaTypeChange(event: Event) {
    const nextMediaType: MediaType =
      (event.currentTarget as HTMLSelectElement).value === "ebook"
        ? "ebook"
        : "audiobook";
    librarrMediaType = nextMediaType;
    librarrSearchAbortController?.abort();
    librarrSearchAbortController = null;
    const action = librarrFormatChangeAction(librarrQuery, nextMediaType);
    if (action.shouldSearch) {
      void searchLibrarr();
      return;
    }
    librarrSearchedMediaType = action.searchedMediaType;
    librarrResults = [];
    librarrAdded = new Set();
    librarrSearchState = action.state;
    librarrSearchError = "";
    librarrSearchMessage = "";
  }
  async function searchLibrarr() {
    const query = librarrQuery.trim();
    librarrSearchAbortController?.abort();
    librarrSearchAbortController = null;
    if (query.length < 2) {
      librarrSearchState = "error";
      librarrSearchError = "Enter at least two characters.";
      return;
    }
    const searchedMediaType = librarrMediaType;
    librarrSearchedMediaType = searchedMediaType;
    const controller = new AbortController();
    librarrSearchAbortController = controller;
    librarrResults = [];
    librarrAdded = new Set();
    librarrSearchState = "searching";
    librarrSearchError = "";
    librarrSearchMessage = "";
    try {
      const params = new URLSearchParams({
        q: query,
        media_type: searchedMediaType,
      });
      if (librarrSearchBook) recordBookEvent(librarrSearchBook.id, "librarr_search", { query });
      let response = await fetch(`/api/librarr/search/stream?${params.toString()}`, {
        headers: { accept: "text/event-stream", ...profileHeaders },
        signal: controller.signal,
      });
      if (librarrSearchAbortController !== controller) return;
      const isEventStream = response.headers
        .get("content-type")
        ?.toLowerCase()
        .startsWith("text/event-stream");
      const streamUnsupported = [404, 405, 501].includes(response.status) ||
        (response.ok && !isEventStream);
      if (streamUnsupported) {
        await response.body?.cancel().catch(() => {});
        response = await fetch(`/api/librarr/search?${params.toString()}`, {
          headers: profileHeaders,
          signal: controller.signal,
        });
        if (librarrSearchAbortController !== controller) return;
        const payload = (await response.json().catch(() => ({}))) as {
          results?: unknown[];
          message?: string;
          detail?: string;
        };
        if (!response.ok)
          throw new Error(payloadErrorMessage(payload, "Librarr search failed."));
        librarrResults = Array.isArray(payload.results)
          ? payload.results.filter((item): item is LibrarrResult =>
              Boolean(item && typeof item === "object" && !Array.isArray(item)),
            )
          : [];
        if (librarrSearchAbortController === controller) {
          librarrSearchState = "ready";
        }
      } else {
        if (!response.ok) {
          const payload = (await response.json().catch(() => ({}))) as {
            message?: string;
            detail?: string;
          };
          throw new Error(payloadErrorMessage(payload, "Librarr search failed."));
        }
        if (!isEventStream) throw new Error("Librarr did not return a search stream.");
        const progress = await readLibrarrSearchStream(response, (results) => {
          if (librarrSearchAbortController === controller) librarrResults = results;
        });
        if (librarrSearchAbortController !== controller) return;
        const outcome = finalizeLibrarrStreamState(
          progress.completed,
          librarrResults.length,
        );
        librarrSearchState = outcome.state;
        librarrSearchError = outcome.error;
      }
    } catch (error) {
      if (controller.signal.aborted || librarrSearchAbortController !== controller) return;
      librarrSearchState = "error";
      librarrSearchError =
        error instanceof Error ? error.message : "Librarr search failed.";
    } finally {
      if (librarrSearchAbortController === controller) {
        librarrSearchAbortController = null;
      }
    }
  }
  async function addLibrarrResult(result: LibrarrResult, index: number, closeAfter = true) {
    const identity = resultIdentity(result);
    if (librarrAdded.has(identity)) return;
    librarrAddingKey = identity;
    librarrAdded = new Set([...librarrAdded, identity]);
    librarrSearchError = "";
    librarrSearchMessage = "";
    try {
      const runId = librarrSearchBook
        ? String(allBooks.find((book) => book.id === librarrSearchBook?.id)?.recommendation_run_id || "").trim()
        : "";
      const response = await fetch("/api/librarr/download", {
        method: "POST",
        headers: { "content-type": "application/json", ...profileHeaders },
        body: JSON.stringify(
          buildLibrarrDownloadPayload(
            librarrSearchedMediaType,
            result,
            librarrSearchBook?.id,
            runId,
          ),
        ),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        candidate?: { id?: unknown; status?: unknown };
        message?: string;
        detail?: string;
      };
      if (!response.ok)
        throw new Error(payloadErrorMessage(payload, "Librarr could not add that book."));
      const candidateId =
        typeof payload.candidate?.id === "number" && Number.isInteger(payload.candidate.id)
          ? payload.candidate.id
          : librarrSearchBook?.id;
      const candidateStatus =
        typeof payload.candidate?.status === "string" && payload.candidate.status
          ? payload.candidate.status
          : candidateId !== undefined &&
              allBooks.find((book) => book.id === candidateId)?.status !== "read"
            ? "imported"
            : undefined;
      if (candidateId !== undefined && candidateStatus) {
        commitBookStatusDeltas([{ id: candidateId, status: candidateStatus }]);
      }
      if (librarrSearchBook) recordBookEvent(librarrSearchBook.id, "librarr_import", { result_index: index });
      librarrSearchMessage = `${resultTitle(result)} added to Librarr.`;
      if (closeAfter) {
        announceActionSuccess(`${resultTitle(result)} added to Librarr.`);
        closeLibrarrSearch();
      }
      return true;
    } catch (error) {
      const nextAdded = new Set(librarrAdded);
      nextAdded.delete(identity);
      librarrAdded = nextAdded;
      librarrSearchError =
        error instanceof Error
          ? error.message
          : "Librarr could not add that book.";
      return false;
    } finally {
      if (librarrAddingKey === identity) librarrAddingKey = null;
    }
  }
  async function addHighConfidenceLibrarrResults() {
    if (!highConfidenceLibrarrResults.length || librarrAddingKey !== null || librarrBulkAdding) return;
    librarrBulkAdding = true;
    librarrSearchError = "";
    librarrSearchMessage = "";
    let added = 0;
    let failed = 0;
    for (const item of highConfidenceLibrarrResults) {
      const success = await addLibrarrResult(item.result, item.index, false);
      if (success) added += 1;
      else failed += 1;
    }
    librarrBulkAdding = false;
    if (failed) {
      librarrSearchMessage = added ? `${added} high-confidence match${added === 1 ? "" : "es"} added.` : "No high-confidence matches were added.";
      librarrSearchError = `${failed} match${failed === 1 ? "" : "es"} could not be added. Review the remaining results and try again.`;
    } else if (added) {
      announceActionSuccess(`${added} high-confidence match${added === 1 ? "" : "es"} added to Librarr.`);
      closeLibrarrSearch();
    }
  }

  $effect(() => {
    if (restoreFenced) {
      if (activeView !== "settings") {
        activeView = "settings";
      }
      const entering = !wasRestoreFenced;
      wasRestoreFenced = true;
      void tick().then(() => {
        if (
          entering ||
          (typeof document !== "undefined" &&
            document.activeElement === document.body)
        ) {
          backupRecoverySection?.focus();
        }
      });
    } else if (wasRestoreFenced) {
      wasRestoreFenced = false;
      urlNavigation.syncFromUrl(page.shallow?.url ?? page.url);
    }
  });

  onMount(() => {
    if (restoreFenced) {
      backupRecoverySection?.focus();
    }
    const onPopState = () => {
      syncFromUrl(new URL(window.location.href));
    };
    const onKeydown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && openReadMenuId !== null) {
        const menuId = openReadMenuId;
        openReadMenuId = null;
        document.querySelector<HTMLButtonElement>(`[data-read-menu-trigger="${menuId}"]`)?.focus();
      }
    };
    const onPointerDown = (event: PointerEvent) => {
      const target = event.target;
      if (openReadMenuId !== null && target instanceof Node) {
        const menuRoot = document.querySelector<HTMLElement>(`[data-read-menu-root="${openReadMenuId}"]`);
        if (menuRoot && !menuRoot.contains(target)) openReadMenuId = null;
      }
    };
    window.addEventListener("popstate", onPopState);
    window.addEventListener("keydown", onKeydown);
    document.addEventListener("pointerdown", onPointerDown);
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
              const body = new URLSearchParams({
                id: String(id),
                status: "saved",
                run_id: String(targetBook.recommendation_run_id || ""),
                ...(data.user?.profile_id
                  ? { __profile_id: data.user.profile_id }
                  : {}),
              });
              const snapshot = { ...targetBook };
              const change = optimisticBookStatus(id, "saved");
              try {
                const response = await fetch("?/decide", {
                  method: "POST",
                  headers: {
                    accept: "application/json",
                    "content-type": "application/x-www-form-urlencoded",
                    "x-sveltekit-action": "true",
                    ...profileHeaders,
                  },
                  body,
                });
                if (!response.ok) {
                  const payload = await response.json().catch(() => ({}));
                  throw new Error(payloadErrorMessage(payload, "Could not shortlist that book."));
                }
                const actionResult = deserialize(await response.text());
                if (actionResult.type === "failure" || actionResult.type === "error") {
                  throw new Error(
                    actionResultMessage(actionResult, "Could not shortlist that book."),
                  );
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
                  );
                } else {
                  commitBookStatusDeltas(
                    [{ id, status: "saved" }],
                    new Map([[id, snapshot]]),
                  );
                }
                change?.commit?.();
                go("saved");
                return { id, status: "saved" };
              } catch (error) {
                change?.rollback?.();
                announceActionError(
                  error instanceof Error ? error.message : "Could not shortlist that book.",
                );
                throw error;
              }
            },
          },
          { signal: lifecycle.signal },
        ),
      ).catch(() => undefined);
    }
    return () => {
      lifecycle.abort();
      notifications.destroy();
      if (discoverFilterDebounceTimer) clearTimeout(discoverFilterDebounceTimer);
      if (decisionQueryDebounceTimer) clearTimeout(decisionQueryDebounceTimer);
      sliceHydrationAbortController?.abort();
      discoverFilterAbortController?.abort();
      decisionQueryAbortController?.abort();
      initialCatalogQualityAbortController?.abort();
      catalogQualityPoller.stop();
      void telemetry.flush({ beacon: true });
      telemetry.destroy();
      window.removeEventListener("popstate", onPopState);
      window.removeEventListener("keydown", onKeydown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  });
</script>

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
  class="relative isolate flex min-h-screen flex-col overflow-x-clip text-surface-900-100 before:pointer-events-none before:fixed before:inset-0 before:-z-10 before:content-[''] before:bg-[radial-gradient(circle_at_14%_2%,_color-mix(in_oklab,_var(--color-primary-500)_72%,_transparent)_0%,_transparent_36%),radial-gradient(circle_at_86%_8%,_color-mix(in_oklab,_var(--color-secondary-500)_60%,_transparent)_0%,_transparent_32%),radial-gradient(circle_at_52%_100%,_color-mix(in_oklab,_var(--color-tertiary-500)_64%,_transparent)_0%,_transparent_44%)] before:opacity-70 after:pointer-events-none after:fixed after:inset-0 after:-z-10 after:content-[''] after:bg-[linear-gradient(118deg,_transparent_0%,_color-mix(in_oklab,_var(--color-primary-500)_22%,_transparent)_42%,_transparent_68%),linear-gradient(180deg,_transparent_50%,_color-mix(in_oklab,_var(--color-secondary-500)_18%,_transparent)_100%)] after:opacity-90 dark:before:opacity-90 dark:after:opacity-100"
>
  <header
    class="sticky top-0 z-40 border-b border-primary-500/15 preset-filled-surface-50-950 shadow-lg shadow-primary-500/5 backdrop-blur-xl"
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
        {#each navItems as item}{@const Icon = item.icon}<button
            type="button"
            class={`btn btn-sm min-h-11 disabled:pointer-events-none disabled:opacity-45 ${activeView === item.id ? "preset-filled-primary-500" : "preset-tonal-surface text-surface-700-300"}`}
            aria-current={activeView === item.id ? "page" : undefined}
            disabled={restoreFenced && item.id !== "settings"}
            onclick={() => go(item.id)}
            ><Icon size={16} strokeWidth={1.8} /><span>{item.label}</span>{#if item.id === "saved"}<span class="badge badge-sm preset-tonal-secondary">{shortlistTotalCount}</span>{/if}</button
      >{/each}
      </nav>
      <div class="ml-auto flex shrink-0 items-center gap-2">
        {#if !restoreFenced && (activeView === "discover" || activeView === "saved" || activeView === "sources")}<form
            method="POST"
            action="?/runSync"
            use:enhance={setPending("sync")}
            in:fade={{ duration: motionDuration(180) }}
            out:fade={{ duration: motionDuration(120) }}
          >
          <ProfileField profileId={data.user?.profile_id} />
            <button
              class="btn btn-icon min-h-11 min-w-11 preset-tonal-primary"
              type="submit"
              aria-label="Refresh recommendations"
              aria-busy={isPending("sync")}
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
          {#snippet children()}
            <div class="border-b border-surface-300-700/40 px-2 pb-3">
              <p class="text-reflow text-sm font-semibold text-surface-950-50">{data.user?.display_name || data.user?.username || "Account"}</p>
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
              onSubmit={submitLogout}
            />
          {/snippet}
        </PopoverDialog>
      </div>
    </div>
  </header>

  <div
    class="mx-auto flex w-full max-w-7xl flex-1 gap-10 px-4 pb-10 pt-8 sm:px-6 lg:px-8 lg:pb-14 lg:pt-12"
  >
    <main id="main-content" tabindex="-1" class="min-w-0 flex-1">
      <div
        class="sr-only"
        role={formIsError ? "alert" : "status"}
        aria-live={formIsError ? "assertive" : "polite"}
        aria-atomic="true"
      >{transientNotice?.message ?? ""}</div>
      <StatusRegion
        message={formatUndoBannerStatus(undoBanner)}
        contextKey={undoBanner?.key}
        immediate
        announceOnMount
      />
      {#if undoBanner || transientNotice}
        <div
          inert={Boolean(markReadBook || librarrSearchOpen)}
          class="pointer-events-none fixed inset-x-0 top-[calc(env(safe-area-inset-top)+4.75rem)] z-50 flex flex-col items-end gap-3 px-4 sm:inset-x-auto sm:right-5 sm:w-[min(26rem,calc(100vw-2.5rem))] sm:px-0"
        >
          {#if undoBanner}
            {#key undoBanner.key}
              <div
                in:fly={{ x: 24, y: -8, duration: motionDuration(240) }}
                out:fly={{ x: 16, duration: motionDuration(170) }}
                class="pointer-events-auto relative w-full max-w-md overflow-hidden rounded-2xl border border-success-500/25 bg-surface-50-950/90 p-4 text-sm shadow-2xl shadow-primary-500/10 backdrop-blur-xl"
                role="group"
                aria-label="Decision undo notification"
              >
                <span
                  aria-hidden="true"
                  class="absolute inset-y-0 left-0 w-1 bg-success-500"
                ></span>
                <div class="flex items-start gap-3 pl-1">
                  <span
                    class="mt-0.5 grid size-9 shrink-0 place-items-center rounded-xl preset-tonal-success"
                    aria-hidden="true"
                  >
                    <Check size={18} />
                  </span>
                  <div class="min-w-0 flex-1">
                    <p
                      class="mb-1 text-[0.65rem] font-semibold uppercase tracking-[0.16em] text-success-600-400"
                    >
                      All set
                    </p>
                    <p class="leading-relaxed text-surface-900-100">
                      {undoBanner.message}
                    </p>
                    <form
                      method="POST"
                      action="?/undoDecision"
                      class="mt-3"
                      use:enhance={submitUndoDecision(undoBanner.key)}
                    >
                      <ProfileField profileId={data.user?.profile_id} />
                      {#each undoBanner.decisions as item (`${item.id}-${item.decision_id}`)}
                        <input type="hidden" name="id" value={item.id} />
                        <input type="hidden" name="decision_id" value={item.decision_id} />
                      {/each}
                      <button
                        type="submit"
                        class="btn btn-sm min-h-9 preset-tonal-primary"
                        data-undo-button={undoBanner.key}
                        disabled={isPending(undoBanner.key)}
                        aria-busy={isPending(undoBanner.key)}
                        aria-label={`Undo ${undoBanner.undo_label ?? "this decision"}`}
                      >
                        {#if isPending(undoBanner.key)}<RefreshCw size={14} class="animate-spin" />{:else}<RotateCcwClock size={14} />{/if}
                        Undo
                      </button>
                    </form>
                  </div>
                  <button
                    type="button"
                    class="btn btn-icon btn-sm min-h-8 min-w-8 shrink-0 preset-tonal-surface"
                    aria-label="Dismiss undo notification"
                    onclick={dismissUndoNotification}
                  >
                    <X size={15} />
                  </button>
                </div>
              </div>
            {/key}
          {/if}
          {#if transientNotice}
            <div
              class="pointer-events-auto w-full max-w-md"
              role="group"
              aria-label={formIsError ? "Action error notification" : "Action success notification"}
              onpointerenter={() => notifications.setPointerInside(true)}
              onpointerleave={() => notifications.setPointerInside(false)}
              onfocusin={() => notifications.setFocusInside(true)}
              onfocusout={onNotificationFocusOut}
            >
              {#key transientNotice.id}
                <div
                  in:fly={{ x: 24, y: -8, duration: motionDuration(240) }}
                  out:fly={{ x: 16, duration: motionDuration(170) }}
                  class={`relative w-full overflow-hidden rounded-2xl border bg-surface-50-950/90 p-4 text-sm shadow-2xl shadow-primary-500/10 backdrop-blur-xl ${formIsError ? "border-error-500/25" : "border-success-500/25"}`}
                >
                  <span
                    aria-hidden="true"
                    class={`absolute inset-y-0 left-0 w-1 ${formIsError ? "bg-error-500" : "bg-success-500"}`}
                  ></span>
                  <div class="flex items-start gap-3 pl-1">
                    <span
                      class={`mt-0.5 grid size-9 shrink-0 place-items-center rounded-xl ${formIsError ? "preset-tonal-error" : "preset-tonal-success"}`}
                      aria-hidden="true"
                    >
                      {#if formIsError}<CircleQuestionMark size={18} />{:else}<Check size={18} />{/if}
                    </span>
                    <div class="min-w-0 flex-1">
                      <p
                        class={`mb-1 text-[0.65rem] font-semibold uppercase tracking-[0.16em] ${formIsError ? "text-error-600-400" : "text-success-600-400"}`}
                      >
                        {formIsError ? "Action needs attention" : "All set"}
                      </p>
                      <p class="leading-relaxed text-surface-900-100">
                        {transientNotice.message}
                      </p>
                    </div>
                    <button
                      type="button"
                      class="btn btn-icon btn-sm min-h-8 min-w-8 shrink-0 preset-tonal-surface"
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
      {/if}

      {#snippet recommendationView(view: "discover" | "saved" | "decisions")}
        {@const viewSearch = searchForView(view)}
        {@const viewGenre = genreForView(view)}
        {@const viewGenres = genresForView(view)}
        {@const viewHasFilter = Boolean(viewSearch.trim() || viewGenre.trim())}
        {@const viewSliceHydrated =
          view === "discover"
            ? hydratedSlices.discover
            : view === "saved"
              ? hydratedSlices.saved
              : decisionFilter === "read" || hydratedSlices.decisions}
        {@const viewHydrationTarget =
          view === "discover"
            ? ("discover" as const)
            : view === "saved"
              ? ("saved" as const)
              : ("decisions" as const)}
        {@const viewHydrationError = !viewSliceHydrated
          ? sliceHydrationErrors[viewHydrationTarget]
          : ""}
        {@const viewUnhydratedLoading = !viewSliceHydrated && !viewHydrationError}
        {@const rawViewBooks =
          view === "discover"
            ? discoverViewBooks
            : view === "saved"
              ? shortlistBooks
              : decisionBooks}
        {@const viewBooks = viewSliceHydrated ? rawViewBooks : []}
        {@const viewVisibleBooks =
          !viewSliceHydrated
            ? []
            : view === "discover"
              ? discoverViewVisibleBooks
              : viewBooks}
        {@const viewHasMoreDiscoverBooks = view === "discover" && viewSliceHydrated && (viewVisibleBooks.length < viewBooks.length || effectiveDiscoverHasMore)}
        {@const viewInitialLoading = (view === "discover" && hasActiveDiscoverFilter && (filteredDiscoverPending || (discoverLoading && filteredDiscoverLoadedKey !== activeDiscoverFilterKey))) || (view === "decisions" && isQueriedDecisionMode && (queriedDecisionPending || (decisionsLoading && queriedDecisionLoadedKey !== activeDecisionQueryKey)))}
        {@const viewFilterError = view === "discover" && hasActiveDiscoverFilter ? discoverLoadError : view === "decisions" && isQueriedDecisionMode ? decisionsLoadError : ""}
        {@const totalDecisionBooks = unfilteredDecisionBooks.length}
        {@const recommendationStatusMessage = formatRecommendationStatus({
          view,
          visibleCount: viewVisibleBooks.length,
          matchedCount: viewBooks.length,
          shortlistTotalCount,
          totalDecisionCount: totalDecisionBooks,
          hasActiveFilter: viewHasFilter,
          decisionFilter,
          digestVisible,
          digestRequested,
          discoverHasMore: effectiveDiscoverHasMore,
          hydrating: viewUnhydratedLoading,
          loading: viewInitialLoading,
          hasError: Boolean(viewHydrationError || viewFilterError),
          emptyDiscoverState,
        })}
        {@const hasActiveReadingFilter = Boolean(decisionsSearch.trim() || readingHistoryRatingFilter !== "all" || readingHistorySourceFilter !== "all")}
        {@const readingHistoryStatusMessage = formatReadingHistoryStatus({
          state: readingHistoryState,
          visibleCount: visibleReadingHistory.length,
          matchedCount: filteredReadingHistory.length,
          hasActiveFilter: hasActiveReadingFilter,
        })}
        <section class="mb-8 flex min-w-0 flex-col gap-5 px-1 sm:px-0 xl:flex-row xl:items-end xl:justify-between">
          <h1
            tabindex="-1"
            data-view-heading
            class="text-reflow text-4xl font-semibold leading-[1.05] tracking-tight text-surface-950-50 sm:text-6xl"
          >{view === "discover" ? "Find your next favorite." : view === "saved" ? "Your shortlist." : view === "decisions" && decisionFilter === "read" ? "Your reading history." : "Past decisions."}</h1>
          <div class="flex min-w-0 w-full flex-col gap-3 xl:max-w-2xl sm:flex-row sm:items-center">
              <div class="input flex min-h-11 w-full min-w-0 items-center gap-1 px-0! py-0! sm:flex-1">
                <label class="flex min-h-11 min-w-0 flex-1 cursor-text items-center gap-2 self-stretch pl-3 pr-2">
                  <Search size={17} class="shrink-0 text-surface-600-400" />
                  <input
                    value={viewSearch}
                    oninput={(event) => setSearchForView(view, event.currentTarget.value)}
                    class="input-ghost min-h-11 min-w-0 flex-1 self-stretch"
                    aria-label={view === "saved" ? "Search shortlist" : view === "decisions" && decisionFilter === "read" ? "Search reading history" : view === "decisions" ? "Search past decisions" : "Search recommendations"}
                    placeholder={view === "saved" ? "Search shortlist" : "Search books"}
                  />
                </label>
                {#if viewSearch}<button type="button" class="btn-icon btn-icon-sm mr-1.5 min-h-8 min-w-8 shrink-0 preset-tonal-surface" aria-label="Clear book search" onclick={() => setSearchForView(view, "")}><X size={15} /></button>{/if}
              </div>
              {#if viewGenres.length && !(view === "decisions" && decisionFilter === "read")}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Genre"
                  srLabel={view === "saved" ? "for shortlist" : view === "decisions" ? "for past decisions" : "for books"}
                  bind:value={() => viewGenre, (next) => setGenreForView(view, next)}
                >
                  <option value="">All genres</option>
                  {#each viewGenres as genre (genre)}<option value={genre} selected={viewGenre.toLowerCase() === genre.toLowerCase()}>{genre}</option>{/each}
                </LabeledSelect>
              {/if}
              {#if view === "saved"}
                <LabeledSelect
                  class="block min-w-0 text-xs font-medium text-surface-700-300 sm:w-44"
                  selectClass="select mt-1 min-h-11 w-full preset-tonal-surface"
                  label="Sort by"
                  srLabel="for shortlist"
                  bind:value={shortlistSort}
                >
                  <option value="score">Best match</option>
                  <option value="title">Title A–Z</option>
                  <option value="author">Author A–Z</option>
                </LabeledSelect>
              {/if}
          </div>
        </section>
        <StatusRegion
          message={view === "decisions" && decisionFilter === "read" ? "" : recommendationStatusMessage}
          immediate={recommendationsImmediate}
          contextKey={view}
          paused={activeView !== view}
        />
        {#if view === "decisions"}
          <StatusRegion
            message={decisionFilter === "read" ? readingHistoryStatusMessage : ""}
            immediate={readingHistoryImmediate}
            contextKey="decisions-read"
            paused={activeView !== "decisions"}
          />
          <section class="mb-6" aria-label="History filters">
            <div class="flex flex-wrap gap-2" role="group" aria-label="Filter history">
              <button type="button" class={`btn btn-sm min-h-10 ${decisionFilter === "all" ? "preset-filled-primary-500" : "preset-tonal-surface"}`} aria-pressed={decisionFilter === "all"} onclick={() => selectDecisionFilter("all")}>All</button>
              <button type="button" class={`btn btn-sm btn-reflow min-h-10 ${decisionFilter === "maybe_later" ? "preset-filled-primary-500" : "preset-tonal-surface"}`} aria-pressed={decisionFilter === "maybe_later"} onclick={() => selectDecisionFilter("maybe_later")}>Maybe later</button>
              <button type="button" class={`btn btn-sm min-h-10 ${decisionFilter === "rejected" ? "preset-filled-primary-500" : "preset-tonal-surface"}`} aria-pressed={decisionFilter === "rejected"} onclick={() => selectDecisionFilter("rejected")}>Passed</button>
              <button type="button" class={`btn btn-sm btn-reflow min-h-10 ${decisionFilter === "read" ? "preset-filled-primary-500" : "preset-tonal-surface"}`} aria-pressed={decisionFilter === "read"} onclick={() => selectDecisionFilter("read")}>Read ({workspaceReadCount})</button>
            </div>
            {#if decisionFilter === "maybe_later" || decisionFilter === "all"}
              <p class="mt-2.5 text-xs leading-5 text-surface-700-300">
                <strong>Maybe later</strong> never expires — books set aside are permanently hidden from Discover and weekly digests until you shortlist, mark read, pass, or return them to Discover.
              </p>
            {/if}
          </section>
        {/if}
        {#if view !== "decisions" || decisionFilter !== "read"}
        {#if view === "discover" && digestVisible}
          <section
            in:fade={{ duration: motionDuration(260) }}
            class="mb-6 flex flex-col gap-4 border border-secondary-500/25 preset-tonal-secondary p-4 sm:flex-row sm:items-center sm:justify-between"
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
              <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => selectVisibleDigestBooks(viewVisibleBooks)}>Select all visible</button>
              {#if selectedDigestCount > 0}
                <form method="POST" action="?/shortlistBulk" use:enhance={setPendingDigestBulk()}>
                  <ProfileField profileId={data.user?.profile_id} />
                  {#if selectedDigestRunId}<input type="hidden" name="run_id" value={selectedDigestRunId} />{/if}
                  {#each [...selectedDigestIds] as id (id)}<input type="hidden" name="ids" value={id} />{/each}
                  <button type="submit" class="btn btn-sm btn-reflow min-h-10 preset-filled-secondary-500" disabled={isPending("shortlist-bulk")} aria-busy={isPending("shortlist-bulk")}>
                    {#if isPending("shortlist-bulk")}<RefreshCw size={15} class="animate-spin" />{:else}<Bookmark size={15} />{/if} Add {selectedDigestCount} to shortlist
                  </button>
                </form>
                <button type="button" class="btn btn-sm min-h-10 preset-tonal-surface" onclick={clearDigestSelection}>Clear</button>
              {/if}
              <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface" onclick={exitDigestMode}>View all</button>
            </div>
          </section>
        {/if}
        <section
          class="grid min-w-0 gap-3 sm:gap-4 lg:grid-cols-2 lg:items-start"
          aria-busy={viewUnhydratedLoading || viewInitialLoading || undefined}
        >
          {#each viewVisibleBooks as book, index (book.id)}
            {@const releaseLabel = formatRelease(book.published_on, book.published_kind)}
            {@const decisionLabel = book.status === "maybe_later" ? "Maybe later" : book.status === "rejected" ? "Passed" : "Read"}
            {@const decisionVariant = book.status === "maybe_later" ? "preset-tonal-warning" : book.status === "rejected" ? "preset-tonal-error" : "preset-tonal-success"}
            {@const rationaleLabel = book.status === "rejected" ? "Why Bookward showed this" : book.status === "maybe_later" ? "Why Bookward suggested this" : "Why this might be for you"}
            {@const synopsisText = (book.synopsis ?? "").trim()}
            {@const synopsisExpanded = expandedSynopses.has(book.id)}
            {@const showSynopsisToggle = synopsisExpanded || (measuredSynopses.has(book.id) ? overflowingSynopses.has(book.id) : synopsisText.length > 140)}
            {@const formattedRank = Number(book.score).toFixed(1)}
            <article
              data-book-card={book.id}
              use:trackRecommendation={{ candidateId: book.id }}
              in:fly={{ y: 18, duration: motionDuration(380), delay: motionDelay(index) }}
              out:fade={{ duration: motionDuration(160) }}
              animate:flip={{ duration: motionDuration(360) }}
              class={`relative isolate card group grid min-w-0 grid-cols-1 bg-gradient-to-br from-primary-500/8 via-transparent to-secondary-500/8 ${view === "decisions" ? decisionVariant : "preset-tonal-surface"} shadow-lg shadow-primary-500/5 transition duration-300 hover:-translate-y-1 hover:shadow-2xl hover:shadow-primary-500/10 ${openReadMenuId === book.id ? "z-30 overflow-visible" : "overflow-hidden"} sm:grid-cols-[10rem_minmax(0,1fr)] ${index === 0 && view === "discover" ? "lg:col-span-2 lg:grid-cols-[12rem_minmax(0,1fr)]" : ""}`}
            >
              <BookCoverTrigger
                title={book.title}
                score={book.score}
                hasCover={Boolean(book.cover_url)}
                expanded={expandedRecommendationDetails.has(book.id)}
                class="aspect-[2/3] self-start"
                onclick={() => toggleRecommendationDetails(book.id)}
              >
                {#if book.cover_url}<img
                    in:fade={{ duration: motionDuration(340) }}
                    class="absolute inset-0 h-full w-full scale-105 object-cover opacity-75 blur-[2px] sm:scale-100 sm:opacity-100 sm:blur-none sm:transition sm:duration-500 sm:group-hover:scale-[1.05]"
                    src={book.cover_url}
                    alt=""
                    width="160"
                    height="240"
                    loading={index > 2 ? "lazy" : "eager"}
                    onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)}
                  />{/if}
              </BookCoverTrigger>
              <div class="z-10 flex min-w-0 flex-col gap-2 p-3 sm:z-auto sm:gap-2.5 sm:p-4">
              <div class="flex flex-wrap items-center gap-2 text-xs font-medium text-surface-600-400 sm:text-sm">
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
                  {/if}
                  <span class="badge badge-sm preset-filled-primary-500 sm:hidden" title="Relative ranking score, not a probability or star rating">Rank {formattedRank}</span>
                  {#if view === "decisions"}<span class={`badge badge-sm ${decisionVariant}`}>{decisionLabel}</span>{/if}
                  {#if book.status === "imported"}<span class="badge badge-sm preset-tonal-success">Added to Librarr</span>{/if}
                  {#if releaseLabel}<span>{releaseLabel}</span>{/if}
                  {#if book.series_label}<span class="badge badge-sm preset-tonal-secondary max-w-full whitespace-normal text-left" data-series-badge>{book.series_label}</span>{/if}
                  {#each book.genres.slice(0, 2) as genre (genre)}{@const genrePressed = viewGenre.trim().toLowerCase() === genre.trim().toLowerCase()}<ChipToggle pressed={genrePressed} label={genre} ariaLabel={`${genre} filter`} onToggle={(next) => setGenreForView(view, next ? canonicalGenreForView(view, genre) : "")} />{/each}
                  {#if typeof book.metadata_confidence === "number" && book.metadata_confidence < 0.65}<span class="badge badge-sm preset-tonal-warning" title="Sparse catalog details reduced this recommendation's score">Limited metadata</span>{/if}
                  {#if book.source_url}<a
                      in:scale={{ duration: motionDuration(180) }}
                      class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface shrink-0"
                      href={book.source_url}
                      target="_blank"
                      rel="noreferrer"
                      onclick={() => recordBookEvent(book.id, "source_open")}
                      aria-label={`Open source for ${book.title}`}><ExternalLink size={13} /></a
                    >{/if}
                </div>
                <div class="min-w-0">
                  <h2 class="text-reflow text-2xl font-semibold tracking-tight text-surface-950-50 sm:text-3xl">{book.title}</h2>
                  <p class="text-reflow mt-1 text-base text-surface-700-300">{book.author}</p>
                </div>
                {#if synopsisText}
                  <div class="space-y-1">
                    <p
                      id={`book-synopsis-${book.id}`}
                      use:measureSynopsisOverflow={book.id}
                      class={`text-sm leading-6 text-surface-800-200 sm:text-base ${synopsisExpanded ? "" : "line-clamp-3"}`}
                    >{synopsisText}</p>
                    {#if showSynopsisToggle}
                      <button
                        type="button"
                        class="focus-ring inline-flex min-h-8 items-center text-sm font-medium text-secondary-700-300 underline decoration-secondary-500/60 underline-offset-4 hover:text-secondary-900-100"
                        aria-expanded={synopsisExpanded}
                        aria-controls={`book-synopsis-${book.id}`}
                        onclick={() => toggleSynopsis(book.id)}
                      >{synopsisExpanded ? "Show less" : "Read full summary"}</button>
                    {/if}
                  </div>
                {/if}
                <details
                  class="group/details text-base text-surface-700-300"
                  open={expandedRecommendationDetails.has(book.id)}
                  ontoggle={(event) => {
                    const open = (event.currentTarget as HTMLDetailsElement).open;
                    if (open) recordBookEvent(book.id, "detail_open");
                    const isExpanded = expandedRecommendationDetails.has(book.id);
                    if (open !== isExpanded) toggleRecommendationDetails(book.id);
                  }}
                >
                  <summary class="flex min-h-10 cursor-pointer list-none items-center gap-2 font-medium text-primary-600-400">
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
                <div class="mt-auto flex flex-wrap items-center gap-2 pt-0.5">
                  {#if book.status === "recommended"}
                    {#if librarrConnected}<button in:fly={{ y: 8, duration: motionDuration(180) }} type="button" data-card-action="librarr" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" aria-label={`Find in Librarr: ${book.title} by ${book.author}`} onclick={() => openLibrarrSearch(book)}><Search size={15} /> Find in Librarr</button>{/if}
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }} method="POST" action="?/decide" use:enhance={setPending(`save-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="saved" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="save" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Shortlist: ${book.title} by ${book.author}`} aria-busy={isPending(`save-${book.id}`)}>{#if isPending(`save-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Bookmark size={15} />{/if} Shortlist</button>
                    </form>
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(2, 20) }} method="POST" action="?/decide" use:enhance={setPending(`pass-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="rejected" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="pass" class="btn btn-icon btn-sm min-h-10 min-w-10 preset-tonal-surface" aria-label={`Pass on ${book.title}`} title="Pass" aria-busy={isPending(`pass-${book.id}`)}>{#if isPending(`pass-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ThumbsDown size={16} />{/if}</button>
                    </form>
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(3, 20) }} method="POST" action="?/decide" use:enhance={setPending(`later-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="maybe_later" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="later" class="btn btn-icon btn-sm min-h-10 min-w-10 preset-tonal-surface" aria-label={`Maybe later on ${book.title}`} title="Maybe later — never expires; hides from Discover and digests until you act on it in History" aria-busy={isPending(`later-${book.id}`)}>{#if isPending(`later-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Clock size={16} />{/if}</button>
                    </form>
                    <div class="relative z-50 ml-auto shrink-0" data-read-menu-root={book.id}>
                      <button
                        type="button"
                        class="btn btn-icon btn-xs min-h-8 min-w-8 preset-tonal-surface"
                        aria-label={`More options for ${book.title}`}
                        data-read-menu-trigger={book.id}
                        data-card-action="read-menu"
                        aria-expanded={openReadMenuId === book.id}
                        title="More options"
                        onclick={() => (openReadMenuId = openReadMenuId === book.id ? null : book.id)}
                      ><EllipsisVertical size={15} /></button>
                      {#if openReadMenuId === book.id}<div
                        in:fly={{ y: 8, duration: motionDuration(180) }}
                        out:fly={{ y: 8, duration: motionDuration(140) }}
                        class="absolute bottom-full right-0 z-50 mb-2 w-56 border preset-filled-surface-50-950 p-3 text-left normal-case shadow-xl"
                      >
                        <p class="text-sm font-semibold text-surface-950-50">Already read this?</p>
                        <button
                          type="button"
                          class="btn btn-sm btn-reflow mt-3 min-h-10 w-full preset-filled-primary-500"
                          aria-label={`Mark Read: ${book.title} by ${book.author}`}
                          onclick={() => openMarkRead(book, { historical: true })}
                        ><BookOpen size={14} /> Mark Read</button>
                      </div>{/if}
                    </div>
                  {:else if book.status === "saved" || book.status === "imported"}
                    {#if librarrConnected}
                      <button in:fly={{ y: 8, duration: motionDuration(180) }} type="button" data-card-action="librarr" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" aria-label={`Find in Librarr: ${book.title} by ${book.author}`} onclick={() => openLibrarrSearch(book)}><Search size={15} /> Find in Librarr</button>
                      {#if book.status === "saved"}
                        <form in:fly={{ y: 8, duration: motionDuration(180) }} method="POST" action="?/importLibrar" use:enhance={setPending(`import-${book.id}`, optimisticImport)}>
                          <ProfileField profileId={data.user?.profile_id} />
                          <input type="hidden" name="id" value={book.id} /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="import" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Add ${configuredLibrarrMediaType === "ebook" ? "ebook" : "audiobook"} to waitlist: ${book.title} by ${book.author}`} disabled={isPending(`import-${book.id}`)} aria-busy={isPending(`import-${book.id}`)}>{#if isPending(`import-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Library size={15} />{/if} Add {configuredLibrarrMediaType === "ebook" ? "ebook" : "audiobook"} to waitlist</button>
                        </form>
                      {/if}
                    {:else if book.status === "saved"}
                      <button type="button" data-card-action="librarr-setup" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={goToLibrarrSettings}><Library size={15} /> Set up Librarr</button>
                    {/if}
                    <button
                      in:fly={{ y: 8, duration: motionDuration(180) }}
                      type="button"
                      data-card-action="mark-read"
                      class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                      aria-label={`Mark Read: ${book.title} by ${book.author}`}
                      onclick={() => openMarkRead(book)}
                    ><Check size={15} /> Mark Read</button>
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(2, 20) }} method="POST" action="?/decide" use:enhance={setPending(`restore-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="recommended" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="restore" class="btn btn-sm min-h-10 preset-tonal-surface" aria-label={`Remove ${book.title} from your shortlist`} aria-busy={isPending(`restore-${book.id}`)}>Remove</button>
                    </form>
                  {:else if book.status === "maybe_later"}
                    <form in:fly={{ y: 8, duration: motionDuration(180) }} method="POST" action="?/decide" use:enhance={setPending(`save-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="saved" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="save" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Shortlist: ${book.title} by ${book.author}`} disabled={isPending(`save-${book.id}`)} aria-busy={isPending(`save-${book.id}`)}>{#if isPending(`save-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Bookmark size={15} />{/if} Shortlist</button>
                    </form>
                    <button
                      in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }}
                      type="button"
                      data-card-action="mark-read"
                      class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                      aria-label={`Mark Read: ${book.title} by ${book.author}`}
                      onclick={() => openMarkRead(book)}
                    ><Check size={15} /> Mark Read</button>
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(2, 20) }} method="POST" action="?/decide" use:enhance={setPending(`pass-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="rejected" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="pass" class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface" aria-label={`Pass on ${book.title}`} disabled={isPending(`pass-${book.id}`)} aria-busy={isPending(`pass-${book.id}`)}>{#if isPending(`pass-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ThumbsDown size={15} />{/if} Pass</button>
                    </form>
                    <form in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(3, 20) }} method="POST" action="?/decide" use:enhance={setPending(`restore-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="recommended" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="restore" class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface" aria-label={`Return to Discover: ${book.title}`} disabled={!isBookRestorable(book) || isPending(`restore-${book.id}`)} aria-busy={isPending(`restore-${book.id}`)}>{#if isPending(`restore-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ArrowRight size={15} />{/if} Return to Discover</button>
                    </form>
                    {#if !isBookRestorable(book)}
                      <p class="w-full text-xs leading-5 text-surface-700-300">
                        {!isBookSourceEnabled(book)
                          ? "Re-enable this book’s source to return it to Discover, or shortlist or mark it read directly."
                          : "This book no longer meets Discover metadata quality checks, so it can only be shortlisted or marked read."}
                      </p>
                    {/if}
                  {:else if book.status === "rejected"}
                    {#if !isBookRestorable(book)}
                      <form in:fly={{ y: 8, duration: motionDuration(180) }} method="POST" action="?/decide" use:enhance={setPending(`save-${book.id}`, optimisticDecision)}>
                        <ProfileField profileId={data.user?.profile_id} />
                        <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="saved" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="save" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Shortlist: ${book.title} by ${book.author}`} disabled={isPending(`save-${book.id}`)} aria-busy={isPending(`save-${book.id}`)}>{#if isPending(`save-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<Bookmark size={15} />{/if} Shortlist</button>
                      </form>
                      <button
                        in:fly={{ y: 8, duration: motionDuration(180), delay: motionDelay(1, 20) }}
                        type="button"
                        data-card-action="mark-read"
                        class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                        aria-label={`Mark Read: ${book.title} by ${book.author}`}
                        onclick={() => openMarkRead(book)}
                      ><Check size={15} /> Mark Read</button>
                    {/if}
                    <form in:fly={{ y: 8, duration: motionDuration(180) }} method="POST" action="?/decide" use:enhance={setPending(`restore-${book.id}`, optimisticDecision)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="id" value={book.id} /><input type="hidden" name="status" value="recommended" /><input type="hidden" name="run_id" value={book.recommendation_run_id ?? ""} /><button type="submit" data-card-action="restore" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" aria-label={`Return to Discover: ${book.title}`} disabled={!isBookRestorable(book) || isPending(`restore-${book.id}`)} aria-busy={isPending(`restore-${book.id}`)}>{#if isPending(`restore-${book.id}`)}<RefreshCw size={15} class="animate-spin" />{:else}<ArrowRight size={15} />{/if} Return to Discover</button>
                    </form>
                    {#if !isBookRestorable(book)}
                      <p class="w-full text-xs leading-5 text-surface-700-300">
                        {!isBookSourceEnabled(book)
                          ? "Re-enable this book’s source to return it to Discover, or shortlist or mark it read directly."
                          : "This book no longer meets Discover metadata quality checks, so it can only be shortlisted or marked read."}
                      </p>
                    {/if}
                  {/if}
                </div>
              </div>
            </article>
          {:else}
            {#if viewUnhydratedLoading}<div class="card col-span-full flex min-h-48 items-center justify-center gap-3 preset-tonal-surface p-8 text-sm text-surface-700-300" aria-busy="true">
                <RefreshCw size={17} class="animate-spin" />{view === "decisions" ? "Loading past decisions…" : view === "saved" ? "Loading your shortlist…" : "Loading recommendations…"}
              </div>
            {:else if viewHydrationError}<div class="card col-span-full flex min-h-48 flex-col items-center justify-center gap-3 preset-tonal-surface p-8 text-center">
                <InlineAlert message={viewHydrationError} />
                <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" onclick={() => retrySliceHydration(viewHydrationTarget)}><RefreshCw size={14} /> Try again</button>
              </div>
            {:else if viewInitialLoading}<div class="card col-span-full flex min-h-48 items-center justify-center gap-3 preset-tonal-surface p-8 text-sm text-surface-700-300" aria-busy="true">
                <RefreshCw size={17} class="animate-spin" />{view === "decisions" ? "Loading past decisions…" : "Searching recommendations…"}
              </div>
            {:else if viewFilterError}<div class="card col-span-full flex min-h-48 flex-col items-center justify-center gap-3 preset-tonal-surface p-8 text-center">
                <InlineAlert message={viewFilterError} />
                <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" onclick={() => (view === "decisions" ? reloadQueriedDecisions() : reloadFilteredDiscover())}><RefreshCw size={14} /> Try again</button>
              </div>
            {:else}<div in:scale={{ duration: motionDuration(260) }} class="card col-span-full flex min-h-72 flex-col items-center justify-center gap-4 border-dashed preset-tonal-surface p-8 text-center">
                <span class="grid size-14 place-items-center rounded-full preset-tonal-primary">
                  {#if view === "discover" && !viewHasFilter && !digestRequested && !digestVisible && isPreparingDiscover}
                    <RefreshCw size={24} class="animate-spin" />
                  {:else}
                    <BookOpen size={24} />
                  {/if}
                </span>
                <div>
                  <h2 class="text-reflow text-lg font-semibold text-surface-950-50">{view === "saved" && shortlistTotalCount === 0 ? "Your shortlist is empty" : view === "saved" && viewHasFilter ? "No shortlist books match these filters" : viewHasFilter ? "No books match these filters" : view === "decisions" && decisionFilter === "maybe_later" ? "No deferred books" : view === "decisions" && decisionFilter === "rejected" ? "No passed books" : view === "decisions" ? "No past decisions" : digestRequested ? "No unread digest picks left" : digestVisible ? "No digest picks yet" : emptyDiscoverState === "preparing_score" ? "Preparing recommendations" : emptyDiscoverState === "preparing_scan" ? (hasPriorDiscoverActivity ? "Scanning your feeds" : "Scanning starter feeds") : emptyDiscoverState === "cold_start" ? "Set up your recommendations" : "You are all caught up"}</h2>
                  <p class="mt-1 max-w-md text-sm leading-6 text-surface-700-300">{view === "saved" && shortlistTotalCount === 0 ? "Shortlist a recommendation when one catches your eye." : view === "saved" && viewHasFilter ? "Change the shortlist search or genre filter to see your saved books." : viewHasFilter ? "Change the search or genre filter to see more books." : view === "decisions" && decisionFilter === "maybe_later" ? "Books you set aside with Maybe later never expire and stay hidden from Discover and weekly digests until you return or act on them." : view === "decisions" && decisionFilter === "rejected" ? "Books you pass on will appear here." : view === "decisions" ? "Books you pass on or set aside for later will appear here." : digestRequested ? "You have already acted on the books from this digest, or open View all to browse Discover." : digestVisible ? "The next digest will appear here when a new book clears your match threshold." : emptyDiscoverState === "preparing_score" ? (hasPriorDiscoverActivity ? "Bookward is scoring your catalog books in the background. Recommendations will appear here automatically." : "Bookward is scoring your catalog books to starter rankings in the background. Import reading history in Settings anytime for personalized matches.") : emptyDiscoverState === "preparing_scan" ? (hasPriorDiscoverActivity ? "Bookward is scanning your enabled book feeds and auditing new candidates in the background. Picks will appear here automatically." : "Bookward is scanning starter book feeds in the background. Import a Goodreads or StoryGraph CSV or add a Goodreads shelf feed in Settings to personalize rankings.") : emptyDiscoverState === "cold_start" ? "Import a Goodreads or StoryGraph CSV export or connect a Goodreads shelf feed in Settings to personalize rankings, or manage your book feeds in Sources." : "Refresh your sources or check back when your next set of books is ready."}</p>
                </div>
                {#if view === "saved" && shortlistTotalCount === 0}<button in:fly={{ y: 8, duration: motionDuration(220) }} type="button" class="btn btn-reflow preset-filled-primary-500" onclick={() => go("discover")}>Browse recommendations <ArrowRight size={16} /></button>{/if}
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
                        <form method="POST" action="?/runSync" use:enhance={setPending("sync")}>
                          <ProfileField profileId={data.user?.profile_id} />
                          <button type="submit" class="btn btn-reflow min-h-11 preset-tonal-surface" disabled={isPending("sync")} aria-busy={isPending("sync")}>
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
                    <form method="POST" action="?/runSync" use:enhance={setPending("sync")}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <button type="submit" class="btn btn-reflow preset-filled-primary-500" disabled={isPending("sync")} aria-busy={isPending("sync")}>
                        {#if isPending("sync")}<RefreshCw size={15} class="animate-spin" />{:else}<RefreshCw size={15} />{/if} Refresh recommendations
                      </button>
                    </form>
                  {/if}
                {/if}
              </div>{/if}{/each}
          {#if viewHasMoreDiscoverBooks}
            <DiscoverLoadMoreFooter
              observeEnabled={hasMoreDiscoverBooks && !filteredDiscoverPending}
              loading={discoverLoading}
              error={discoverLoadError}
              resetKey={`${discoverViewVisibleBooks.length}:${hasActiveDiscoverFilter ? filteredDiscoverOffset : unfilteredDiscoverOffset}`}
              onLoadMore={loadMoreDiscover}
            />
          {/if}
          {#if view === "decisions" && decisionFilter !== "read" && viewSliceHydrated && decisionsHasMore}<div class="col-span-full flex flex-col items-center gap-2 pt-1">
              <InlineAlert message={decisionsLoadError} />
              <button type="button" class="btn btn-sm btn-reflow preset-tonal-secondary" onclick={loadMoreDecisions} disabled={decisionsLoading} aria-busy={decisionsLoading}>
                {#if decisionsLoading}<RefreshCw size={14} class="animate-spin" />{:else if decisionsLoadError}<RefreshCw size={14} />{:else}<ArrowRight size={14} />{/if} {decisionsLoadError ? "Try again" : "Load more decisions"}
              </button>
            </div>{/if}
        </section>
        {:else}
          <section
            aria-label="Read books"
            aria-busy={readingHistoryState === "idle" || readingHistoryState === "loading"}
            class="min-w-0"
          >
            {#if readingHistoryState === "ready"}
              <div class="mb-5 grid gap-3 sm:grid-cols-3" role="group" aria-label="Filter and sort read books">
                <LabeledSelect
                  id="reading-history-rating-filter"
                  class="block text-sm font-medium text-surface-800-200"
                  selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
                  label="Rating"
                  srLabel="for read books"
                  bind:value={readingHistoryRatingFilter}
                  onchange={() => (readingHistoryImmediate = false)}
                >
                  <option value="all">Any rating</option>
                  <option value="rated">Rated</option>
                  <option value="unrated">Unrated</option>
                </LabeledSelect>
                <LabeledSelect
                  class="block text-sm font-medium text-surface-800-200"
                  selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
                  label="Source"
                  srLabel="for read books"
                  bind:value={readingHistorySourceFilter}
                  onchange={() => (readingHistoryImmediate = false)}
                >
                  <option value="all">All sources</option>
                  {#each readingHistorySources as source (source)}
                    <option value={source}>{readingSourceLabel(source)}</option>
                  {/each}
                </LabeledSelect>
                <LabeledSelect
                  class="block text-sm font-medium text-surface-800-200"
                  selectClass="select mt-2 min-h-10 w-full preset-tonal-surface"
                  label="Sort by"
                  srLabel="for read books"
                  bind:value={readingHistorySort}
                >
                  <option value="recent">Most recently read</option>
                  <option value="oldest">Oldest read</option>
                  <option value="score_high">Highest Bookward score</option>
                  <option value="score_low">Lowest Bookward score</option>
                  <option value="rating_high">Highest rating</option>
                  <option value="title">Title A–Z</option>
                </LabeledSelect>
              </div>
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
                  message={`${readingHistoryScoreError} Scores loaded for ${scoredReadingHistoryCount} of ${readingHistory.length} books.`}
                />
                <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => void readingHistoryScoreController.retry()}>Retry scoring</button>
              </div>
            {/if}
            {#if readingHistoryState === "idle" || readingHistoryState === "loading"}
              <div class="card flex min-h-48 items-center justify-center gap-3 preset-tonal-surface p-8 text-sm text-surface-700-300" aria-busy="true"><RefreshCw size={17} class="animate-spin" />Loading your read books…</div>
            {:else if readingHistoryState === "error"}
              <div class="card flex min-h-48 flex-col items-center justify-center gap-3 preset-tonal-surface p-8 text-center">
                <InlineAlert message={readingHistoryError} />
                <button type="button" class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500" onclick={() => void loadReadingHistory()}><RefreshCw size={14} /> Try again</button>
              </div>
            {:else if readingHistoryState === "ready" && filteredReadingHistory.length > 0}
              <p class="mb-3 text-xs text-surface-700-300">Showing {visibleReadingHistory.length} of {filteredReadingHistory.length} books</p>
              <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {#each visibleReadingHistory as item (item.id)}
                  <article class="card min-w-0 preset-tonal-success p-4">
                    <div class="flex flex-wrap items-start gap-3">
                      <span class="grid size-9 shrink-0 place-items-center preset-tonal-primary"><BookOpen size={16} /></span>
                      <div class="min-w-0 flex-1 basis-[8rem]">
                        <h2 class="text-reflow font-semibold leading-5 text-surface-950-50">{item.title}</h2>
                        <p class="text-reflow mt-1 text-sm text-surface-700-300">{item.author}</p>
                        <p class="mt-2 text-xs text-surface-700-300">Bookward score <span class="font-semibold text-surface-950-50">{item.algorithm_score === null ? isReadingHistoryItemScorePending(item) ? "Calculating…" : "Unavailable" : `${item.algorithm_score.toFixed(1)} / 100`}</span></p>
                      </div>
                      <div class="ml-auto flex shrink-0 flex-col items-end gap-2">
                        <span class="badge badge-sm preset-tonal-success">Read</span>
                        {#if item.rating !== null && item.rating > 0}
                          <StarRatingBadge rating={item.rating} />
                        {:else}
                          <span class="badge preset-tonal-surface">Unrated</span>
                        {/if}
                      </div>
                    </div>
                    <div class="mt-3 flex flex-col gap-2 border-t border-surface-300-700/40 pt-3">
                      <StarRating
                        value={item.rating}
                        label={`Rating for ${item.title}`}
                        busy={pendingRatingIds.has(item.id)}
                        groupKey={`history-${item.id}`}
                        onchange={(nextRating, trigger, clearedViaButton) =>
                          void ratingController.update(item, nextRating, "history", trigger, clearedViaButton)}
                      />
                      <div class="flex flex-wrap items-center gap-1.5">
                        <label class="sr-only" for={`read-date-${item.id}`}>Completion date for {item.title}</label>
                        <input
                          id={`read-date-${item.id}`}
                          class="input min-h-9 w-auto min-w-[9.5rem] flex-1 px-2.5 py-1 text-xs preset-tonal-surface"
                          type="date"
                          max={todayIsoDate}
                          value={readDateDrafts[item.id] ?? toDateInputValue(item.read_at)}
                          disabled={pendingReadDateIds.has(item.id)}
                          oninput={(event) =>
                            (readDateDrafts = {
                              ...readDateDrafts,
                              [item.id]: (event.currentTarget as HTMLInputElement).value,
                            })}
                        />
                        <button
                          type="button"
                          class="btn btn-xs btn-reflow min-h-9 preset-tonal-secondary"
                          aria-label={`Save completion date for ${item.title}`}
                          disabled={pendingReadDateIds.has(item.id)}
                          onclick={() => void saveReadHistoryDate(item)}
                        >Save date</button>
                        {#if item.read_at}
                          <button
                            type="button"
                            class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                            aria-label={`Clear completion date for ${item.title}`}
                            disabled={pendingReadDateIds.has(item.id)}
                            onclick={() => void saveReadHistoryDate(item, null)}
                          >Clear date</button>
                        {/if}
                      </div>
                      {#if item.source === "goodreads_rss"}
                        <p class="text-[11px] leading-4 text-surface-600-400">
                          Synced from Goodreads RSS — future feed syncs may overwrite changes if Goodreads differs.
                        </p>
                      {/if}
                    </div>
                    <details
                      class="group/details mt-3 border-t border-surface-300-700/40 pt-2"
                      open={expandedReadingDetails.includes(item.id)}
                      ontoggle={(event) => {
                        const open = (event.currentTarget as HTMLDetailsElement).open;
                        const isExpanded = expandedReadingDetails.includes(item.id);
                        if (open !== isExpanded) toggleReadingDetails(item.id);
                      }}
                    >
                      <summary
                        class="flex min-h-9 cursor-pointer list-none items-center gap-2 text-left text-sm font-medium text-primary-600-400 [&::-webkit-details-marker]:hidden"
                        aria-label={`Reading details for ${item.title} by ${item.author}`}
                      >
                        <span>Reading details</span>
                        <ChevronDown size={15} aria-hidden="true" class="ml-auto transition group-open/details:rotate-180" />
                      </summary>
                      <div class="pt-2">
                        <dl class="grid gap-2 text-xs">
                          <div class="flex justify-between gap-3"><dt class="text-surface-600-400">Imported from</dt><dd class="text-right text-surface-800-200">{readingSourceLabel(item.source)}</dd></div>
                          <div class="flex justify-between gap-3"><dt class="text-surface-600-400">Read date</dt><dd class="text-right text-surface-800-200">{formatHistoryDate(item.read_at)}</dd></div>
                          <div class="flex justify-between gap-3"><dt class="text-surface-600-400">Added to Bookward</dt><dd class="text-right text-surface-800-200">{formatHistoryDate(item.created_at)}</dd></div>
                        </dl>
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
                    </details>
                  </article>
                {/each}
              </div>
              {#if visibleReadingHistory.length < filteredReadingHistory.length}
                <div class="mt-5 flex justify-center"><button type="button" class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" onclick={() => { readingHistoryImmediate = true; readingHistoryVisibleCount += 30; }}><ArrowRight size={14} /> Load more books</button></div>
              {/if}
            {:else}
              <div class="card flex min-h-64 flex-col items-center justify-center gap-3 border-dashed preset-tonal-surface p-8 text-center">
                <span class="grid size-12 place-items-center rounded-full preset-tonal-primary"><BookOpen size={22} /></span>
                <div>
                  <h2 class="font-semibold text-surface-950-50">{decisionsSearch || readingHistoryRatingFilter !== "all" || readingHistorySourceFilter !== "all" ? "No read books match these filters" : "No read books yet"}</h2>
                  <p class="mt-1 max-w-md text-sm leading-6 text-surface-700-300">{decisionsSearch || readingHistoryRatingFilter !== "all" || readingHistorySourceFilter !== "all" ? "Change the search, rating, or source filter to see more books." : "Import a Goodreads or StoryGraph CSV, or a Goodreads read-shelf feed, in Settings to see your reading history here."}</p>
                </div>
              </div>
            {/if}
          </section>
        {/if}
      {/snippet}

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
            <section class="mb-6 min-w-0 max-w-2xl">
              <h1
                tabindex="-1"
                data-view-heading
                class="text-reflow text-4xl font-semibold tracking-tight text-surface-950-50 sm:text-5xl"
              >
                Choose your sources.
              </h1>
            </section>
            <section
              class="grid min-w-0 gap-5 lg:grid-cols-[minmax(0,1.5fr)_minmax(18rem,1fr)]"
            >
              <div
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(0),
                }}
                class="card min-w-0 preset-tonal-surface p-4 sm:p-6"
              >
                <div class="mb-4 flex min-w-0 flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
                  <div>
                    <h2 class="font-semibold text-surface-950-50">
                      Available sources
                    </h2>
                    <p class="mt-1 text-sm text-surface-700-300">
                      {activeSourceCount} active source{activeSourceCount === 1
                        ? ""
                        : "s"}
                    </p>
                  </div>
                  <div
                    class="flex min-w-0 w-full flex-wrap items-center gap-1 preset-tonal-surface p-1 sm:w-auto"
                    role="tablist"
                    aria-label="Filter sources by lifecycle"
                  >
                    {#each sourceFilterOptions as option}
                      <button
                        type="button"
                        role="tab"
                        id={`source-tab-${option.value}`}
                        aria-controls="source-filter-panel"
                        aria-selected={sourceFilter === option.value}
                        tabindex={sourceFilter === option.value ? 0 : -1}
                        class={`text-reflow min-h-9 min-w-0 flex-1 px-2 py-1.5 text-center text-xs font-medium leading-tight transition sm:flex-none sm:px-3 ${sourceFilter === option.value ? "preset-filled-secondary-500" : "text-surface-700-300 hover:preset-tonal-secondary"}`}
                        onclick={() => (sourceFilter = option.value)}
                        onkeydown={(event) => {
                          if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
                          event.preventDefault();
                          const current = sourceFilterOptions.findIndex((item) => item.value === option.value);
                          const next = event.key === "Home" ? 0 : event.key === "End" ? sourceFilterOptions.length - 1 : (current + (event.key === "ArrowRight" ? 1 : -1) + sourceFilterOptions.length) % sourceFilterOptions.length;
                          sourceFilter = sourceFilterOptions[next].value;
                          document.getElementById(`source-tab-${sourceFilterOptions[next].value}`)?.focus();
                        }}
                      >
                        {option.label}
                        <span class="ml-1 opacity-70">{option.count}</span>
                      </button>
                    {/each}
                  </div>
                </div>
                <div id="source-filter-panel" role="tabpanel" aria-labelledby={`source-tab-${sourceFilter}`} tabindex="0" class="min-w-0 divide-y divide-surface-200-800">
                  <StatusRegion
                    message={formState?.sourcePreview
                      ? formatSourcePreviewSummary(formState.sourcePreview)
                      : ""}
                    immediate
                    paused={activeView !== "sources"}
                  />
                  {#if sourceFilter === "all"}
                    <div
                      in:fly={{ x: -10, duration: motionDuration(240) }}
                      class="flex min-h-24 flex-wrap items-center gap-4 py-4"
                    >
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary"
                      ><Sparkles size={18} /></span
                      >
                      <div class="min-w-0 flex-1 basis-[8rem]">
                        <h3 class="text-reflow font-medium text-surface-950-50">
                          Bookward demo books
                        </h3>
                        <p class="text-reflow mt-1 text-sm text-surface-700-300">
                          A small offline sample to test a fresh installation.
                        </p>
                        <span class="mt-1 block text-xs text-surface-600-400"
                          >Bundled sample</span
                        >
                      </div>
                      <form
                        class="ml-auto shrink-0"
                        method="POST"
                        action="?/toggleDefault"
                        use:enhance={setPending("toggle-default", () => optimisticDefaultToggle())}
                      >
                        <ProfileField profileId={data.user?.profile_id} />
                        <SwitchControl
                          type="submit"
                          tone="primary"
                          checked={defaultSourceEnabled}
                          ariaLabel="Toggle Bookward demo books"
                          disabled={isPending("toggle-default")}
                          busy={isPending("toggle-default")}
                        />
                      </form>
                    </div>
                  {/if}
                  {#key sourceFilter}
                    <div in:fade={{ duration: motionDuration(160) }} out:fade={{ duration: motionDuration(100) }}>
                  {#each visibleSourceGroups as group}
                    <div
                      class="flex min-w-0 flex-wrap items-start justify-between gap-3 border-b border-surface-200-800 px-1 py-4 sm:items-end sm:gap-4"
                    >
                      <div class="min-w-0 flex-1 basis-[8rem]">
                        <h3 class="text-reflow font-semibold text-surface-950-50">
                          {group.label}
                        </h3>
                        <p class="text-reflow mt-1 text-sm text-surface-700-300">
                          {group.description}
                        </p>
                      </div>
                      <span class="badge h-auto max-w-[45%] shrink-0 whitespace-normal text-right leading-tight preset-tonal-surface"
                        >{group.active} active · {group.sources.length} total</span
                      >
                    </div>
                    {#if group.sources.length}
                      {#each group.sources as source (source.id)}<div
                          in:fly={{
                            x: -10,
                            duration: motionDuration(240),
                            delay: motionDelay(source.id % 5, 24),
                          }}
                          out:fade={{ duration: motionDuration(120) }}
                          class="flex min-h-24 min-w-0 flex-wrap items-start gap-3 border-b border-surface-200-800 py-4 last:border-b-0 sm:items-center sm:gap-4"
                        >
                          <span
                            class={`grid size-10 shrink-0 place-items-center ${source.lifecycle === "one_time" ? "preset-tonal-tertiary" : "preset-tonal-secondary"}`}
                            ><Link2 size={18} /></span
                          >
                          <div class="min-w-0 flex-1 basis-[8rem]">
                            <h3 class="text-reflow font-medium text-surface-950-50">
                              {source.label}
                            </h3>
                            <p class="url-reflow mt-1 text-sm text-surface-700-300">
                              {source.url}
                            </p>
                            <span class="mt-1 block break-words text-xs text-surface-600-400">
                              {#if source.lifecycle === "one_time"}
                                One-time import
                                {#if source.kind !== "association" && source.kind !== "builtin"}
                                  <span aria-hidden="true"> · </span>
                                  <form
                                    class="inline-flex"
                                    method="POST"
                                    action="?/switchSourceLifecycle"
                                    use:enhance={setPending(`source-lifecycle-${source.id}`)}
                                  >
                                    <ProfileField profileId={data.user?.profile_id} />
                                    <input type="hidden" name="id" value={source.id} />
                                    <input type="hidden" name="lifecycle" value="permanent" />
                                    <button
                                      class="inline-flex min-h-8 items-center text-left font-medium text-secondary-600-400 underline decoration-secondary-500/50 underline-offset-2 hover:text-secondary-500-300 disabled:opacity-50"
                                      type="submit"
                                      disabled={isPending(`source-lifecycle-${source.id}`)}
                                      aria-busy={isPending(`source-lifecycle-${source.id}`)}
                                    >Switch to Permanent Feed</button>
                                  </form>
                                {/if}
                                <span aria-hidden="true"> · </span>
                                <span
                                  class={sourceScanTone(source.last_scanned_at, source.last_status) === "error"
                                    ? "font-medium text-error-600-400"
                                    : sourceScanTone(source.last_scanned_at, source.last_status) === "warning"
                                      ? "font-medium text-warning-700-300"
                                      : ""}
                                >{formatSourceScan(source.last_scanned_at, source.last_status)}</span>
                              {:else}
                                Permanent feed
                                {#if source.kind !== "association" && source.kind !== "builtin"}
                                  <span aria-hidden="true"> · </span>
                                  <form
                                    class="inline-flex"
                                    method="POST"
                                    action="?/switchSourceLifecycle"
                                    use:enhance={setPending(`source-lifecycle-${source.id}`)}
                                  >
                                    <ProfileField profileId={data.user?.profile_id} />
                                    <input type="hidden" name="id" value={source.id} />
                                    <input type="hidden" name="lifecycle" value="one_time" />
                                    <button
                                      class="inline-flex min-h-8 items-center text-left font-medium text-secondary-600-400 underline decoration-secondary-500/50 underline-offset-2 hover:text-secondary-500-300 disabled:opacity-50"
                                      type="submit"
                                      disabled={isPending(`source-lifecycle-${source.id}`)}
                                      aria-busy={isPending(`source-lifecycle-${source.id}`)}
                                    >Switch to One-Time Import</button>
                                  </form>
                                {/if}
                                <span aria-hidden="true"> · </span>
                                <span
                                  class={sourceScanTone(source.last_scanned_at, source.last_status) === "error"
                                    ? "font-medium text-error-600-400"
                                    : sourceScanTone(source.last_scanned_at, source.last_status) === "warning"
                                      ? "font-medium text-warning-700-300"
                                      : ""}
                                >{formatSourceScan(source.last_scanned_at, source.last_status)}</span>
                              {/if}
                            </span>
                            <div class="mt-2 flex flex-col gap-1">
                              {#if source.is_custom}
                                <details
                                  class="w-full max-w-full"
                                  open={openSourceEditIds.has(source.id) || formState?.editSource?.id === source.id}
                                  ontoggle={(event) => {
                                    const isOpen = (event.currentTarget as HTMLDetailsElement).open;
                                    setSourceEditOpen(source.id, isOpen);
                                  }}
                                >
                                  <summary class="min-h-8 cursor-pointer py-2 text-xs font-medium text-secondary-600-400 hover:text-secondary-500-300">
                                    Edit source
                                  </summary>
                                  <form
                                    class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                                    method="POST"
                                    action="?/editSource"
                                    use:enhance={enhanceSourceEdit(source.id)}
                                  >
                                    <ProfileField profileId={data.user?.profile_id} />
                                    <input type="hidden" name="id" value={source.id} />
                                    <label class="block text-xs font-medium text-surface-800-200">
                                      Name
                                      <input
                                        class="input mt-1 w-full min-w-0 max-w-full text-sm"
                                        name="label"
                                        value={sourceEditDraftValue(source, "label")}
                                        oninput={(event) => updateSourceEditDraft(source, "label", (event.currentTarget as HTMLInputElement).value)}
                                        minlength={2}
                                        maxlength={100}
                                        required
                                      />
                                    </label>
                                    <label class="block text-xs font-medium text-surface-800-200">
                                      Public URL
                                      <input
                                        class="input mt-1 w-full min-w-0 max-w-full text-sm"
                                        name="url"
                                        type="url"
                                        value={sourceEditDraftValue(source, "url")}
                                        oninput={(event) => updateSourceEditDraft(source, "url", (event.currentTarget as HTMLInputElement).value)}
                                        placeholder="https://…"
                                        required
                                      />
                                    </label>
                                    <p class="text-xs leading-5 text-surface-600-400">
                                      Previously discovered books kept from earlier scans stay attributed to this source after a URL change.
                                    </p>
                                    <InlineAlert
                                      size="sm"
                                      message={formState?.error && formState?.editSource?.id === source.id && formState?.editZeroMatchConfirm?.id !== source.id ? formState.message : ""}
                                    />
                                    {#if formState?.editZeroMatchConfirm?.id === source.id}
                                      <div
                                        class="space-y-2 border-l-2 border-warning-500 preset-tonal-warning p-3 text-xs leading-5"
                                        role="alert"
                                      >
                                        <p class="font-medium">
                                          0 of {formState.editZeroMatchConfirm.rawCount} book{formState.editZeroMatchConfirm.rawCount === 1 ? "" : "s"} in this feed matched the active genre filters. Existing candidates will be retained, and no new books will import until a title matches.
                                        </p>
                                        <button
                                          class="btn btn-sm btn-reflow min-h-9 preset-filled-warning-500"
                                          type="submit"
                                          name="confirmZeroMatch"
                                          value="1"
                                          disabled={isPending(`edit-source-${source.id}`)}
                                          aria-busy={isPending(`edit-source-${source.id}`)}
                                        ><TriangleAlert size={14} /> Confirm &amp; save zero-match source</button>
                                      </div>
                                    {/if}
                                    <button
                                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                                      type="submit"
                                      disabled={isPending(`edit-source-${source.id}`)}
                                      aria-busy={isPending(`edit-source-${source.id}`)}
                                    >{#if isPending(`edit-source-${source.id}`)}<RefreshCw size={14} class="animate-spin" />{:else}<Check size={14} />{/if} Save source</button>
                                  </form>
                                </details>
                              {/if}
                              {#if source.kind !== "association" && source.kind !== "builtin"}
                                <details
                                  class="w-full max-w-full"
                                  open={formState?.sourcePreview?.id === source.id || formState?.zeroMatchConfirm?.id === source.id || undefined}
                                >
                                  <summary class="min-h-8 cursor-pointer py-2 text-xs font-medium text-secondary-600-400 hover:text-secondary-500-300">
                                    Filters{source.filters.include_genres.length || source.filters.exclude_genres.length
                                      ? ` · ${source.filters.include_genres.length + source.filters.exclude_genres.length} set`
                                      : ""}
                                  </summary>
                                  <form
                                    class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                                    method="POST"
                                    action="?/configureSourceFilters"
                                    use:enhance={setPending(`source-filters-${source.id}`)}
                                  >
                                    <ProfileField profileId={data.user?.profile_id} />
                                    <input type="hidden" name="id" value={source.id} />
                                    <input type="hidden" name="url" value={source.url} />
                                    <input type="hidden" name="currentUrl" value={source.url} />
                                    <label class="block text-xs font-medium text-surface-800-200">
                                      Include genres
                                      <input
                                        class="input mt-1 w-full min-w-0 max-w-full text-sm"
                                        name="includeGenres"
                                        value={formState?.sourcePreview?.id === source.id
                                          ? formState.sourcePreview.includeGenres
                                          : formState?.zeroMatchConfirm?.id === source.id
                                            ? formState.zeroMatchConfirm.includeGenres
                                            : source.filters.include_genres.join(", ")}
                                        placeholder="science fiction, fantasy"
                                      />
                                    </label>
                                    <label class="block text-xs font-medium text-surface-800-200">
                                      Exclude genres
                                      <input
                                        class="input mt-1 w-full min-w-0 max-w-full text-sm"
                                        name="excludeGenres"
                                        value={formState?.sourcePreview?.id === source.id
                                          ? formState.sourcePreview.excludeGenres
                                          : formState?.zeroMatchConfirm?.id === source.id
                                            ? formState.zeroMatchConfirm.excludeGenres
                                            : source.filters.exclude_genres.join(", ")}
                                        placeholder="romance, cookbook"
                                      />
                                    </label>
                                    <p class="text-xs leading-5 text-surface-600-400">
                                      Separate genres with commas. Include filters verify untagged books in the background before recommending them; exclusions allow untagged books until catalog tags arrive.
                                    </p>
                                    {#if formState?.sourcePreview?.id === source.id}
                                      <div
                                        class={`border-l-2 p-2.5 text-xs leading-5 ${formState.sourcePreview.count === 0 && !(formState.sourcePreview.includeGenres.trim().length > 0 && (formState.sourcePreview.untaggedCount ?? 0) > 0) ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                                      >
                                        {formatSourcePreviewSummary(formState.sourcePreview)}
                                      </div>
                                    {/if}
                                    {#if formState?.zeroMatchConfirm?.id === source.id}
                                      <div
                                        class="space-y-2 border-l-2 border-warning-500 preset-tonal-warning p-3 text-xs leading-5"
                                        role="alert"
                                      >
                                        <p class="font-medium">
                                          0 of {formState.zeroMatchConfirm.rawCount} book{formState.zeroMatchConfirm.rawCount === 1 ? "" : "s"} matched these filters. Existing candidates will be retained, and no new books will import until a title matches.
                                        </p>
                                        <button
                                          class="btn btn-sm btn-reflow min-h-9 preset-filled-warning-500"
                                          type="submit"
                                          name="confirmZeroMatch"
                                          value="1"
                                          disabled={isPending(`source-filters-${source.id}`)}
                                          aria-busy={isPending(`source-filters-${source.id}`)}
                                        ><TriangleAlert size={14} /> Confirm & save zero-match filters</button>
                                      </div>
                                    {/if}
                                    <div class="flex flex-wrap items-center gap-2">
                                      <button
                                        class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                                        type="submit"
                                        name="intent"
                                        value="preview"
                                        disabled={isPending(`source-filters-${source.id}`)}
                                        aria-busy={isPending(`source-filters-${source.id}`)}
                                      ><Search size={14} /> Preview matches</button>
                                      <button
                                        class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                                        type="submit"
                                        name="intent"
                                        value="save"
                                        disabled={isPending(`source-filters-${source.id}`)}
                                        aria-busy={isPending(`source-filters-${source.id}`)}
                                      >{#if isPending(`source-filters-${source.id}`)}<RefreshCw size={14} class="animate-spin" />{:else}<Check size={14} />{/if} Save filters</button>
                                    </div>
                                  </form>
                                </details>
                              {/if}
                            </div>
                          </div>
                          <div class="ml-auto flex shrink-0 items-center gap-2">
                            {#if source.kind === "web" && sourceEnabled(source)}
                              <form
                                method="POST"
                                action="?/refreshSource"
                                use:enhance={setPending(`refresh-source-${source.id}`)}
                              >
                                <ProfileField profileId={data.user?.profile_id} />
                                <input type="hidden" name="id" value={source.id} />
                                <button
                                  type="submit"
                                  class="btn btn-icon btn-sm min-h-10 min-w-10 preset-tonal-secondary"
                                  aria-label={`Refresh ${source.label}`}
                                  title={`Refresh ${source.label}`}
                                  disabled={isPending(`refresh-source-${source.id}`)}
                                  aria-busy={isPending(`refresh-source-${source.id}`)}
                                >
                                  <RefreshCw
                                    size={15}
                                    class={isPending(`refresh-source-${source.id}`) ? "animate-spin" : ""}
                                  />
                                </button>
                              </form>
                            {/if}
                            <form
                              class="shrink-0"
                              method="POST"
                              action="?/toggleSource"
                              use:enhance={setPending(`toggle-source-${source.id}`, optimisticSourceToggle)}
                            >
                              <ProfileField profileId={data.user?.profile_id} />
                              <input
                                type="hidden"
                                name="id"
                                value={source.id}
                              /><SwitchControl
                                type="submit"
                                tone="primary"
                                checked={sourceEnabled(source)}
                                ariaLabel={`Toggle ${source.label}`}
                                disabled={isPending(`toggle-source-${source.id}`)}
                                busy={isPending(`toggle-source-${source.id}`)}
                              />
                            </form>
                          </div>
                        </div>{/each}
                    {:else}
                      <div class="border-b border-surface-200-800 px-1 py-5 text-sm text-surface-600-400">
                        {group.key === "permanent"
                          ? "No permanent feeds yet. Add a source to scan it on your cadence."
                          : "No one-time imports yet. Add a source when you want a single snapshot."}
                      </div>
                    {/if}
                  {/each}
                    </div>
                  {/key}
                </div>
              </div>
              <div class="min-w-0 space-y-5">
                <form
                  in:fly={{
                    y: 12,
                    duration: motionDuration(300),
                    delay: motionDelay(1),
                  }}
                  class="card min-w-0 preset-tonal-surface p-4 sm:p-6"
                  method="POST"
                  action="?/configureSourceSchedule"
                  use:enhance={setPending("source-schedule", optimisticSourceSchedule)}
                >
                  <ProfileField profileId={data.user?.profile_id} />
                  <div class="mb-4 flex items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
                      ><RefreshCw size={18} /></span
                    >
                    <div>
                      <h2 class="font-semibold text-surface-950-50">
                        Refresh cadence
                      </h2>
                      <p class="text-sm text-surface-700-300">
                        Permanent feeds only
                      </p>
                    </div>
                  </div>
                  <label class="block text-sm font-medium text-surface-800-200"
                    >Scan permanent sources<select
                      class="select mt-2 w-full min-w-0 max-w-full"
                      name="intervalHours"
                    >
                      <option value="0" selected={sourceSyncIntervalHours === 0}>Manual only</option>
                      <option value="6" selected={sourceSyncIntervalHours === 6}>Every 6 hours</option>
                      <option value="24" selected={sourceSyncIntervalHours === 24}>Daily (UTC)</option>
                      <option value="168" selected={sourceSyncIntervalHours === 168}>Weekly</option>
                    </select></label
                  >
                  <p class="mt-3 text-sm leading-6 text-surface-700-300">
                    One-time imports never enter this loop. A scheduled pass
                    keeps scanning even when the browser is closed.
                  </p>
                  <button
                    class="btn btn-reflow mt-4 min-h-11 w-full preset-filled-secondary-500"
                    type="submit"
                    disabled={isPending("source-schedule")}
                    aria-busy={isPending("source-schedule")}
                    >{#if isPending("source-schedule")}<RefreshCw
                        size={16}
                        class="animate-spin"
                      />{:else}<Check size={16} />{/if} Save cadence</button
                  >
                </form>
                <form
                  in:fly={{
                    y: 12,
                    duration: motionDuration(300),
                    delay: motionDelay(2),
                  }}
                  class="card h-fit min-w-0 preset-tonal-surface p-4 sm:p-6"
                  method="POST"
                  action="?/source"
                  use:enhance={setPending("source")}
                >
                  <ProfileField profileId={data.user?.profile_id} />
                  <div class="flex items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary"
                      ><Link2 size={18} /></span
                    >
                    <h2 class="text-lg font-semibold text-surface-950-50">
                      Add a source
                    </h2>
                  </div>
                  <label
                    class="mt-5 block text-sm font-medium text-surface-800-200"
                    >Name (optional)<input
                      class="input mt-2 w-full min-w-0 max-w-full"
                      name="label"
                      value={formState?.sourceZeroMatchConfirm?.label ?? ""}
                      placeholder="Defaults to the website name"
                    /></label
                  ><label
                    class="mt-4 block text-sm font-medium text-surface-800-200"
                    >Public URL<input
                      class="input mt-2 w-full min-w-0 max-w-full"
                      name="url"
                      type="url"
                      value={formState?.sourceZeroMatchConfirm?.url ?? ""}
                      placeholder="https://…"
                      required
                    /></label
                  ><label
                    class="mt-4 block text-sm font-medium text-surface-800-200"
                    >Source type<select class="select mt-2 w-full min-w-0 max-w-full" name="lifecycle">
                      <option value="permanent" selected={(formState?.sourceZeroMatchConfirm?.lifecycle ?? "permanent") === "permanent"}>Permanent feed · keep it fresh</option>
                      <option value="one_time" selected={formState?.sourceZeroMatchConfirm?.lifecycle === "one_time"}>One-time import · scan once</option>
                    </select></label
                  ><details
                    class="mt-4 border-l-2 border-tertiary-500/30 pl-3"
                    open={Boolean(formState?.sourceZeroMatchConfirm) || undefined}
                  >
                    <summary class="min-h-8 cursor-pointer py-2 text-sm font-medium text-tertiary-600-400 hover:text-tertiary-500-300">
                      Optional filters
                    </summary>
                    <div class="mt-3 space-y-3">
                      <label class="block text-xs font-medium text-surface-800-200">
                        Include genres
                        <input
                          class="input mt-1 w-full min-w-0 max-w-full text-sm"
                          name="includeGenres"
                          value={formState?.sourceZeroMatchConfirm?.includeGenres ?? ""}
                          placeholder="science fiction, fantasy"
                        />
                      </label>
                      <label class="block text-xs font-medium text-surface-800-200">
                        Exclude genres
                        <input
                          class="input mt-1 w-full min-w-0 max-w-full text-sm"
                          name="excludeGenres"
                          value={formState?.sourceZeroMatchConfirm?.excludeGenres ?? ""}
                          placeholder="romance, cookbook"
                        />
                      </label>
                      <p class="text-xs leading-5 text-surface-600-400">
                        Comma-separated. Include filters verify untagged books in the background before recommending them; exclusions allow untagged books until catalog tags arrive.
                      </p>
                    </div>
                  </details
                  >{#if formState?.sourceZeroMatchConfirm}<div
                      class="mt-4 space-y-2.5 border-l-2 border-warning-500 preset-tonal-warning p-3 text-xs leading-5"
                      role="alert"
                    >
                      <p class="font-medium">
                        0 of {formState.sourceZeroMatchConfirm.rawCount} book{formState.sourceZeroMatchConfirm.rawCount === 1 ? "" : "s"} in this feed matched these filters. Confirm to add the source anyway.
                      </p>
                      <button
                        class="btn btn-reflow min-h-11 w-full preset-filled-warning-500"
                        type="submit"
                        name="confirmZeroMatch"
                        value="1"
                        disabled={isPending("source")}
                        aria-busy={isPending("source")}
                      ><TriangleAlert size={16} /> Confirm &amp; add zero-match source</button>
                    </div>{/if}<button
                    class="btn btn-reflow mt-5 min-h-11 w-full preset-filled-tertiary-500"
                    type="submit"
                    disabled={isPending("source")}
                    aria-busy={isPending("source")}
                    >{#if isPending("source")}<RefreshCw
                        size={16}
                        class="animate-spin"
                      />{:else}<Link2 size={16} />{/if} Add source</button
                  >
                </form>
                <section
                  in:fly={{
                    y: 12,
                    duration: motionDuration(300),
                    delay: motionDelay(3),
                  }}
                  class="card h-fit min-w-0 preset-tonal-surface p-4 sm:p-6"
                >
                  <div class="flex items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
                      ><Upload size={18} /></span
                    >
                    <h2 class="text-reflow text-lg font-semibold text-surface-950-50">
                      OPML import &amp; export
                    </h2>
                  </div>
                  <p class="mt-3 text-sm leading-6 text-surface-700-300">
                    Upload an OPML or XML subscription file (up to 2 MB or 250
                    feeds), or export your enabled custom sources.
                  </p>
                  <form
                    class="mt-4"
                    method="POST"
                    action="?/importOpml"
                    enctype="multipart/form-data"
                    use:enhance={setPending("opml-import")}
                  >
                    <ProfileField profileId={data.user?.profile_id} />
                    <label
                      class="block min-w-0 text-sm font-medium text-surface-800-200"
                      >OPML or XML file<input
                        class="input mt-2 w-full min-w-0 max-w-full"
                        name="file"
                        type="file"
                        accept=".opml,.xml,text/x-opml,application/xml,text/xml"
                        required
                      /></label
                    ><label
                      class="mt-4 block text-sm font-medium text-surface-800-200"
                      >Source type<select
                        class="select mt-2 w-full min-w-0 max-w-full"
                        name="lifecycle"
                      >
                        <option value="permanent">Permanent feed · keep it fresh</option>
                        <option value="one_time">One-time import · scan once</option>
                      </select></label
                    ><details class="mt-4 border-l-2 border-secondary-500/30 pl-3">
                      <summary class="min-h-8 cursor-pointer py-2 text-sm font-medium text-secondary-600-400 hover:text-secondary-500-300">
                        Optional filters
                      </summary>
                      <div class="mt-3 space-y-3">
                        <label class="block text-xs font-medium text-surface-800-200">
                          Include genres
                          <input
                            class="input mt-1 w-full min-w-0 max-w-full text-sm"
                            name="includeGenres"
                            placeholder="science fiction, fantasy"
                          />
                        </label>
                        <label class="block text-xs font-medium text-surface-800-200">
                          Exclude genres
                          <input
                            class="input mt-1 w-full min-w-0 max-w-full text-sm"
                            name="excludeGenres"
                            placeholder="romance, cookbook"
                          />
                        </label>
                        <p class="text-xs leading-5 text-surface-600-400">
                          Applied to every newly added source in this OPML upload.
                        </p>
                      </div>
                    </details><button
                      class="btn btn-reflow mt-5 min-h-11 w-full preset-filled-secondary-500"
                      type="submit"
                      disabled={isPending("opml-import")}
                      aria-busy={isPending("opml-import")}
                      >{#if isPending("opml-import")}<RefreshCw
                          size={16}
                          class="animate-spin"
                        />{:else}<Upload size={16} />{/if} Import OPML</button
                    >
                  </form>
                  <StatusRegion
                    message={formState?.opmlImport
                      ? `${formState.opmlImport.imported} added, ${formState.opmlImport.duplicates} duplicate${formState.opmlImport.duplicates === 1 ? "" : "s"}, ${formState.opmlImport.skipped} skipped.`
                      : ""}
                    immediate
                    paused={activeView !== "sources"}
                  />
                  {#if formState?.opmlImport}
                    <div
                      class={`mt-4 border-l-2 p-3 text-xs leading-5 ${formState.opmlImport.skipped > 0 ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                    >
                      <p class="text-reflow font-medium">
                        {formState.opmlImport.imported} added · {formState.opmlImport.duplicates} duplicate{formState.opmlImport.duplicates === 1 ? "" : "s"} · {formState.opmlImport.skipped} skipped
                      </p>
                      {#if formState.opmlImport.skipReasons.length > 0}
                        <ul class="mt-2 space-y-1.5">
                          {#each formState.opmlImport.skipReasons as item, idx (idx)}
                            <li class="text-reflow">
                              {#if item.url}<span class="url-reflow font-medium">{item.url}</span>{" — "}{/if}{item.reason}
                            </li>
                          {/each}
                        </ul>
                      {/if}
                    </div>
                  {/if}
                  <div class="mt-5 border-t border-surface-200-800 pt-4">
                    <a
                      class="btn btn-reflow min-h-11 w-full preset-tonal-surface"
                      href="/api/sources/opml"
                      download="bookward-sources.opml"
                      data-sveltekit-reload
                      ><Download size={16} /> Export custom sources (.opml)</a
                    >
                  </div>
                </section>
              </div>
            </section>
          </div>
        {:else}
          <div
            data-view="settings"
            class="col-start-1 row-start-1 min-w-0 w-full"
            in:fade={{ duration: motionDuration(420) }}
            out:fade={{ duration: motionDuration(420) }}
          >
            <section class="mb-6 min-w-0 max-w-2xl">
              <h1
                tabindex="-1"
                data-view-heading
                class="text-reflow text-4xl font-semibold tracking-tight text-surface-950-50 sm:text-5xl"
              >
                Settings.
              </h1>
            </section>
            <section class="grid min-w-0 gap-5 lg:grid-cols-2">
              <section
                id="backup-recovery"
                bind:this={backupRecoverySection}
                tabindex="-1"
                class={`card preset-tonal-surface p-5 sm:p-6 lg:col-span-2 ${restoreFenced ? "border border-warning-500/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-warning-500" : ""}`}
              >
                {#if workspaceBackupStatus}
                <div class="mb-5 flex items-start gap-3">
                  <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary"><Database size={19} /></span>
                  <div class="min-w-0 flex-1">
                    <div class="flex flex-wrap items-center gap-3">
                      <h2 class="text-lg font-semibold text-surface-950-50">Backup &amp; recovery</h2>
                      {#if restoreFenced}
                        <span class="badge preset-tonal-warning">Recovery mode</span>
                      {/if}
                      <span class={`badge ${workspaceBackupStatus.enabled ? "preset-tonal-success" : "preset-tonal-surface"}`}>
                        {workspaceBackupStatus.enabled ? `Every ${workspaceBackupStatus.interval_hours} hours` : "Scheduled backups off"}
                      </span>
                    </div>
                    <p class="mt-1 text-sm leading-6 text-surface-700-300">
                      Last successful backup: <strong class="font-medium text-surface-950-50">{formatBackupTime(workspaceBackupStatus.last_success_at)}</strong>.
                      {#if workspaceBackupStatus.enabled} Bookward keeps the latest {workspaceBackupStatus.retention_count} snapshots in its private backup volume.{/if}
                    </p>
                  </div>
                </div>

                {#if restoreFenced && restoreFenceDetail}
                  <div class="mb-4 flex items-start gap-3 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm" role="alert">
                    <TriangleAlert size={18} class="mt-0.5 shrink-0" />
                    <div class="min-w-0 flex-1">
                      <p class="font-semibold">Database recovery mode</p>
                      <p class="mt-1 leading-6">{restoreFenceDetail}</p>
                    </div>
                  </div>
                {/if}

                <StatusRegion
                  message={workspaceBackupStatus.last_error ?? ""}
                  immediate
                  paused={activeView !== "settings"}
                />
                {#if workspaceBackupStatus.last_error && (!restoreFenced || workspaceBackupStatus.last_error !== restoreFenceDetail)}
                  <p class="mb-4 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm">{workspaceBackupStatus.last_error}</p>
                {/if}

                <p class="mb-4 border-l-2 border-warning-500/50 preset-tonal-warning p-3 text-sm leading-6 text-surface-800-200">
                  Backups contain private reading data, encrypted integration credentials, and a matching generated-key recovery file. Both files stay in the engine's private backup directory and are restored together. A configured <code class="break-words wrap-anywhere">AFTERWORD_SECRET_KEY</code> remains external and must stay the same.
                </p>

                <div class="mb-5 grid min-w-0 gap-4 border border-surface-300-700/50 p-4 sm:grid-cols-3">
                  <div class="min-w-0">
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="text-xs font-medium uppercase tracking-wider text-surface-600-400">Live database</span>
                      <span class={`badge text-xs ${workspaceBackupStatus.auto_vacuum_mode === "incremental" ? "preset-tonal-success" : "preset-tonal-surface"}`}>
                        {workspaceBackupStatus.auto_vacuum_mode === "incremental" ? "Incremental vacuum" : "Legacy layout"}
                      </span>
                    </div>
                    <p class="mt-1 text-xl font-semibold text-surface-950-50">
                      {formatStorageSize(workspaceBackupStatus.live_size_bytes ?? workspaceBackupStatus.database_size_bytes)}
                    </p>
                    <p class="mt-1 text-xs leading-5 text-surface-600-400">
                      {#if (workspaceBackupStatus.reclaimable_bytes ?? 0) > 0}
                        {formatStorageSize(workspaceBackupStatus.reclaimable_bytes)} reclaimable free pages
                      {:else}
                        No uncompacted free pages
                      {/if}
                      {#if workspaceBackupStatus.backups.length}
                        · {formatStorageSize(workspaceBackupStatus.backup_total_size_bytes)} across {workspaceBackupStatus.backups.length} {workspaceBackupStatus.backups.length === 1 ? "snapshot" : "snapshots"}
                      {/if}
                    </p>
                  </div>

                  <div class="flex min-w-0 flex-col justify-between gap-3">
                    <div>
                      <div class="flex flex-wrap items-center justify-between gap-2">
                        <span class="text-xs font-medium uppercase tracking-wider text-surface-600-400">Evidence quota</span>
                        <span class={`badge text-xs ${workspaceBackupStatus.evidence_status === "exceeded" ? "preset-tonal-error" : workspaceBackupStatus.evidence_status === "warning" ? "preset-tonal-warning" : "preset-tonal-success"}`}>
                          {workspaceBackupStatus.evidence_status === "exceeded"
                            ? "Quota reached"
                            : workspaceBackupStatus.evidence_status === "warning"
                              ? workspaceBackupStatus.evidence_rotation_enabled
                                ? "Rotating soon"
                                : "Near quota"
                              : "Healthy"}
                        </span>
                      </div>
                      <p class="mt-1 text-sm font-medium text-surface-950-50">
                        {formatStorageSize(workspaceBackupStatus.evidence_used_bytes)} <span class="font-normal text-surface-600-400">of {formatStorageSize(workspaceBackupStatus.evidence_quota_bytes ?? 512 * 1024 * 1024)}</span>
                      </p>
                      <div
                        class="mt-2 h-2 w-full overflow-hidden bg-surface-200-800"
                        role="progressbar"
                        aria-label="Replay evidence quota usage"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={evidencePercent(workspaceBackupStatus.evidence_used_bytes, workspaceBackupStatus.evidence_quota_bytes)}
                      >
                        <div
                          class={`h-full transition-all ${workspaceBackupStatus.evidence_status === "exceeded" ? "bg-error-500" : workspaceBackupStatus.evidence_status === "warning" ? "bg-warning-500" : "bg-primary-500"}`}
                          style={`width: ${evidencePercent(workspaceBackupStatus.evidence_used_bytes, workspaceBackupStatus.evidence_quota_bytes)}%`}
                        ></div>
                      </div>
                      <p class="mt-1 text-xs leading-5 text-surface-600-400">
                        {#if workspaceBackupStatus.evidence_rotation_enabled}
                          Auto-rotates oldest unattributed snapshots above 80% down to 65%.
                        {:else}
                          Opt-in rotation is off; new captures degrade cleanly at 100%.
                        {/if}
                      </p>
                    </div>
                    <form method="POST" action="?/setEvidenceRotation" use:enhance={setPending("toggle-evidence-rotation")}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="enabled" value={workspaceBackupStatus.evidence_rotation_enabled ? "0" : "1"} />
                      <button class="btn btn-reflow min-h-11 w-full preset-tonal-surface text-xs" type="submit" disabled={restoreFenced || isPending("toggle-evidence-rotation")} aria-busy={isPending("toggle-evidence-rotation")}>
                        {workspaceBackupStatus.evidence_rotation_enabled ? "Pause evidence rotation" : "Enable evidence rotation"}
                      </button>
                    </form>
                  </div>

                  <div class="flex min-w-0 flex-col justify-between gap-3">
                    <div>
                      <div class="flex flex-wrap items-center justify-between gap-2">
                        <span class="text-xs font-medium uppercase tracking-wider text-surface-600-400">Storage hygiene</span>
                        <span class={`badge text-xs ${workspaceBackupStatus.retention_enabled ? "preset-tonal-success" : "preset-tonal-surface"}`}>
                          {workspaceBackupStatus.retention_enabled ? "Retention active" : "Retention off"}
                        </span>
                      </div>
                      <p class="mt-1 text-xs leading-5 text-surface-700-300">
                        Compact storage reclaims unused SQLite pages and truncates the write-ahead log without deleting stored history.{#if workspaceBackupStatus.auto_vacuum_mode && workspaceBackupStatus.auto_vacuum_mode !== "incremental"} Compacting once upgrades this database to incremental vacuum.{/if}
                      </p>
                    </div>
                    <div class="grid min-w-0 gap-2">
                      <form method="POST" action="?/compactStorage" use:enhance={setPending("compact-storage")}>
                        <ProfileField profileId={data.user?.profile_id} />
                        <button class="btn btn-reflow min-h-11 w-full preset-tonal-primary" type="submit" disabled={restoreFenced || isPending("compact-storage")} aria-busy={isPending("compact-storage")}>
                          <RefreshCw size={16} class={isPending("compact-storage") ? "animate-spin" : ""} /> Compact storage
                        </button>
                      </form>
                      <form method="POST" action="?/setStorageRetention" use:enhance={setPending("toggle-retention")}>
                        <ProfileField profileId={data.user?.profile_id} />
                        <input type="hidden" name="enabled" value={workspaceBackupStatus.retention_enabled ? "0" : "1"} />
                        <button class="btn btn-reflow min-h-11 w-full preset-tonal-surface text-xs" type="submit" disabled={restoreFenced || isPending("toggle-retention")} aria-busy={isPending("toggle-retention")}>
                          {workspaceBackupStatus.retention_enabled ? "Pause automatic retention" : "Enable automatic retention"}
                        </button>
                      </form>
                    </div>
                  </div>
                </div>

                <div class="grid min-w-0 gap-5 lg:grid-cols-2">
                  <div class="min-w-0">
                    <form method="POST" action="?/createBackup" use:enhance={setPending("create-backup")}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <button class="btn btn-reflow min-h-11 w-full preset-filled-secondary-500" type="submit" disabled={restoreFenced || isPending("create-backup")} aria-busy={isPending("create-backup")}>
                        {#if isPending("create-backup")}<RefreshCw size={16} class="animate-spin" />{:else}<Check size={16} />{/if} Create backup now
                      </button>
                    </form>
                    <p class="mt-3 text-xs leading-5 text-surface-600-400">The snapshots and key recovery files are stored on the server and can be restored here.</p>
                    <div class="mt-4 space-y-2">
                      {#if workspaceBackupStatus.backups.length}
                        {#each workspaceBackupStatus.backups as backup (backup.id)}
                          <div class="flex flex-wrap items-center justify-between gap-3 border-b border-surface-200-800 py-2 text-sm last:border-0">
                            <span class="min-w-0 text-surface-800-200">{formatBackupTime(backup.created_at)} <span class="text-surface-600-400">· {formatBackupSize(backup.size_bytes)}</span></span>
                          </div>
                        {/each}
                      {:else}
                        <p class="py-2 text-sm text-surface-600-400">No backup files are available yet.</p>
                      {/if}
                    </div>
                  </div>

                  <div class="min-w-0 border border-surface-300-700/50 p-4">
                    <h3 class="font-semibold text-surface-950-50">Restore a backup</h3>
                    <p class="mt-1 text-sm leading-6 text-surface-700-300">{restoreFenced ? "Choose a valid snapshot below to replace the interrupted database and restore full library access." : "Restoring replaces the current database. Bookward first creates a safety backup of the current state."}</p>
                    {#if workspaceBackupStatus.backups.length}
                      <form class="mt-4 space-y-3" method="POST" action="?/restoreBackup" use:enhance={setPending("restore-backup")}>
                        <ProfileField profileId={data.user?.profile_id} />
                        <label class="block min-w-0 text-sm font-medium text-surface-800-200">Backup<select class="select mt-2 w-full" name="backupId" required>
                          {#each workspaceBackupStatus.backups as backup (backup.id)}
                            <option value={backup.id}>{formatBackupTime(backup.created_at)} · {formatBackupSize(backup.size_bytes)}</option>
                          {/each}
                        </select></label>
                        <label class="block min-w-0 text-sm font-medium text-surface-800-200">Type RESTORE to confirm<input class="input mt-2 w-full" name="confirm" autocomplete="off" required pattern="RESTORE" /></label>
                        <button class="btn btn-reflow min-h-11 w-full preset-filled-warning-500" type="submit" disabled={isPending("restore-backup")} aria-busy={isPending("restore-backup")}>
                          {#if isPending("restore-backup")}<RefreshCw size={16} class="animate-spin" />{:else}<RefreshCw size={16} />{/if} Restore selected backup
                        </button>
                      </form>
                    {:else if restoreFenced}
                      <p class="mt-4 border-l-2 border-warning-500 preset-tonal-warning p-3 text-sm leading-6" role="alert">No valid backup snapshots are available after the interrupted restore. Ask the host operator to clear the restore journal using the recovery CLI.</p>
                    {:else}
                      <p class="mt-4 text-sm text-surface-600-400">Create a backup before using restore.</p>
                    {/if}
                  </div>
                </div>
                {:else}
                  <h2 class="text-lg font-semibold text-surface-950-50">Backup &amp; recovery</h2>
                  <StatusRegion message="Loading backup status…" immediate />
                  <p class="mt-2 text-sm text-surface-700-300">Loading backup status…</p>
                {/if}
              </section>
              <div
                class={`grid min-w-0 gap-5 lg:col-span-2 lg:grid-cols-2 ${restoreFenced ? "pointer-events-none opacity-50 select-none" : ""}`}
                inert={restoreFenced || undefined}
                aria-disabled={restoreFenced ? "true" : undefined}
                data-recovery-locked={restoreFenced ? "true" : undefined}
              >
              <form
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(0),
                }}
                class="card preset-tonal-surface p-5 sm:p-6"
                method="POST"
                action="?/connectGoodreads"
                use:enhance={setPending("goodreads-rss")}
              >
                <ProfileField profileId={data.user?.profile_id} />
                <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
                  <div class="flex min-w-0 flex-wrap items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
                      ><BookOpen size={19} /></span
                    >
                    <h2
                      class="text-reflow text-lg font-semibold text-surface-950-50"
                    >
                      Goodreads RSS
                    </h2>
                  </div>
                  <span class="badge shrink-0 preset-tonal-success"
                    >Incremental</span
                  >
                </div>
                <p class="mt-1 text-sm leading-6 text-surface-700-300">
                  Pull recent reads from a public read-shelf feed. The saved
                  link syncs automatically each night at 02:00 UTC.
                </p>
                {#if workspaceProfile.goodreads_rss_last_sync_at}
                  <p class="mt-2 text-xs text-surface-600-400">
                    Last successful sync (UTC): {workspaceProfile.goodreads_rss_last_sync_at}
                  </p>
                {/if}
                {#if workspaceProfile.goodreads_rss_last_status === "failed"}
                  <p class="mt-3 border-l-2 border-error-500 preset-tonal-error p-3 text-sm leading-6" role="alert">
                    Goodreads RSS sync failed{#if workspaceProfile.goodreads_rss_last_attempt_at} on <time datetime={workspaceProfile.goodreads_rss_last_attempt_at}>{workspaceProfile.goodreads_rss_last_attempt_at}</time> UTC{/if}.
                    {workspaceProfile.goodreads_rss_last_error || "Try syncing the feed again."}
                  </p>
                {/if}
                <label
                  class="mt-5 block text-sm font-medium text-surface-800-200"
                  >Public shelf RSS URL<input
                    class="input mt-2"
                    name="url"
                    type="url"
                    value={workspaceProfile.goodreads_url}
                    placeholder="https://www.goodreads.com/review/list_rss/…"
                    required
                  /></label
                ><button
                  class="btn btn-reflow mt-5 min-h-11 w-full preset-filled-secondary-500"
                  type="submit"
                  disabled={isPending("goodreads-rss")}
                  aria-busy={isPending("goodreads-rss")}
                  >{#if isPending("goodreads-rss")}<RefreshCw
                      size={16}
                      class="animate-spin"
                    />{:else}<RefreshCw size={16} />{/if} Save &amp; sync now</button
                >
                {#if workspaceProfile.goodreads_url}
                  <button
                    class="btn btn-reflow mt-2 min-h-10 w-full preset-tonal-surface"
                    type="submit"
                    formaction="?/disconnectGoodreads"
                    formnovalidate
                    disabled={isPending("goodreads-rss")}
                  >Remove saved feed</button>
                {/if}
              </form>
              <form
                id="csv-import-settings"
                tabindex="-1"
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(1),
                }}
                class="card scroll-mt-4 preset-tonal-surface p-5 sm:p-6"
                method="POST"
                action="?/importCsv"
                enctype="multipart/form-data"
                use:enhance={setPending("csv-import")}
              >
                <ProfileField profileId={data.user?.profile_id} />
                <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
                  <div class="flex min-w-0 flex-wrap items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary"
                      ><Upload size={19} /></span
                    >
                    <h2
                      class="text-reflow text-lg font-semibold text-surface-950-50"
                    >
                      CSV library export
                    </h2>
                  </div>
                  <span class="badge shrink-0 preset-tonal-surface"
                    >Read-shelf history</span
                  >
                </div>
                <p class="mt-1 text-sm leading-6 text-surface-700-300">
                  Import completed books, ratings, and read dates from a Goodreads or The StoryGraph CSV export. Bookward detects the format automatically.
                </p>
                <label
                  class="mt-5 block min-w-0 text-sm font-medium text-surface-800-200"
                  >Goodreads or StoryGraph CSV<input
                    class="input mt-2"
                    name="file"
                    type="file"
                    accept=".csv,text/csv"
                    required
                  /></label
                ><button
                  class="btn btn-reflow mt-5 min-h-11 w-full preset-filled-tertiary-500"
                  type="submit"
                  disabled={isPending("csv-import")}
                  aria-busy={isPending("csv-import")}
                  >{#if isPending("csv-import")}<RefreshCw
                      size={16}
                      class="animate-spin"
                    />{:else}<Upload size={16} />{/if} Import CSV</button
                >
              </form>
              <form
                id="librarr-settings"
                tabindex="-1"
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(2),
                }}
                class="card scroll-mt-4 preset-tonal-surface p-5 sm:p-6"
                method="POST"
                action="?/configureLibrar"
                use:enhance={setPending("librarr", optimisticLibrarr)}
              >
                <ProfileField profileId={data.user?.profile_id} />
                <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
                  <div class="flex min-w-0 flex-wrap items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
                      ><Library size={19} /></span
                    >
                    <h2
                      class="text-reflow text-lg font-semibold text-surface-950-50"
                    >
                      Librarr
                    </h2>
                  </div>
                  <span
                    class={`badge shrink-0 ${librarrConnected ? "preset-tonal-success" : "preset-tonal-surface"}`}
                    >{librarrConnected
                      ? "Configured"
                      : "Not configured"}</span
                  >
                </div>
                <p class="mt-1 text-sm leading-6 text-surface-700-300">
                  Choose a default format for the waitlist, or search Librarr
                  and add a result immediately.
                </p>
                <label
                  class="mt-5 block text-sm font-medium text-surface-800-200"
                  >Server URL<input
                    class="input mt-2"
                    name="url"
                    type="url"
                    value={librarrUrl}
                    placeholder="http://librarr:5050"
                    required
                  /></label
                ><label
                  class="mt-4 block text-sm font-medium text-surface-800-200"
                  >API key<input
                    class="input mt-2"
                    name="apiKey"
                    type="password"
                    placeholder={librarrConnected
                      ? "Leave blank to keep current key"
                      : "Your Librarr API key"}
                  /></label
                ><label
                  class="mt-4 block text-sm font-medium text-surface-800-200"
                  >Default waitlist format<select
                    class="select mt-2"
                    name="mediaType"
                    ><option
                      value="audiobook"
                      selected={configuredLibrarrMediaType === "audiobook"}
                      >Audiobook</option
                    ><option
                      value="ebook"
                      selected={configuredLibrarrMediaType === "ebook"}
                      >Ebook</option
                    ></select
                  ></label
                ><button
                  class="btn btn-reflow mt-5 min-h-11 w-full preset-filled-secondary-500"
                  type="submit"
                  disabled={isPending("librarr")}
                  aria-busy={isPending("librarr")}
                  >{#if isPending("librarr")}<RefreshCw
                      size={16}
                      class="animate-spin"
                    />{:else}<Library size={16} />{/if} Save Librarr connection</button
                >
                {#if librarrConnected}
                  <button
                    class="btn btn-reflow mt-2 min-h-10 w-full preset-tonal-surface"
                    type="submit"
                    formaction="?/disconnectLibrar"
                    formnovalidate
                    disabled={isPending("librarr")}
                  >Disconnect Librarr</button>
                {/if}
              </form>
              <section
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(3),
                }}
                class="card preset-tonal-surface p-5 sm:p-6"
              >
                <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
                  <div class="flex min-w-0 flex-wrap items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary"
                      ><Settings2 size={19} /></span
                    >
                    <h2
                      class="text-reflow text-lg font-semibold text-surface-950-50"
                    >
                      Embedding provider
                    </h2>
                  </div>
                  <span class="badge shrink-0 preset-tonal-surface"
                    >{embeddingBackend}</span
                  >
                </div>
                <form
                  id="embedding-settings"
                  class="space-y-4"
                  method="POST"
                  action="?/configureEmbeddings"
                  use:enhance={setPending("embeddings", optimisticEmbeddings)}
                >
                  <ProfileField profileId={data.user?.profile_id} />
                  <label class="block text-sm font-medium text-surface-800-200"
                    >Provider<select
                      class="select mt-2"
                      name="backend"
                      onchange={handleEmbeddingBackendChange}
                      ><option
                        value="local"
                        selected={embeddingBackend === "local"}
                        >Local CPU · zero download</option
                      ><option
                        value="fastembed"
                        selected={embeddingBackend ===
                          "fastembed"}>Local BGE · FastEmbed</option
                      ><option
                        value="ollama"
                        selected={embeddingBackend === "ollama"}
                        >Ollama / Qwen</option
                      ><option
                        value="openai-compatible"
                        selected={embeddingBackend ===
                          "openai-compatible"}>OpenAI-compatible API</option
                      ></select
                    ></label
                  ><label class="block text-sm font-medium text-surface-800-200"
                    >Model<input
                      class="input mt-2"
                      name="model"
                      value={embeddingModel}
                      oninput={(event) =>
                        (embeddingModelOverride = (
                          event.currentTarget as HTMLInputElement
                        ).value)}
                      placeholder="qwen3-embedding:0.6b"
                      required
                    /></label
                  ><label class="block text-sm font-medium text-surface-800-200"
                    >Endpoint<input
                      class="input mt-2"
                      name="url"
                      type="url"
                      value={embeddingUrl}
                      placeholder="http://ollama:11434"
                    /></label
                  ><label class="block text-sm font-medium text-surface-800-200"
                    >API key<input
                      class="input mt-2"
                      name="apiKey"
                      type="password"
                      placeholder={workspaceProfile.embedding_api_key_set
                        ? "Already configured · leave blank to keep"
                        : "Optional"}
                    /></label
                  >{#if workspaceProfile.embedding_api_key_set}
                    <label
                      class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"
                      ><input class="checkbox size-6 shrink-0" type="checkbox" name="clearApiKey" />
                      Clear saved embedding API key</label
                    >
                  {/if}<button
                    class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                    type="submit"
                    disabled={isPending("embeddings")}
                    aria-busy={isPending("embeddings")}
                    >{#if isPending("embeddings")}<RefreshCw
                        size={16}
                        class="animate-spin"
                      />{:else}<Check size={16} />{/if} Save and test provider</button
                  >
                </form>
                <div
                  in:fly={{ y: 8, duration: motionDuration(220) }}
                  class="mt-6 flex flex-col gap-3 border border-warning-500/30 preset-tonal-warning p-4"
                  role="note"
                >
                  <div class="flex w-full items-start gap-3">
                    <TriangleAlert
                      size={22}
                      class="mt-0.5 shrink-0 text-warning-600-400"
                    />
                    <div class="min-w-0 flex-1">
                      <p class="text-base font-semibold text-surface-950-50">
                        Changing providers usually requires a full rebuild
                      </p>
                      <p class="mt-1 text-sm leading-6 text-surface-800-200">
                        Embeddings are not compatible between models. Rebuild
                        the entire database after changing providers or models
                        before scoring new books.
                      </p>
                    </div>
                  </div>
                  <form
                    method="POST"
                    action="?/rebuildEmbeddings"
                    use:enhance={setPending("rebuild-embeddings")}
                    class="w-full"
                  >
                    <ProfileField profileId={data.user?.profile_id} />
                    <button
                      class="btn btn-reflow min-h-11 w-full preset-filled-warning-500"
                      type="submit"
                      disabled={isPending("rebuild-embeddings")}
                      aria-busy={isPending("rebuild-embeddings")}
                      >{#if isPending("rebuild-embeddings")}<RefreshCw
                          size={16}
                          class="animate-spin"
                        />{:else}<RefreshCw size={16} />{/if} Rebuild embeddings</button
                    >
                  </form>
                </div>
              </section>
              <section
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(4),
                }}
                class="card preset-tonal-surface p-5 sm:p-6"
              >
                <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
                  <div class="flex min-w-0 flex-wrap items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
                      ><BookOpen size={19} /></span
                    >
                    <h2
                      class="text-reflow text-lg font-semibold text-surface-950-50"
                    >
                      Google Books API
                    </h2>
                  </div>
                  <span
                    class={`badge shrink-0 ${workspaceProfile.google_books_api_key_set ? "preset-tonal-success" : "preset-tonal-surface"}`}
                    >{workspaceProfile.google_books_api_key_set
                      ? "Configured"
                      : "Optional"}</span
                  >
                </div>
                <p class="text-sm leading-6 text-surface-700-300">
                  Add a Google Books API key to prevent rate-limit throttling when verifying and enriching new book candidates.
                  <a
                    class="inline-flex min-h-6 items-center gap-1 font-medium text-primary-600-400 underline underline-offset-2"
                    href="https://developers.google.com/books/docs/v1/using"
                    target="_blank"
                    rel="noopener noreferrer"
                    >How to create a key <ExternalLink size={13} /></a
                  >
                </p>
                <form
                  class="mt-4 space-y-4"
                  method="POST"
                  action="?/configureGoogleBooks"
                  use:enhance={setPending("google-books")}
                >
                  <ProfileField profileId={data.user?.profile_id} />
                  <label class="block text-sm font-medium text-surface-800-200"
                    >API key<input
                      class="input mt-2"
                      name="apiKey"
                      type="password"
                      placeholder={workspaceProfile.google_books_api_key_set
                        ? "Already configured · leave blank to keep"
                        : "AIza…"}
                    /></label
                  >
                  {#if workspaceProfile.google_books_api_key_set}
                    <label
                      class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"
                      ><input class="checkbox size-6 shrink-0" type="checkbox" name="clear" />
                      Clear saved API key</label
                    >
                  {/if}
                  <button
                    class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                    type="submit"
                    disabled={isPending("google-books")}
                    aria-busy={isPending("google-books")}
                    >{#if isPending("google-books")}<RefreshCw
                        size={16}
                        class="animate-spin"
                      />{:else}<Check size={16} />{/if} Save Google Books key</button
                  >
                </form>
              </section>
              <section
                id="catalog-audit-settings"
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(4),
                }}
                class="card preset-tonal-surface p-5 sm:p-6"
              >
                <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
                  <div class="flex min-w-0 flex-wrap items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-secondary"
                      ><Database size={19} /></span
                    >
                    <h2
                      class="text-reflow text-lg font-semibold text-surface-950-50"
                    >
                      Catalog audit
                    </h2>
                  </div>
                  <span
                    class={`badge shrink-0 ${
                      catalogAudit.status === "failed"
                        ? "preset-tonal-error"
                        : catalogAudit.active
                          ? "preset-tonal-secondary"
                          : catalogAudit.remaining > 0
                            ? "preset-tonal-warning"
                            : "preset-tonal-success"
                    }`}
                  >
                    {#if catalogAudit.status === "failed"}
                      Needs retry
                    {:else if catalogAudit.active}
                      {catalogAudit.mode === "full" ? "Full sweep" : "Incremental"} · {catalogAudit.status === "queued" ? "Queued" : "Running"}
                    {:else if catalogAudit.status === "paused"}
                      Paused · {catalogAudit.remaining} left
                    {:else if catalogAudit.remaining > 0}
                      {catalogAudit.remaining} due
                    {:else}
                      Up to date
                    {/if}
                  </span>
                </div>
                <p class="text-sm leading-6 text-surface-700-300">
                  Check pending or retry-eligible quarantined books in bounded {catalogAudit.batch_size}-book batches, or run an explicit full sweep to re-verify accepted books without blocking other profiles.
                </p>

                <div class="mt-4 space-y-2 border border-surface-300-700/50 p-3 text-sm">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <span class="text-xs font-semibold uppercase tracking-wide text-surface-600-400">
                      {catalogAudit.active || catalogAudit.status === "failed" || catalogAudit.status === "paused"
                        ? "Active sweep mode"
                        : "Default mode"}
                    </span>
                    <span class="font-medium text-surface-950-50">
                      {catalogAudit.mode === "full"
                        ? "Full catalog sweep"
                        : "Incremental"}
                    </span>
                  </div>
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <span class="text-surface-700-300">Remaining to check</span>
                    <strong class="text-surface-950-50">
                      {catalogAudit.remaining} {catalogAudit.remaining === 1 ? "book" : "books"}
                    </strong>
                  </div>
                  <p class="text-xs text-surface-600-400">
                    {catalogStatusCounts.accepted} accepted · {catalogStatusCounts.quarantine} quarantined{#if catalogStatusCounts.pending > 0} · {catalogStatusCounts.pending} pending{/if}
                  </p>
                  {#if catalogAudit.active}
                    <div class="pt-1">
                      <div class="mb-1 flex items-center justify-between text-xs text-surface-700-300">
                        <span>Current {catalogAudit.batch_size}-book batch</span>
                        <span>{catalogAuditPercent}%</span>
                      </div>
                      <div
                        class="h-2 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        role="progressbar"
                        aria-label="Current catalog audit batch progress"
                        aria-valuemin={0}
                        aria-valuemax={100}
                        aria-valuenow={catalogAuditPercent}
                      >
                        <div
                          class="h-full rounded-full preset-filled-secondary-500 transition-all"
                          style={`width: ${catalogAuditPercent}%`}
                        ></div>
                      </div>
                    </div>
                  {/if}
                </div>
                <StatusRegion
                  message={catalogAuditStatusMessage}
                  paused={activeView !== "settings"}
                />

                {#if catalogAudit.status === "failed" || catalogAudit.can_retry}
                  <div
                    class="mt-4 flex flex-wrap items-center gap-3 border-l-2 border-error-500 preset-tonal-error p-3 text-sm"
                    role="alert"
                  >
                    <TriangleAlert size={16} class="shrink-0" />
                    <span class="min-w-0 flex-1">
                      <strong>
                        {catalogAudit.mode === "full" ? "Full" : "Incremental"} audit {catalogAudit.status === "paused" ? "paused" : "failed"}
                      </strong>
                      {#if catalogAudit.remaining > 0}
                        · {catalogAudit.remaining} {catalogAudit.remaining === 1 ? "book" : "books"} remaining
                      {/if}
                      {#if catalogAudit.last_error}
                        <span class="mt-1 block text-xs">{catalogAudit.last_error}</span>
                      {/if}
                    </span>
                    <form
                      method="POST"
                      action="?/retryCatalogAudit"
                      use:enhance={setPending("catalog-audit-retry")}
                    >
                      <ProfileField profileId={data.user?.profile_id} />
                      <button
                        class="btn btn-sm min-h-9 preset-tonal-secondary"
                        type="submit"
                        disabled={isPending("catalog-audit-retry") || catalogAudit.active}
                        aria-busy={isPending("catalog-audit-retry")}
                      >
                        {#if isPending("catalog-audit-retry")}<RefreshCw
                            size={14}
                            class="animate-spin"
                          />{:else}<RefreshCw size={14} />{/if} Retry
                      </button>
                    </form>
                  </div>
                {/if}

                <div class="mt-4 grid gap-2 sm:grid-cols-2">
                  <form
                    method="POST"
                    action="?/auditCatalog"
                    use:enhance={setPending("catalog-audit-incremental")}
                  >
                    <ProfileField profileId={data.user?.profile_id} />
                    <input type="hidden" name="mode" value="incremental" />
                    <button
                      class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                      type="submit"
                      disabled={catalogAudit.active || isPending("catalog-audit-incremental") || isPending("catalog-audit-full")}
                      aria-busy={isPending("catalog-audit-incremental")}
                    >
                      {#if isPending("catalog-audit-incremental") || (catalogAudit.active && catalogAudit.mode === "incremental")}<RefreshCw
                          size={16}
                          class="animate-spin"
                        />{:else}<Search size={16} />{/if} Audit due books
                    </button>
                  </form>
                  <form
                    method="POST"
                    action="?/auditCatalog"
                    use:enhance={setPending("catalog-audit-full")}
                  >
                    <ProfileField profileId={data.user?.profile_id} />
                    <input type="hidden" name="mode" value="full" />
                    <button
                      class="btn btn-reflow min-h-11 w-full preset-tonal-secondary"
                      type="submit"
                      disabled={(catalogAudit.active && catalogAudit.mode === "full") || isPending("catalog-audit-full") || isPending("catalog-audit-incremental")}
                      aria-busy={isPending("catalog-audit-full")}
                    >
                      {#if isPending("catalog-audit-full") || (catalogAudit.active && catalogAudit.mode === "full")}<RefreshCw
                          size={16}
                          class="animate-spin"
                        />{:else}<RefreshCw size={16} />{/if} Re-check full catalog
                    </button>
                  </form>
                </div>
              </section>
              <section
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(4),
                }}
                class="card preset-tonal-surface p-5 sm:p-6"
              >
                <div class="mb-5 flex flex-wrap items-center justify-between gap-3">
                  <div class="flex min-w-0 flex-wrap items-center gap-3">
                    <span
                      class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
                      ><Sparkles size={19} /></span
                    >
                    <h2
                      class="text-reflow text-lg font-semibold text-surface-950-50"
                    >
                      LLM reranker
                    </h2>
                  </div>
                  <span
                    class={`badge shrink-0 ${llmEnabled ? "preset-tonal-success" : "preset-tonal-surface"}`}
                    >{llmEnabled ? "Enabled" : "Disabled"}</span
                  >
                </div>
                <p class="text-sm leading-6 text-surface-700-300">
                  Optionally rerank top recommendations with an OpenAI-compatible LLM. Pick a provider and model from
                  <a
                    class="inline-flex min-h-6 items-center font-medium text-primary-600-400 underline underline-offset-2"
                    href="https://models.dev"
                    target="_blank"
                    rel="noopener noreferrer"
                    >models.dev</a
                  >
                  or enter an endpoint directly.
                </p>
                <div class="mt-4 min-w-0 space-y-3 border border-surface-300-700/50 p-3">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <span class="text-xs font-semibold uppercase tracking-wide text-surface-600-400"
                      >models.dev selector</span
                    >
                    <button
                      type="button"
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                      onclick={() => void loadLlmCatalog()}
                      disabled={llmCatalogLoading}
                      aria-busy={llmCatalogLoading}
                    >
                      {#if llmCatalogLoading}<RefreshCw
                          size={14}
                          class="animate-spin"
                        />{:else}<Search size={14} />{/if}
                      {llmCatalogProviders.length ? "Refresh catalog" : "Load models.dev catalog"}
                    </button>
                  </div>
                  <StatusRegion
                    message={llmCatalogStatusMessage}
                    immediate={llmCatalogImmediate}
                    paused={activeView !== "settings"}
                  />
                  <InlineAlert message={llmCatalogError} size="sm" />
                  {#if llmCatalogProviders.length > 0}
                    <div class="grid min-w-0 gap-3 sm:grid-cols-2">
                      <div class="min-w-0">
                        <label class="block min-w-0 text-xs font-medium text-surface-700-300"
                          >Filter provider<input
                            class="input mt-1"
                            type="search"
                            bind:value={llmProviderSearch}
                            oninput={() => {
                              llmActiveFilter = "provider";
                              llmCatalogImmediate = false;
                            }}
                            placeholder="Search OpenAI, Google, Groq…"
                          /></label
                        >
                        <label class="mt-2 block min-w-0 text-xs font-medium text-surface-700-300"
                          >Provider<select
                            class="select mt-1"
                            value={llmProvider}
                            onchange={(event) =>
                              handleLlmProviderChange(
                                (event.currentTarget as HTMLSelectElement).value,
                              )}
                          >
                            <option value="">Choose provider…</option>
                            {#each filteredLlmProviders as provider (provider.id)}
                              <option value={provider.id}
                                >{provider.name} ({provider.models.length})</option
                              >
                            {/each}
                          </select></label
                        >
                      </div>
                      <div class="min-w-0">
                        <label class="block min-w-0 text-xs font-medium text-surface-700-300"
                          >Filter model<input
                            class="input mt-1"
                            type="search"
                            bind:value={llmModelSearch}
                            oninput={() => {
                              llmActiveFilter = "model";
                              llmCatalogImmediate = false;
                            }}
                            placeholder="Search model ID or name…"
                            disabled={!selectedCatalogProvider}
                          /></label
                        >
                        <label class="mt-2 block min-w-0 text-xs font-medium text-surface-700-300"
                          >Model<select
                            class="select mt-1"
                            value={llmModel}
                            disabled={!selectedCatalogProvider}
                            onchange={(event) => {
                              llmModelOverride = (
                                event.currentTarget as HTMLSelectElement
                              ).value;
                            }}
                          >
                            <option value="">Choose model…</option>
                            {#each filteredLlmModels as model (model.id)}
                              <option value={model.id}
                                >{model.name} ({model.id})</option
                              >
                            {/each}
                          </select></label
                        >
                      </div>
                    </div>
                  {/if}
                </div>
                <form
                  class="mt-4 space-y-4"
                  method="POST"
                  action="?/configureLlmRerank"
                  use:enhance={setPending("llm-rerank")}
                >
                  <ProfileField profileId={data.user?.profile_id} />
                  <input type="hidden" name="provider" value={llmProvider} />
                  <label
                    class="flex min-h-11 cursor-pointer items-center gap-3 text-sm font-medium text-surface-800-200"
                    ><input
                      class="checkbox size-6 shrink-0"
                      type="checkbox"
                      name="enabled"
                      checked={llmEnabled}
                      onchange={(event) =>
                        (llmEnabledOverride = (
                          event.currentTarget as HTMLInputElement
                        ).checked)}
                    />
                    Enable LLM reranking</label
                  >
                  <label class="block text-sm font-medium text-surface-800-200"
                    >API URL<input
                      class="input mt-2"
                      name="apiUrl"
                      type="url"
                      value={llmApiUrl}
                      oninput={(event) =>
                        (llmApiUrlOverride = (
                          event.currentTarget as HTMLInputElement
                        ).value)}
                      placeholder="https://api.openai.com/v1/chat/completions"
                    /></label
                  >
                  <label class="block text-sm font-medium text-surface-800-200"
                    >Model<input
                      class="input mt-2"
                      name="model"
                      value={llmModel}
                      oninput={(event) =>
                        (llmModelOverride = (
                          event.currentTarget as HTMLInputElement
                        ).value)}
                      placeholder="gpt-4o-mini"
                    /></label
                  >
                  <label class="block text-sm font-medium text-surface-800-200"
                    >API key<input
                      class="input mt-2"
                      name="apiKey"
                      type="password"
                      placeholder={llmRerank.api_key_set
                        ? "Already configured · leave blank to keep"
                        : "sk-…"}
                    /></label
                  >
                  {#if llmRerank.api_key_set}
                    <label
                      class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"
                      ><input class="checkbox size-6 shrink-0" type="checkbox" name="clearApiKey" />
                      Clear saved LLM API key</label
                    >
                  {/if}
                  <button
                    class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                    type="submit"
                    disabled={isPending("llm-rerank")}
                    aria-busy={isPending("llm-rerank")}
                    >{#if isPending("llm-rerank")}<RefreshCw
                        size={16}
                        class="animate-spin"
                      />{:else}<Check size={16} />{/if} Save LLM reranker</button
                  >
                </form>
              </section>
              <section
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(4),
                }}
                class="card preset-tonal-surface p-5 sm:p-6 lg:col-span-2"
              >
                <div class="mb-5 flex items-start gap-3">
                  <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
                    ><KeyRound size={19} /></span
                  >
                  <div class="min-w-0 flex-1">
                    <h2 class="text-reflow text-lg font-semibold text-surface-950-50">API access</h2>
                    <p class="mt-1 text-sm leading-6 text-surface-700-300">
                      Connect automations and other apps to Bookward with a token. Tokens are shown only once when created.
                    </p>
                  </div>
                </div>

                <div class="mb-5 min-w-0 border border-surface-300-700/50 p-3 text-sm">
                  <span class="block text-xs font-semibold uppercase tracking-wide text-surface-600-400">API base URL</span>
                  <code class="url-reflow mt-1 block text-surface-950-50">{page.url.origin}/api/v1</code>
                  <span class="mt-2 block text-xs leading-5 text-surface-700-300">Send the token as <code class="break-words wrap-anywhere">Authorization: Bearer &lt;token&gt;</code>.</span>
                </div>

                {#if revealedApiToken}
                  <div class="mb-5 border-l-2 border-success-500 preset-tonal-success p-4">
                    <div class="flex flex-wrap items-start gap-3">
                      <Check size={18} class="mt-0.5 shrink-0" aria-hidden="true" />
                      <div class="min-w-0 flex-1 basis-[8rem]">
                        <div role="alert">
                          <p class="font-semibold">Copy this token now</p>
                          <p class="mt-1 text-xs leading-5">For your security, Bookward will not display it again.</p>
                        </div>
                        <code class="url-reflow mt-3 block rounded bg-surface-950-50/10 p-2 text-xs">{revealedApiToken}</code>
                      </div>
                      <button
                        class="btn btn-sm min-h-9 shrink-0 preset-tonal-success"
                        type="button"
                        title="Copy API token"
                        aria-label="Copy API token"
                        onclick={() => void copyApiToken()}
                      ><Copy size={14} /> Copy</button>
                    </div>
                  </div>
                {/if}
                <StatusRegion
                  message={apiTokenCopyStatus && !apiTokenCopyStatus.error ? apiTokenCopyStatus.message : ""}
                  immediate
                  paused={activeView !== "settings"}
                  class={apiTokenCopyStatus && !apiTokenCopyStatus.error ? "mb-3 text-xs text-surface-700-300" : "sr-only"}
                />
                {#if apiTokenCopyStatus?.error}
                  <InlineAlert message={apiTokenCopyStatus.message} size="sm" class="mb-3" />
                {/if}

                <form method="POST" action="?/createApiToken" use:enhance={setPending("create-api-token")} class="flex flex-col gap-3 sm:flex-row sm:items-end">
                  <ProfileField profileId={data.user?.profile_id} />
                  <label class="block min-w-0 flex-1 text-sm font-medium text-surface-800-200">
                    Token name
                    <input class="input mt-2" name="name" maxlength="100" placeholder="Home Assistant" required />
                  </label>
                  <button class="btn btn-reflow min-h-11 preset-filled-primary-500" type="submit" disabled={isPending("create-api-token")} aria-busy={isPending("create-api-token")}>
                    {#if isPending("create-api-token")}<RefreshCw size={16} class="animate-spin" />{:else}<KeyRound size={16} />{/if} Generate token
                  </button>
                </form>

                {#if apiTokens.length}
                  <div class="mt-6 border-t border-surface-300-700/40 pt-5">
                    <h3 class="text-sm font-semibold text-surface-950-50">Existing tokens</h3>
                    <ul class="mt-3 divide-y divide-surface-300-700/40 border border-surface-300-700/40">
                      {#each apiTokens as token (token.id)}
                        <li class="flex flex-wrap items-center gap-3 p-3">
                          <div class="min-w-0 flex-1 basis-[8rem]">
                            <p class="text-reflow text-sm font-medium text-surface-950-50">{token.name}</p>
                            <p class="mt-1 text-xs text-surface-700-300"><code class="break-words wrap-anywhere">{token.token_prefix}…</code> · Created {token.created_at}</p>
                            {#if token.last_used_at}<p class="mt-1 text-xs text-surface-700-300">Last used {token.last_used_at}</p>{/if}
                          </div>
                          {#if token.revoked_at}
                            <span class="badge preset-tonal-error">Revoked</span>
                          {:else}
                            <details>
                              <summary class="btn btn-sm btn-reflow min-h-9 cursor-pointer preset-tonal-error" aria-label={`Revoke API token ${token.name}`}><Trash size={14} /> Revoke</summary>
                              <form method="POST" action="?/revokeApiToken" use:enhance={setPending(`revoke-api-token-${token.id}`, optimisticRevokeToken)} class="mt-2 grid max-w-xs justify-items-start gap-2">
                                <ProfileField profileId={data.user?.profile_id} />
                                <input type="hidden" name="id" value={token.id} />
                                <p class="text-xs text-surface-700-300">Apps using this token will lose access to Bookward.</p>
                                <button class="btn btn-sm btn-reflow min-h-9 preset-filled-error-500" type="submit" aria-label={`Confirm revoke: ${token.name}`} disabled={isPending(`revoke-api-token-${token.id}`)} aria-busy={isPending(`revoke-api-token-${token.id}`)}>Confirm revoke</button>
                              </form>
                            </details>
                          {/if}
                        </li>
                      {/each}
                    </ul>
                  </div>
                {/if}
              </section>
              <section
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(4),
                }}
                class="card preset-tonal-surface p-5 sm:p-6 lg:col-span-2"
              >
                <form method="POST" action="?/configureDigest" use:enhance={setPending("digest-settings", optimisticDigestSettings)}>
                  <ProfileField profileId={data.user?.profile_id} />
                  <div class="relative flex min-w-0 flex-wrap items-center gap-4">
                    <span class="grid size-11 shrink-0 place-items-center preset-tonal-secondary" aria-hidden="true"><Bell size={20} /></span>
                    <div class="min-w-0 flex-1">
                      <div class="flex flex-wrap items-center gap-3">
                        <h2 class="text-lg font-semibold text-surface-950-50">
                          <label id="digest-enabled-label" for="digest-enabled" class="cursor-pointer after:absolute after:inset-0 after:z-10 after:content-['']">Weekly digest</label>
                        </h2>
                        <span class="badge preset-tonal-surface">{digestEnabled ? "On" : "Off"}</span>
                      </div>
                      <p id="digest-enabled-description" class="mt-1 text-sm text-surface-700-300">A short list of your strongest new matches, on your schedule.</p>
                    </div>
                    <SwitchControl
                      id="digest-enabled"
                      name="enabled"
                      ariaLabelledBy="digest-enabled-label"
                      ariaDescribedBy="digest-enabled-description"
                      class="z-20"
                      bind:checked={() => digestEnabled, (next) => (digestEnabledOverride = next)}
                    />
                  </div>

                  <div class="mt-6 min-w-0">
                    <div class="grid min-w-0 gap-5 lg:grid-cols-[0.95fr_1.05fr]">
                      <section class="min-w-0 preset-tonal-surface p-4 sm:p-5">
                        <div class="mb-4 flex min-w-0 flex-wrap items-center justify-between gap-3">
                          <div class="min-w-0">
                            <h3 class="font-semibold text-surface-950-50">Schedule</h3>
                            <p class="mt-1 text-sm text-surface-700-300">When should Bookward check in?</p>
                          </div>
                          <span class="badge shrink-0 preset-tonal-secondary">{digestEnabled ? "Automatic" : "Paused"}</span>
                        </div>
                        <div class="grid min-w-0 gap-4 sm:grid-cols-2">
                          <label class="block min-w-0 text-sm font-medium text-surface-800-200">Day<select class="select mt-2" name="day" value={String(digestDay)} onchange={(event) => (digestDayOverride = Number((event.currentTarget as HTMLSelectElement).value))}>
                            <option value="1" selected={digestDay === 1}>Monday</option>
                            <option value="2" selected={digestDay === 2}>Tuesday</option>
                            <option value="3" selected={digestDay === 3}>Wednesday</option>
                            <option value="4" selected={digestDay === 4}>Thursday</option>
                            <option value="5" selected={digestDay === 5}>Friday</option>
                            <option value="6" selected={digestDay === 6}>Saturday</option>
                            <option value="7" selected={digestDay === 7}>Sunday</option>
                          </select></label>
                          <label class="block min-w-0 text-sm font-medium text-surface-800-200">Time<input class="input mt-2" name="time" type="time" value={digestTime} oninput={(event) => (digestTimeOverride = (event.currentTarget as HTMLInputElement).value)} required /></label>
                          <label class="block min-w-0 text-sm font-medium text-surface-800-200 sm:col-span-2">Timezone<input class="input mt-2" name="timezone" value={digestTimezone} oninput={(event) => (digestTimezoneOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="America/Phoenix" required /></label>
                          <label class="block min-w-0 text-sm font-medium text-surface-800-200">Minimum match<input class="input mt-2" name="minimumScore" type="number" min="0" max="100" step="1" value={digestMinimumScore} oninput={(event) => (digestMinimumScoreOverride = (event.currentTarget as HTMLInputElement).value)} required /></label>
                          <label class="block min-w-0 text-sm font-medium text-surface-800-200">Books per digest<input class="input mt-2" name="maximumBooks" type="number" min="1" max="20" step="1" value={digestMaximumBooks} oninput={(event) => (digestMaximumBooksOverride = (event.currentTarget as HTMLInputElement).value)} required /></label>
                        </div>
                        <div class="relative mt-4 flex min-w-0 items-center justify-between gap-4 border-t border-surface-300-700/40 pt-4 text-sm font-medium text-surface-800-200">
                          <div class="min-w-0 flex-1">
                            <label id="digest-only-new-label" for="digest-only-new" class="block cursor-pointer text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Only send new books</label>
                            <p id="digest-only-new-description" class="mt-1 text-xs font-normal text-surface-700-300">Skip recommendations already included in a digest.</p>
                          </div>
                          <SwitchControl
                            id="digest-only-new"
                            name="onlyNew"
                            ariaLabelledBy="digest-only-new-label"
                            ariaDescribedBy="digest-only-new-description"
                            class="z-20"
                            bind:checked={() => digestOnlyNew, (next) => (digestOnlyNewOverride = next)}
                          />
                        </div>
                      </section>

                      <section class="min-w-0 preset-tonal-surface p-4 sm:p-5">
                        <div class="mb-4 min-w-0">
                          <h3 class="font-semibold text-surface-950-50">Delivery</h3>
                          <p class="mt-1 text-sm text-surface-700-300">Configure and test one or both channels before turning on the schedule.</p>
                        </div>
                        <div class="grid min-w-0 gap-3">
                          <div class="relative min-w-0 border border-surface-300-700/50 p-4">
                            <div class="relative flex min-w-0 items-center gap-3">
                              <span class="grid size-9 shrink-0 place-items-center preset-tonal-secondary" aria-hidden="true"><MessageCircle size={17} /></span>
                              <div class="min-w-0 flex-1">
                                <label id="digest-discord-label" for="digest-discord" class="block cursor-pointer font-medium text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Discord</label>
                                <p id="digest-discord-description" class="mt-0.5 text-xs text-surface-700-300">Post to a webhook</p>
                              </div>
                              <SwitchControl
                                id="digest-discord"
                                name="channels"
                                value="discord"
                                ariaLabelledBy="digest-discord-label"
                                ariaDescribedBy="digest-discord-description"
                                class="z-20"
                                bind:checked={() => digestDiscord, (next) => (digestDiscordOverride = next)}
                              />
                            </div>
                            {#if digestDiscord}<div in:slide={{ duration: motionDuration(200) }} out:fade={{ duration: motionDuration(140) }} class="mt-4 min-w-0 space-y-3">
                              <label class="block min-w-0 text-sm font-medium text-surface-800-200">Webhook URL<input class="input mt-2" name="discordWebhook" type="url" value={digestDiscordWebhook} oninput={(event) => (digestDiscordWebhook = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.discord_webhook_set ? "Already configured · leave blank to keep" : "https://discord.com/api/webhooks/…"} /></label>
                              {#if digestSettings.discord_webhook_set}<label class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"><input class="checkbox size-6 shrink-0" type="checkbox" name="clearDiscord" checked={digestClearDiscord} onchange={(event) => (digestClearDiscord = (event.currentTarget as HTMLInputElement).checked)} /> Clear saved webhook</label>{/if}
                            </div>{:else}<input type="hidden" name="discordWebhook" value="" />{/if}
                          </div>

                          <div class="relative min-w-0 border border-surface-300-700/50 p-4">
                            <div class="relative flex min-w-0 items-center gap-3">
                              <span class="grid size-9 shrink-0 place-items-center preset-tonal-tertiary" aria-hidden="true"><Mail size={17} /></span>
                              <div class="min-w-0 flex-1">
                                <label id="digest-email-label" for="digest-email" class="block cursor-pointer font-medium text-surface-950-50 after:absolute after:inset-0 after:z-10 after:content-['']">Email</label>
                                <p id="digest-email-description" class="mt-0.5 text-xs text-surface-700-300">Send through your SMTP server</p>
                              </div>
                              <SwitchControl
                                id="digest-email"
                                name="channels"
                                value="email"
                                ariaLabelledBy="digest-email-label"
                                ariaDescribedBy="digest-email-description"
                                activeClass="preset-filled-tertiary-500"
                                class="z-20"
                                bind:checked={() => digestEmail, (next) => (digestEmailOverride = next)}
                              />
                            </div>
                            {#if digestEmail}<div in:slide={{ duration: motionDuration(200) }} out:fade={{ duration: motionDuration(140) }} class="mt-4 min-w-0 space-y-4">
                              <div class="grid min-w-0 gap-4 sm:grid-cols-2">
                                <label class="block min-w-0 text-sm font-medium text-surface-800-200">Recipient<input class="input mt-2" name="emailTo" type="email" value={digestEmailTo} oninput={(event) => (digestEmailToOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="you@example.com" /></label>
                                <label class="block min-w-0 text-sm font-medium text-surface-800-200">From address<input class="input mt-2" name="emailFrom" type="email" value={digestEmailFrom} oninput={(event) => (digestEmailFromOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="bookward@example.com" /></label>
                                <label class="block min-w-0 text-sm font-medium text-surface-800-200 sm:col-span-2">SMTP host<input class="input mt-2" name="smtpHost" value={digestSmtpHost} oninput={(event) => (digestSmtpHostOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="smtp.example.com" /></label>
                                <label class="block min-w-0 text-sm font-medium text-surface-800-200">Port<input class="input mt-2" name="smtpPort" type="number" min="1" max="65535" value={digestSmtpPort} oninput={(event) => (digestSmtpPortOverride = (event.currentTarget as HTMLInputElement).value)} /></label>
                                <label class="block min-w-0 text-sm font-medium text-surface-800-200">Security<select class="select mt-2" name="smtpSecurity" value={digestSmtpSecurity} onchange={(event) => (digestSmtpSecurityOverride = (event.currentTarget as HTMLSelectElement).value as "none" | "starttls" | "ssl")}><option value="starttls" selected={digestSmtpSecurity === "starttls"}>STARTTLS</option><option value="ssl" selected={digestSmtpSecurity === "ssl"}>SSL / TLS</option><option value="none" selected={digestSmtpSecurity === "none"}>None</option></select></label>
                                <label class="block min-w-0 text-sm font-medium text-surface-800-200">Username<input class="input mt-2" name="smtpUsername" value={digestSmtpUsername} oninput={(event) => (digestSmtpUsername = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.smtp_username_set ? "Already configured · leave blank" : "Optional"} /></label>
                                <label class="block min-w-0 text-sm font-medium text-surface-800-200">Password<input class="input mt-2" name="smtpPassword" type="password" value={digestSmtpPassword} oninput={(event) => (digestSmtpPassword = (event.currentTarget as HTMLInputElement).value)} placeholder={digestSettings.smtp_password_set ? "Already configured · leave blank" : "Optional"} /></label>
                              </div>
                              {#if digestSettings.smtp_username_set || digestSettings.smtp_password_set}<label class="flex min-h-10 cursor-pointer items-center gap-3 text-xs text-surface-700-300"><input class="checkbox size-6 shrink-0" type="checkbox" name="clearSmtpCredentials" checked={digestClearSmtpCredentials} onchange={(event) => (digestClearSmtpCredentials = (event.currentTarget as HTMLInputElement).checked)} /> Clear saved credentials</label>{/if}
                            </div>{:else}<input type="hidden" name="emailTo" value={digestEmailTo} /><input type="hidden" name="emailFrom" value={digestEmailFrom} /><input type="hidden" name="smtpHost" value={digestSmtpHost} /><input type="hidden" name="smtpPort" value={digestSmtpPort} /><input type="hidden" name="smtpSecurity" value={digestSmtpSecurity} />{/if}
                          </div>
                        </div>
                      </section>
                    </div>
                    <label class="mt-5 block min-w-0 text-sm font-medium text-surface-800-200">Bookward public URL<input class="input mt-2" name="appUrl" type="url" value={digestAppUrl} oninput={(event) => (digestAppUrlOverride = (event.currentTarget as HTMLInputElement).value)} placeholder="https://bookward.example.com" required /></label>
                  </div>
                  <StatusRegion
                    message={digestDirty ? "Save digest settings to apply your edits before sending a test or running the digest." : ""}
                    paused={activeView !== "settings"}
                  />
                  <div class="mt-6 flex flex-col gap-3 border-t border-surface-300-700/40 pt-5 sm:flex-row sm:items-center sm:justify-between">
                    {#if digestDirty}
                      <p class="text-sm font-medium text-warning-700-300">Save digest settings to apply your edits before sending a test or running the digest.</p>
                    {:else if digestEnabled}
                      <p class="text-sm text-surface-700-300">Bookward checks this schedule even while the browser is closed.</p>
                    {:else}
                      <p in:fade={{ duration: motionDuration(180) }} class="text-sm text-surface-700-300">Weekly schedule is off. Save a channel below to test delivery before turning on automatic digests.</p>
                    {/if}
                    <button class="btn btn-reflow min-h-11 w-full preset-filled-secondary-500 sm:w-auto" type="submit" disabled={isPending("digest-settings")} aria-busy={isPending("digest-settings")}>{#if isPending("digest-settings")}<RefreshCw size={16} class="animate-spin" />{:else}<Check size={16} />{/if} Save digest settings</button>
                  </div>
                </form>
                <div class="mt-5 flex flex-wrap items-center gap-2 border-t border-surface-300-700/40 pt-5">
                  {#each ["discord", "email"] as const as channel}
                    {#if shouldShowDigestTestButton(digestSettings, digestDraft, channel)}<form method="POST" action="?/sendDigestTest" use:enhance={setPending(`digest-test-${channel}`)}>
                      <ProfileField profileId={data.user?.profile_id} />
                      <input type="hidden" name="channel" value={channel} />
                      <button class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary" type="submit" disabled={!canTestDigestChannel(digestSettings, digestDraft, channel) || isPending(`digest-test-${channel}`)} aria-busy={isPending(`digest-test-${channel}`)}>{#if channel === "discord"}<MessageCircle size={15} />{:else}<Mail size={15} />{/if}{#if isPending(`digest-test-${channel}`)}<RefreshCw size={15} class="animate-spin" />{:else}Send {channel} test{/if}</button>
                    </form>{/if}
                  {/each}
                  <form method="POST" action="?/runDigest" use:enhance={setPending("digest-run")} class="ml-auto">
                    <ProfileField profileId={data.user?.profile_id} />
                    <button class="btn btn-sm btn-reflow min-h-10 preset-filled-tertiary-500" type="submit" disabled={!canRunDigestNow(digestSettings, digestDraft) || isPending("digest-run")} aria-busy={isPending("digest-run")}><Send size={15} /> Run digest now</button>
                  </form>
                </div>
                <StatusRegion
                  message={digestSettings.last_delivery
                    ? `Last ${digestSettings.last_delivery.channel} delivery: ${digestSettings.last_delivery.status}${digestSettings.last_delivery.error ? `. ${digestSettings.last_delivery.error}` : ""}`
                    : ""}
                  immediate
                  paused={activeView !== "settings"}
                />
                {#if digestSettings.last_delivery}
                  {@const delivery = digestSettings.last_delivery}
                  <div class={`mt-4 flex flex-wrap items-center gap-3 border-l-2 p-3 text-sm ${delivery.status === "failed" ? "border-error-500 preset-tonal-error" : delivery.status === "sent" ? "border-success-500 preset-tonal-success" : "border-secondary-500 preset-tonal-secondary"}`}>
                    {#if delivery.status === "sent"}<Check size={16} class="shrink-0" />{:else if delivery.status === "failed"}<TriangleAlert size={16} class="shrink-0" />{:else}<Clock size={16} class="shrink-0" aria-hidden="true" />{/if}
                    <span class="min-w-0 flex-1">Last {delivery.channel} delivery: <strong>{delivery.status}</strong>{#if delivery.sent_at} · {formatDeliveryDate(delivery.sent_at)}{:else if delivery.updated_at} · {formatDeliveryDate(delivery.updated_at)}{/if}{#if delivery.error}<span class="mt-1 block text-xs">{delivery.error}</span>{/if}</span>
                    {#if delivery.status === "failed"}<form method="POST" action="?/retryDigest" use:enhance={setPending("digest-retry")}>
                      <ProfileField profileId={data.user?.profile_id} /><input type="hidden" name="id" value={delivery.id} /><button class="btn btn-sm min-h-9 preset-tonal-secondary" type="submit" disabled={isPending("digest-retry")} aria-busy={isPending("digest-retry")}><RefreshCw size={14} /> Retry</button></form>{/if}
                  </div>
                {/if}
              </section>
              <section
                in:fly={{
                  y: 12,
                  duration: motionDuration(300),
                  delay: motionDelay(5),
                }}
                class="card preset-tonal-surface p-5 sm:p-6 lg:col-span-2"
              >
                <div class="mb-5 flex flex-wrap items-center gap-3">
                  <span
                    class="grid size-10 shrink-0 place-items-center preset-tonal-primary"
                    ><BookOpen size={19} /></span
                  >
                  <h2 class="text-reflow flex-1 text-lg font-semibold text-surface-950-50">Recent reads</h2>
                  <button id="recent-reads-view-history" type="button" class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary" onclick={() => go("decisions", "read")}>View full history <ArrowRight size={14} /></button>
                </div>
                {#if !hydratedSlices.history && !restoreFenced}
                  {#if sliceHydrationErrors.settings}
                    <div class="flex min-h-28 flex-col items-center justify-center gap-3 preset-tonal-surface p-6 text-center">
                      <InlineAlert message={sliceHydrationErrors.settings} size="sm" />
                      <button
                        type="button"
                        class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
                        onclick={() => retrySliceHydration("settings")}
                      ><RefreshCw size={14} /> Try again</button>
                    </div>
                  {:else}
                    <div
                      class="flex min-h-28 items-center justify-center gap-3 preset-tonal-surface p-6 text-sm text-surface-700-300"
                      aria-busy="true"
                    >
                      <RefreshCw size={17} class="animate-spin" />Loading recent reads…
                    </div>
                  {/if}
                {:else if recentReads.length}<div
                    class="grid min-w-0 gap-2 sm:grid-cols-2 lg:grid-cols-3"
                  >
                    {#each recentReads as item (item.id)}<div
                        in:fly={{
                          y: 8,
                          duration: motionDuration(220),
                          delay: motionDelay(item.id % 6, 20),
                        }}
                        out:fade={{ duration: motionDuration(100) }}
                        class="flex min-h-16 min-w-0 flex-wrap items-center gap-3 preset-tonal-surface p-3"
                      >
                        <BookOpen size={15} class="shrink-0 text-primary-500" />
                        <div class="min-w-0 flex-1 basis-[8rem]">
                          <span
                            class="text-reflow block text-sm font-medium text-surface-950-50"
                            >{item.title}</span
                          ><small
                            class="text-reflow mt-0.5 block text-xs text-surface-700-300"
                            >{item.author}</small
                          >
                        </div>
                        {#if item.rating}<StarRatingBadge
                            rating={item.rating}
                            class="shrink-0 text-xs font-semibold text-primary-600-400"
                          />{/if}
                        <div class="min-w-0 basis-full">
                          <StarRating
                            value={item.rating}
                            label={`Rating for ${item.title}`}
                            busy={pendingRatingIds.has(item.id)}
                            groupKey={`recent-${item.id}`}
                            onchange={(nextRating, trigger, clearedViaButton) =>
                              void ratingController.update(item, nextRating, "recent", trigger, clearedViaButton)}
                          />
                        </div>
                      </div>{/each}
                  </div>{:else}<p
                    in:fade={{ duration: motionDuration(220) }}
                    class="text-sm text-surface-700-300"
                  >
                    Import a Goodreads history to start tuning your
                    recommendations.
                  </p>{/if}
              </section>
              </div>
            </section>
          </div>
        {/if}
      </div>
    </main>
  </div>

  <nav
    class="sticky inset-x-0 bottom-0 z-40 mt-auto flex flex-wrap border-t preset-filled-surface-50-950 pb-[env(safe-area-inset-bottom)] md:hidden"
    aria-label="Mobile navigation"
  >
    {#each navItems as item}{@const Icon = item.icon}<button
        type="button"
        class={`relative flex min-h-16 flex-1 flex-col items-center justify-center gap-1 px-1 py-1.5 text-xs disabled:pointer-events-none disabled:opacity-45 sm:px-1.5 ${activeView === item.id ? "text-primary-600-400" : "text-surface-700-300"}`}
        aria-current={activeView === item.id ? "page" : undefined}
        disabled={restoreFenced && item.id !== "settings"}
        onclick={() => go(item.id)}
        ><Icon
          size={19}
          strokeWidth={activeView === item.id ? 2.2 : 1.8}
        /><span class="flex items-center gap-0.5">{item.shortLabel}{#if item.id === "saved"}<span class="badge badge-sm px-1 preset-tonal-secondary">{shortlistTotalCount}</span>{/if}</span>{#if activeView === item.id}<span
            in:scale={{ duration: motionDuration(150) }}
            out:fade={{ duration: motionDuration(90) }}
            class="absolute bottom-1 size-1 rounded-full preset-filled-primary-500"
            aria-hidden="true"
          ></span>{/if}</button
      >{/each}
  </nav>
  {#if markReadBook}
    <ModalDialog
      open={Boolean(markReadBook)}
      ariaLabelledby="mark-read-title"
      ariaDescribedby="mark-read-description"
      fallback={resolveMarkReadFallback}
      onClose={closeMarkRead}
      class="relative isolate max-h-[min(42rem,calc(100dvh-2rem))] w-[min(36rem,calc(100vw-2rem))] overflow-y-auto rounded-[2rem] border border-primary-500/25 preset-filled-surface-50-950 shadow-2xl shadow-surface-950/60"
    >
        <div class="pointer-events-none absolute inset-0 -z-10 overflow-hidden" aria-hidden="true">
          <div class="absolute -right-20 -top-28 size-72 rounded-full bg-primary-500/15 blur-3xl"></div>
          <div class="absolute -bottom-28 -left-20 size-72 rounded-full bg-secondary-500/10 blur-3xl"></div>
        </div>
        <div class="flex items-start justify-between gap-4 border-b border-surface-200-800/70 p-4 sm:gap-5 sm:p-7">
          <div class="flex min-w-0 flex-1 flex-wrap items-center gap-3 sm:gap-4">
            <span class="grid size-12 shrink-0 place-items-center rounded-2xl border border-primary-500/25 bg-primary-500/10 text-primary-600-400 shadow-inner shadow-primary-500/10">
              <BookOpen size={22} />
            </span>
            <div class="min-w-0 flex-1 basis-[4.5rem]">
              <p class="text-[0.68rem] font-semibold uppercase tracking-[0.22em] text-primary-600-400">Keep the story</p>
              <h2 id="mark-read-title" class="text-reflow mt-1 text-2xl font-semibold tracking-tight text-surface-950-50 sm:text-3xl">Mark Read: {markReadBook.title}</h2>
            </div>
          </div>
          <button
            type="button"
            class="btn btn-icon btn-sm min-h-9 min-w-9 shrink-0 rounded-full preset-tonal-surface"
            aria-label="Close Mark Read dialog"
            data-modal-initial-focus
            onclick={closeMarkRead}
          ><X size={17} /></button>
        </div>

        <form method="POST" action="?/markRead" use:enhance={submitMarkRead(markReadBook.id)}>
          <div class="min-w-0 p-4 sm:p-7">
            <ProfileField profileId={data.user?.profile_id} />
            <input type="hidden" name="id" value={markReadBook.id} />
            <input type="hidden" name="rating" value={markReadRating || ""} />
            <input type="hidden" name="historical" value={markReadHistorical ? "1" : ""} />

            <div class="flex flex-wrap items-center gap-4 rounded-2xl border border-surface-200-800/80 bg-surface-950/5 p-3 sm:p-4">
              <div class="relative grid h-18 w-12 aspect-[2/3] shrink-0 place-items-center overflow-hidden rounded-xl border border-surface-200-800/80 bg-surface-900/40">
                <BookOpen size={22} class="text-surface-600-400" aria-hidden="true" />
                {#if markReadBook.cover_url}
                  <img
                    src={markReadBook.cover_url}
                    alt=""
                    width="48"
                    height="72"
                    class="absolute inset-0 h-full w-full object-cover"
                    onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)}
                  />
                {/if}
              </div>
              <div class="min-w-0 flex-1 basis-[8rem]">
                <p class="text-reflow text-lg font-semibold leading-snug text-surface-950-50">{markReadBook.title}</p>
                <p class="text-reflow mt-1 text-sm text-surface-700-300">{markReadBook.author}</p>
              </div>
              <span class="ml-auto hidden size-9 shrink-0 place-items-center rounded-full bg-secondary-500/10 text-secondary-600-400 sm:grid" aria-hidden="true"><Check size={17} /></span>
            </div>

            <p id="mark-read-description" class="mt-5 max-w-md text-sm leading-6 text-surface-700-300">
              {markReadHistorical
                ? "Log a book you read in the past so your taste profile learns from it without attributing it as a fresh Bookward recommendation conversion."
                : "Add this book to your read history. You can leave a rating now, or keep the moment unrated."}
            </p>

            <div class="mt-5">
              <p class="text-sm font-semibold text-surface-950-50">When did you read this book?</p>
              <div class="mt-2 grid grid-cols-2 gap-2" role="group" aria-label="When did you read this book?">
                <button
                  type="button"
                  class={`btn btn-sm btn-reflow min-h-10 ${!markReadHistorical ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
                  aria-pressed={!markReadHistorical}
                  onclick={() => (markReadHistorical = false)}
                >Finished recently</button>
                <button
                  type="button"
                  class={`btn btn-sm btn-reflow min-h-10 ${markReadHistorical ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
                  aria-pressed={markReadHistorical}
                  onclick={() => (markReadHistorical = true)}
                >Read in the past</button>
              </div>
            </div>

            <div class="mt-5">
              <div class="flex items-baseline justify-between gap-3">
                <label for="mark-read-date" class="text-sm font-semibold text-surface-950-50">Completion date</label>
                <span class="text-xs text-surface-600-400">Optional</span>
              </div>
              <div class="mt-2 flex flex-wrap items-center gap-2">
                <input
                  id="mark-read-date"
                  type="date"
                  name="read_at"
                  max={todayIsoDate}
                  bind:value={markReadDate}
                  class="input min-h-10 w-auto min-w-[11rem] preset-tonal-surface"
                />
                {#if markReadDate}
                  <button
                    type="button"
                    class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                    onclick={() => (markReadDate = "")}
                  >Clear date</button>
                {/if}
              </div>
            </div>

            <MarkReadErrorAlert
              message={markReadError}
              transitionDuration={motionDuration(180)}
            />

            <div class="mt-6">
              <div class="flex items-baseline justify-between gap-3">
                <p id="mark-read-rating-label" class="text-sm font-semibold text-surface-950-50">How did it stay with you?</p>
                <span class="text-xs text-surface-600-400">Optional</span>
              </div>
              <StarRating bind:value={markReadRating} labelledBy="mark-read-rating-label" />
            </div>
          </div>

          <div class="flex flex-col-reverse gap-2 border-t border-surface-200-800/70 bg-surface-950/5 p-5 sm:flex-row sm:justify-end sm:p-6">
            <button type="button" class="btn btn-reflow min-h-11 preset-tonal-surface" onclick={closeMarkRead}>Not yet</button>
            <button
              type="submit"
              class="btn btn-reflow min-h-11 preset-filled-primary-500"
              disabled={isPending(`shortlist-read-${markReadBook.id}`)}
              aria-busy={isPending(`shortlist-read-${markReadBook.id}`)}
            >
              {#if isPending(`shortlist-read-${markReadBook.id}`)}<RefreshCw size={16} class="animate-spin" /> Saving…{:else}<Check size={16} /> Mark Read{/if}
            </button>
          </div>
        </form>
    </ModalDialog>
  {/if}
  {#if librarrSearchOpen}
    <ModalDialog
      open={librarrSearchOpen}
      ariaLabelledby="librarr-search-title"
      onClose={closeLibrarrSearch}
      class="card max-h-[min(44rem,calc(100dvh-2rem))] w-[min(42rem,calc(100vw-2rem))] preset-filled-surface-50-950 shadow-2xl shadow-surface-950/30 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:flex-col [@media(min-height:28rem)]:overflow-y-hidden"
    >
        <div
          class="flex shrink-0 items-start justify-between gap-4 border-b border-surface-200-800 p-4 sm:p-6"
        >
          <div class="min-w-0">
            <p class="text-sm font-medium text-primary-600-400">
              Librarr search
            </p>
            <h2
              id="librarr-search-title"
              class="text-reflow mt-1 text-2xl font-semibold tracking-tight text-surface-950-50"
            >
              Find a book to add
            </h2>
            <p class="text-reflow mt-1 text-sm text-surface-700-300">
              {librarrSearchBook?.title} · {librarrSearchBook?.author}
            </p>
          </div>
          <button
            type="button"
            class="btn btn-icon btn-sm min-h-9 min-w-9 shrink-0 preset-tonal-surface"
            aria-label="Close Librarr search"
            onclick={closeLibrarrSearch}><X size={17} /></button
          >
        </div>
        <div class="min-w-0 p-4 sm:p-6 [@media(min-height:28rem)]:max-h-[calc(100dvh-11rem)] [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:overflow-y-auto">
          <form
            class="flex flex-col gap-3 sm:flex-row sm:items-center"
            onsubmit={(event) => {
              event.preventDefault();
              void searchLibrarr();
            }}
          >
            <label
              class="input flex min-h-12 min-w-0 flex-1 cursor-text items-center gap-2 py-0!"
              ><Search size={17} class="shrink-0 text-surface-600-400" /><input
                class="input-ghost min-h-12 min-w-0 flex-1 self-stretch"
                data-modal-initial-focus
                bind:value={librarrQuery}
                aria-label="Search Librarr by title or author"
                placeholder="Search title or author"
              /></label
            >
            <label class="sr-only" for="librarr-media-type">Format</label
            ><select
              id="librarr-media-type"
              class="select min-h-12 sm:mx-1 sm:w-40"
              bind:value={librarrMediaType}
              onchange={handleLibrarrMediaTypeChange}
              ><option value="audiobook">Audiobook</option><option value="ebook"
                >Ebook</option
              ></select
            >
            <button
              type="submit"
              class="btn btn-reflow min-h-12 preset-filled-primary-500"
              aria-busy={librarrSearchState === "searching"}
              >{#if librarrSearchState === "searching"}<RefreshCw
                  size={16}
                  class="animate-spin"
                />{:else}<Search size={16} />{/if} Search</button
            >
          </form>
          <StatusRegion
            message={librarrStatusMessage}
            immediate={librarrSearchImmediate}
            announceOnMount
          />
          <StatusRegion
            message={librarrSearchMessage}
            immediate
          />
          {#if librarrSearchMessage}<div
              in:fly={{ y: -8, duration: motionDuration(180) }}
              class="mt-4 flex items-center gap-2 preset-tonal-success p-3 text-sm"
            >
              <Check size={16} aria-hidden="true" />
              {librarrSearchMessage}
            </div>{/if}
          {#if librarrSearchError}<div
              in:fly={{ y: -8, duration: motionDuration(180) }}
              class="mt-4 flex flex-wrap items-center justify-between gap-3 preset-tonal-error p-3 text-sm"
              role="alert"
            >
              <div class="flex min-w-0 flex-1 items-start gap-2">
                <CircleQuestionMark size={16} class="mt-0.5 shrink-0" />
                <span>{librarrSearchError}</span>
              </div>
              {#if canRetryLibrarrSearch(librarrSearchState, librarrQuery)}
                <button
                  type="button"
                  class="btn btn-sm min-h-9 shrink-0 preset-tonal-surface"
                  onclick={() => void searchLibrarr()}
                >
                  <RefreshCw size={14} /> Retry
                </button>
              {/if}
            </div>{/if}
          {#if librarrSearchState === "searching" && librarrResults.length === 0}
            <div
              in:fade={{ duration: motionDuration(160) }}
              class="grid min-h-48 place-items-center text-sm text-surface-700-300"
            >
              <RefreshCw size={22} class="animate-spin text-primary-500" /> Searching
              Librarr…
            </div>
          {:else if librarrSearchState === "searching"}
            <div
              class="mt-4 flex items-center gap-2 text-sm text-surface-700-300"
            >
              <RefreshCw size={15} class="animate-spin text-primary-500" />
              Searching Librarr… {librarrResults.length} matches so far
            </div>
          {/if}
          {#if shouldShowLibrarrEmptyBanner(librarrSearchState, librarrResults.length, librarrSearchError)}
            <div
              in:fade={{ duration: motionDuration(160) }}
              class="grid min-h-48 place-items-center text-center text-sm text-surface-700-300"
            >
              <div>
                <BookOpen size={24} class="mx-auto mb-3 text-primary-500" />
                <p>No {librarrSearchedMediaType} results found.</p>
                <p class="mt-1">Try a title, author, or a shorter search.</p>
              </div>
            </div>
          {/if}
          {#if librarrResults.length}
            {#if highConfidenceLibrarrResults.length > 1}<div class="mt-5 flex flex-wrap items-center justify-between gap-3 border border-primary-500/30 preset-tonal-primary p-3 text-sm"><span><strong>{highConfidenceLibrarrResults.length} high-confidence matches</strong><span class="ml-1 text-surface-700-300">(Librarr score ≥ 90)</span></span><button type="button" class="btn btn-sm btn-reflow min-h-11 preset-filled-primary-500" onclick={() => void addHighConfidenceLibrarrResults()} disabled={librarrAddingKey !== null || librarrBulkAdding} aria-busy={librarrBulkAdding}>{#if librarrBulkAdding}<RefreshCw size={14} class="animate-spin" /> Adding…{:else}<Library size={14} /> Add high-confidence matches{/if}</button></div>{/if}
            <div class="mt-5 space-y-3">
              {#each librarrResults as result, index (resultKey(result, index))}
                {@const cover = resultCover(result)}
                <article
                  in:fly={{
                    y: 10,
                    duration: motionDuration(220),
                    delay: motionDelay(index, 24),
                  }}
                  class="flex min-w-0 flex-wrap items-center gap-3 preset-tonal-surface p-3 sm:gap-4 sm:p-4"
                >
                  <div
                    class="relative grid h-18 w-12 aspect-[2/3] shrink-0 place-items-center overflow-hidden rounded-lg preset-filled-surface-500"
                  >
                    <BookOpen
                      size={22}
                      class="text-surface-600-400"
                      aria-hidden="true"
                    />
                    {#if cover}<img
                        in:fade={{ duration: motionDuration(180) }}
                        class="absolute inset-0 h-full w-full object-cover"
                        src={cover}
                        alt={`Cover of ${resultTitle(result)}`}
                        width="48"
                        height="72"
                        loading="lazy"
                        onerror={(event) =>
                          ((event.currentTarget as HTMLImageElement).hidden =
                            true)}
                      />{/if}
                  </div>
                  <div class="min-w-0 flex-1 basis-[8rem]">
                    <h3
                      class="text-reflow text-base font-semibold text-surface-950-50 sm:text-lg"
                    >
                      {resultTitle(result)}
                    </h3>
                    <p class="text-reflow mt-1 text-sm text-surface-700-300">
                      {resultAuthor(result)}
                    </p>
                    <span
                      class="mt-1 block text-xs capitalize text-surface-600-400"
                      >{resultFormat(result)}</span
                    >
                    {#if resultScore(result) !== null}<span class="mt-1 block text-xs text-primary-600-400">Librarr match {resultScore(result)}/100</span>{/if}
                  </div>
                  <button
                    type="button"
                    class="btn btn-sm ml-auto min-h-11 min-w-11 shrink-0 preset-tonal-secondary"
                    aria-label={`${librarrAdded.has(resultIdentity(result)) ? "Added" : "Add"} ${resultTitle(result)} to Librarr`}
                    disabled={librarrAddingKey !== null || librarrBulkAdding ||
                      librarrAdded.has(resultIdentity(result))}
                    aria-busy={librarrAddingKey === resultIdentity(result)}
                    onclick={() => void addLibrarrResult(result, index)}
                    >{#if librarrAddingKey === resultIdentity(result)}<RefreshCw
                        size={15}
                        class="animate-spin"
                      />{:else if librarrAdded.has(resultIdentity(result))}<Check
                        size={15}
                      />{:else}<Library size={15} />{/if}<span
                      class="hidden sm:inline"
                      >{librarrAdded.has(resultIdentity(result)) ? "Added" : "Add"}</span
                    ></button
                  >
                </article>
              {/each}
            </div>
          {/if}
        </div>
    </ModalDialog>
  {/if}
</div>
