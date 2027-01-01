<script lang="ts">
  import { tick, untrack } from "svelte";
  import { enhance, type SubmitFunction } from "$app/forms";
  import { fade, fly, slide } from "svelte/transition";
  import {
    ArrowUpRight,
    BookCheck,
    Bookmark,
    BookOpen,
    Check,
    ClipboardList,
    Compass,
    Download,
    Link2,
    Pause,
    Play,
    Plus,
    RefreshCw,
    ScanBarcode,
    Search,
    Sparkles,
    TriangleAlert,
    Upload,
    X,
  } from "@lucide/svelte";
  import {
    supportsIsbnBarcodeScanner,
    type IsbnScannerCloseReason,
  } from "#lib/barcode-scanner.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import IsbnScannerModal from "#lib/components/IsbnScannerModal.svelte";
  import BatchIsbnQueue from "./BatchIsbnQueue.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import SegmentedTabs from "#lib/components/SegmentedTabs.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import SwitchControl from "#lib/components/SwitchControl.svelte";
  import type { DecisionFilter, View } from "#lib/page-state.js";
  import {
    canonicalIsbn,
    looksLikeIsbnQuery,
  } from "#lib/reading-history-metadata.js";
  import { createSourceEditSubmit } from "#lib/source-edit-form-action.js";
  import {
    formatSourceFilterStatus,
    formatSourceScanStatus,
    matchesSourceSearch,
    matchesSourceStatusFilter,
    normalizeSourceSearchQuery,
    sortSourcesForTriage,
    sourceNeedsAttention,
    sourceScanTone,
    type SourceStatusFilter,
  } from "#lib/source-health.js";
  import type {
    ActionResponseData,
    BookCheckResult,
    CatalogSearchResult,
    FormState,
    LibraryStatus,
    OptimisticChange,
    OptimisticFactory,
    PageBook,
    PageProfile,
    PageSource,
    RatingPick,
    ReaderPageData,
    SetPendingFn,
  } from "./types.js";

  type SourcesPanel = "import" | "permanent" | "one_time" | "pasted";
  type ImportMode = "paste" | "ratings" | "check" | "url" | "opml";

  let {
    data,
    sources,
    profile,
    formState: formStateProp,
    activeView,
    restoreFenced = false,
    defaultSourceEnabled,
    activeSourceCount,
    sourceEnabled,
    optimisticDefaultToggle,
    optimisticSourceToggle,
    optimisticBulkSourceToggle = () => {},
    setPending,
    withPending,
    isPending,
    isSourceScanning = () => false,
    announceActionError,
    onSourceEditSuccess,
    librarrConnected = false,
    candidateStatusOverrides = {},
    onOpenMarkRead,
    onOpenLibrarrSearch,
    onBrowseSource,
    onNavigateView,
    motionDuration,
    motionDelay,
  }: {
    data: ReaderPageData;
    sources: PageSource[];
    profile: PageProfile;
    formState: FormState;
    activeView: View;
    restoreFenced?: boolean;
    defaultSourceEnabled: boolean;
    activeSourceCount: number;
    sourceEnabled: (source: { id: number; enabled: number }) => boolean;
    optimisticDefaultToggle: () => OptimisticChange;
    optimisticSourceToggle: OptimisticFactory;
    optimisticBulkSourceToggle?: OptimisticFactory;
    setPending: SetPendingFn;
    withPending: (key: string, add: boolean) => void;
    isPending: (key: string) => boolean;
    isSourceScanning?: (source: PageSource) => boolean;
    announceActionError: (message: string) => void;
    onSourceEditSuccess: (data?: ActionResponseData, sourceId?: number) => void;
    librarrConnected?: boolean;
    candidateStatusOverrides?: Record<number, string>;
    onOpenMarkRead?: (
      book: PageBook,
      options?: { historical?: boolean; preserveOpener?: boolean },
    ) => void;
    onOpenLibrarrSearch?: (
      book: { id: number; title: string; author: string },
      options?: { preserveOpener?: boolean },
    ) => void;
    onBrowseSource?: (sourceId: number) => void;
    onNavigateView?: (view: View, decisionFilter?: DecisionFilter) => void;
    motionDuration: (duration: number) => number;
    motionDelay: (index: number, step?: number) => number;
  } = $props();

  const formState = $derived(formStateProp);

  const initialBookCheck = untrack(() =>
    !formStateProp?.bookSearch && !formStateProp?.bookCheck
      ? (data.initialBookCheckSearch ?? null)
      : null,
  );

  let activePanel = $state<SourcesPanel>(
    untrack(() =>
      formStateProp?.opmlImport ||
      formStateProp?.sourceZeroMatchConfirm ||
      formStateProp?.bookSearch ||
      formStateProp?.bookCheck ||
      formStateProp?.ratingPicks ||
      formStateProp?.ratingListImport ||
      formStateProp?.ratingPicksError ||
      initialBookCheck ||
      formStateProp?.pastedSourceImport ||
      (formStateProp?.pastedSourcePreview &&
        formStateProp.pastedSourcePreview.sourceId == null)
        ? "import"
        : formStateProp?.pastedSourceAppend ||
            formStateProp?.pastedSourcePreview?.sourceId != null
          ? "pasted"
          : "permanent",
    ),
  );
  let importMode = $state<ImportMode>(
    untrack(() =>
      formStateProp?.opmlImport
        ? "opml"
        : formStateProp?.sourceZeroMatchConfirm
          ? "url"
          : formStateProp?.ratingPicks || formStateProp?.ratingListImport || formStateProp?.ratingPicksError
            ? "ratings"
            : formStateProp?.bookSearch || formStateProp?.bookCheck || initialBookCheck
              ? "check"
              : "paste",
    ),
  );
  let pasteName = $state("");
  let pasteText = $state("");
  let pasteTextareaEl = $state<HTMLTextAreaElement | null>(null);
  let ratingPicks = $state<RatingPick[] | null>(untrack(() => formStateProp?.ratingPicks ?? null));
  let selectedRatingBooks = $state<string[]>([]);
  let ratingListName = $state("");
  let ratingListNameEl = $state<HTMLInputElement | null>(null);
  const ratingPicksBusy = $derived(
    isPending("ratings-preview") || isPending("paste-source") || isPending("paste-source-preview"),
  );
  let bookSearchQuery = $state(
    untrack(() => formStateProp?.bookSearch?.query ?? initialBookCheck?.query ?? ""),
  );
  let bookSearchFormEl = $state<HTMLFormElement | null>(null);
  let bookSearchInputEl = $state<HTMLInputElement | null>(null);
  let canScanIsbn = $state(false);
  let scannerOpen = $state(false);
  let scannerContinuous = $state(false);
  let scannerOpener = $state<HTMLElement | null>(null);
  let checkMode = $state<"single" | "batch">("single");
  let batchQueueCount = $state(0);
  let batchQueueRef = $state<{
    enqueueScannedIsbn: (isbn: string) => {
      status: "queued" | "duplicate";
      count: number;
      message: string;
    };
  } | null>(null);
  let bookSearchValidationError = $state(
    untrack(() =>
      formStateProp?.bookSearch ? "" : (initialBookCheck?.error ?? ""),
    ),
  );
  let bookSearchResults = $state<CatalogSearchResult[]>(
    untrack(() =>
      formStateProp?.bookSearch?.results
        ? backfillBookSearchResults(
            formStateProp.bookSearch.results,
            formStateProp.bookCheck,
            "",
          )
        : (initialBookCheck?.results ?? []),
    ),
  );
  let bookSearchAttempted = $state(
    untrack(
      () =>
        Boolean(formStateProp?.bookSearch) ||
        Boolean(initialBookCheck?.attempted),
    ),
  );
  let activeBookCheck = $state<BookCheckResult | null>(
    untrack(() => formStateProp?.bookCheck ?? null),
  );
  let selectedMatchKey = $state("");
  let localCandidateStatusOverrides = $state<Record<number, LibraryStatus | null>>({});
  let sourceSearch = $state("");
  let statusFilter = $state<SourceStatusFilter>("all");
  let filterStatusImmediate = $state(false);
  let openSourceEditIds = $state(new Set<number>());
  let sourceEditDrafts = $state<Record<number, { label: string; url: string }>>(
    {},
  );
  let openSourceAppendIds = $state(new Set<number>());
  let sourceAppendDrafts = $state<Record<number, string>>({});
  let openSourceFilterIds = $state(new Set<number>());
  let sourceFilterDrafts = $state<
    Record<number, { includeGenres: string; excludeGenres: string }>
  >({});
  let opmlExportError = $state("");
  let opmlExporting = $state(false);
  let sourceScheduleOverride = $state<number | null>(null);

  function catalogMatchKey(match: {
    provider?: string;
    provider_id?: string;
    isbn13?: string;
    isbn10?: string;
    title: string;
    author: string;
  }): string {
    if (match.provider && match.provider_id) {
      return `${match.provider}:${match.provider_id}`;
    }
    if (match.isbn13) return `isbn13:${match.isbn13}`;
    if (match.isbn10) return `isbn10:${match.isbn10}`;
    return `${match.title.toLowerCase()}::${match.author.toLowerCase()}`;
  }

  function effectiveLibraryStatus(
    candidateId: number | null | undefined,
    fallback: LibraryStatus | null | undefined,
  ): LibraryStatus | null {
    if (typeof candidateId === "number" && candidateId > 0) {
      if (candidateId in localCandidateStatusOverrides) {
        return localCandidateStatusOverrides[candidateId] ?? null;
      }
      const external = candidateStatusOverrides[candidateId];
      if (
        external === "read" ||
        external === "saved" ||
        external === "imported" ||
        external === "maybe_later" ||
        external === "dnf" ||
        external === "rejected"
      ) {
        return external;
      }
      if (external === "new" || external === "checked" || external === "recommended") {
        return null;
      }
    }
    return fallback ?? null;
  }

  function formatReleaseDisplay(
    releaseDate: string | null | undefined,
    dateKind?: string,
  ): string {
    const raw = (releaseDate ?? "").trim();
    if (!raw) return "";
    if (dateKind === "year" || /^\d{4}$/.test(raw) || raw.endsWith("-01-01")) {
      return raw.slice(0, 4);
    }
    return raw;
  }

  function backfillBookSearchResults(
    results: CatalogSearchResult[],
    check: BookCheckResult | null | undefined,
    selectedKey: string,
  ): CatalogSearchResult[] {
    if (!check || !(check.candidate_id > 0) || results.length === 0) {
      return results;
    }
    const checkedId = check.candidate_id;
    const normalizedTitle = check.title.trim().toLowerCase();
    const normalizedAuthor = check.author.trim().toLowerCase();
    let changed = false;
    const nextResults = results.map((match) => {
      const matchesSelected =
        Boolean(selectedKey) && catalogMatchKey(match) === selectedKey;
      const matchesById =
        match.candidate_id != null && match.candidate_id === checkedId;
      const matchesByIsbn =
        (Boolean(match.isbn13) && match.isbn13 === check.isbn13) ||
        (Boolean(match.isbn10) && match.isbn10 === check.isbn10);
      const matchesByTitleAuthor =
        match.title.trim().toLowerCase() === normalizedTitle &&
        match.author.trim().toLowerCase() === normalizedAuthor;
      if (!matchesSelected && !matchesById && !matchesByIsbn && !matchesByTitleAuthor) {
        return match;
      }
      const nextLibraryStatus =
        check.library_status !== undefined ? check.library_status : match.library_status;
      const nextLibraryRating =
        check.library_rating !== undefined ? check.library_rating : match.library_rating;
      if (
        match.candidate_id === checkedId &&
        match.library_status === nextLibraryStatus &&
        match.library_rating === nextLibraryRating
      ) {
        return match;
      }
      changed = true;
      return {
        ...match,
        candidate_id: checkedId,
        library_status: nextLibraryStatus,
        library_rating: nextLibraryRating,
      };
    });
    return changed ? nextResults : results;
  }

  function bookCheckToPageBook(check: BookCheckResult): PageBook {
    const status = effectiveLibraryStatus(check.candidate_id, check.library_status);
    const explanation = check.explanation ?? [];
    return {
      id: check.candidate_id,
      title: check.title,
      author: check.author,
      description: check.description,
      synopsis: check.description ?? "",
      cover_url: check.cover_url,
      source_url: "",
      release_date: check.release_date ?? null,
      date_kind: check.date_kind ?? "unknown",
      published_on: check.release_date ?? null,
      published_kind: check.date_kind ?? "unknown",
      genres: check.genres ?? [],
      score: check.score ?? 0,
      explanation,
      reason: explanation[0] ?? "",
      status: status ?? check.candidate_status ?? "checked",
      isbn13: check.isbn13 ?? "",
      isbn10: check.isbn10 ?? "",
    } as unknown as PageBook;
  }

  const handleBookSearchSubmit: SubmitFunction = (input) => {
    const q = String(input.formData.get("q") ?? "").trim();
    if (!q) {
      bookSearchValidationError = "Enter a book title, author, or ISBN to search.";
      input.cancel();
      return;
    }
    if (looksLikeIsbnQuery(q) && !canonicalIsbn(q)) {
      bookSearchValidationError =
        "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.";
      input.cancel();
      return;
    }
    bookSearchValidationError = "";
    return setPending("search-book")(input);
  };

  $effect(() => {
    let cancelled = false;
    void supportsIsbnBarcodeScanner().then((supported) => {
      if (!cancelled) {
        canScanIsbn = supported;
      }
    });
    return () => {
      cancelled = true;
    };
  });

  $effect(() => {
    if (
      scannerOpen &&
      (activeView !== "sources" ||
        activePanel !== "import" ||
        importMode !== "check" ||
        (scannerContinuous && checkMode !== "batch"))
    ) {
      scannerOpen = false;
    }
  });

  async function handleIsbnScanned(isbn: string) {
    if (scannerContinuous) {
      return batchQueueRef?.enqueueScannedIsbn(isbn);
    }
    scannerOpen = false;
    bookSearchValidationError = "";
    bookSearchQuery = isbn;
    await tick();
    if (bookSearchFormEl) {
      if (typeof bookSearchFormEl.requestSubmit === "function") {
        bookSearchFormEl.requestSubmit();
      } else {
        bookSearchFormEl.dispatchEvent(
          new Event("submit", { bubbles: true, cancelable: true }),
        );
      }
    }
  }

  async function handleIsbnScannerClose(reason?: IsbnScannerCloseReason) {
    const wasContinuous = scannerContinuous;
    scannerOpen = false;
    scannerContinuous = false;
    if (reason === "denied" && !wasContinuous) {
      await tick();
      bookSearchInputEl?.focus();
    }
  }

  async function sendCheckedBookToPasteList(check: BookCheckResult) {
    const entry =
      check.author && check.author !== "Unknown author"
        ? `${check.title} by ${check.author}`
        : check.title;
    const existingLines = pasteText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    if (existingLines.length === 0) {
      pasteText = entry;
    } else if (!existingLines.includes(entry)) {
      pasteText = `${pasteText.trimEnd()}\n${entry}`;
    }
    activePanel = "import";
    importMode = "paste";
    await tick();
    pasteTextareaEl?.focus();
  }

  function handleLibraryNavigation(
    event: MouseEvent,
    view: View,
    filter?: DecisionFilter,
  ) {
    if (
      !onNavigateView ||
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
    onNavigateView(view, filter);
  }

  function handleSelectCatalogMatch(matchKey: string): SubmitFunction {
    return (input) => {
      selectedMatchKey = matchKey;
      return setPending(`check-book-${matchKey}`)(input);
    };
  }

  function handleCheckedBookShortlist(
    check: BookCheckResult,
    targetStatus: "saved" | "recommended",
  ): SubmitFunction {
    const candidateId = check.candidate_id;
    const fallbackSnapshots = new Map<number, PageBook>([
      [candidateId, bookCheckToPageBook(check)],
    ]);
    return setPending(
      `check-decide-${candidateId}`,
      () => {
        const prev =
          candidateId in localCandidateStatusOverrides
            ? localCandidateStatusOverrides[candidateId]
            : undefined;
        const nextOverride: LibraryStatus | null =
          targetStatus === "saved" ? "saved" : null;
        localCandidateStatusOverrides = {
          ...localCandidateStatusOverrides,
          [candidateId]: nextOverride,
        };
        return {
          commit: () => {
            if (
              candidateId in localCandidateStatusOverrides &&
              localCandidateStatusOverrides[candidateId] === nextOverride
            ) {
              const next = { ...localCandidateStatusOverrides };
              delete next[candidateId];
              localCandidateStatusOverrides = next;
            }
          },
          rollback: () => {
            const next = { ...localCandidateStatusOverrides };
            if (prev === undefined) {
              delete next[candidateId];
            } else {
              next[candidateId] = prev;
            }
            localCandidateStatusOverrides = next;
          },
        };
      },
      { fallbackSnapshots },
    );
  }

  function libraryStatusLabel(
    status: string | null | undefined,
    rating: number | null | undefined,
  ): string {
    switch (status) {
      case "read":
        return rating != null
          ? `Already read · ${Number.isInteger(rating) ? rating : rating.toFixed(1)}/5`
          : "Already read";
      case "currently-reading":
        return "Currently reading";
      case "did-not-finish":
      case "dnf":
        return "Did not finish";
      case "to-read":
        return "Want to read";
      case "saved":
        return "Saved to shortlist";
      case "imported":
        return "Imported";
      case "maybe_later":
        return "Snoozed";
      case "rejected":
        return "Dismissed";
      default:
        return "";
    }
  }

  function libraryStatusBadgeClass(status: string | null | undefined): string {
    if (status === "read" || status === "imported") {
      return "preset-tonal-success";
    }
    if (status === "rejected" || status === "did-not-finish" || status === "dnf") {
      return "preset-tonal-warning";
    }
    return "preset-tonal-primary";
  }

  function historyFilterForLibraryStatus(
    status: LibraryStatus | null | undefined,
  ): DecisionFilter | null {
    switch (status) {
      case "read":
        return "read";
      case "rejected":
        return "rejected";
      case "did-not-finish":
      case "dnf":
        return "dnf";
      case "maybe_later":
        return "waiting";
      default:
        return null;
    }
  }

  const sourceSyncIntervalHours = $derived(
    sourceScheduleOverride ?? profile.source_sync_interval_hours,
  );

  const permanentSources = $derived(
    sources.filter(
      (source) => source.kind !== "pasted" && source.lifecycle !== "one_time",
    ),
  );
  const oneTimeSources = $derived(
    sources.filter(
      (source) => source.kind !== "pasted" && source.lifecycle === "one_time",
    ),
  );
  const pastedSources = $derived(
    sources.filter((source) => source.kind === "pasted"),
  );

  const sortedPermanentSources = $derived(
    sortSourcesForTriage(permanentSources, sourceEnabled),
  );
  const sortedOneTimeSources = $derived(
    sortSourcesForTriage(oneTimeSources, sourceEnabled),
  );
  const sortedPastedSources = $derived(
    sortSourcesForTriage(pastedSources, sourceEnabled),
  );

  const hasActiveSourceFilter = $derived(
    Boolean(normalizeSourceSearchQuery(sourceSearch)) || statusFilter !== "all",
  );

  function sourceMatchesFilters(
    source: PageSource,
    query: string,
    filter: SourceStatusFilter,
  ): boolean {
    return (
      matchesSourceSearch(source, query) &&
      matchesSourceStatusFilter(
        {
          enabled: sourceEnabled(source),
          lastScannedAt: source.last_scanned_at,
          lastStatus: source.last_status,
        },
        filter,
      )
    );
  }

  const defaultDemoSearchTarget = {
    label: "Bookward demo books Bundled sample",
    kind: "builtin",
  };

  const defaultSourceMatchesSearch = $derived(
    matchesSourceSearch(defaultDemoSearchTarget, sourceSearch),
  );
  const showDefaultSource = $derived(
    defaultSourceMatchesSearch &&
      matchesSourceStatusFilter({ enabled: defaultSourceEnabled }, statusFilter),
  );

  const filteredPermanentSources = $derived(
    sortedPermanentSources.filter((source) =>
      sourceMatchesFilters(source, sourceSearch, statusFilter),
    ),
  );
  const permanentAttentionSources = $derived(
    filteredPermanentSources.filter(
      (source) =>
        sourceEnabled(source) &&
        sourceNeedsAttention(source.last_scanned_at, source.last_status),
    ),
  );
  const permanentHealthySources = $derived(
    filteredPermanentSources.filter(
      (source) =>
        sourceEnabled(source) &&
        !sourceNeedsAttention(source.last_scanned_at, source.last_status),
    ),
  );
  const permanentPausedSources = $derived(
    filteredPermanentSources.filter((source) => !sourceEnabled(source)),
  );

  const filteredOneTimeSources = $derived(
    sortedOneTimeSources.filter((source) =>
      sourceMatchesFilters(source, sourceSearch, statusFilter),
    ),
  );
  const filteredPastedSources = $derived(
    sortedPastedSources.filter((source) =>
      sourceMatchesFilters(source, sourceSearch, statusFilter),
    ),
  );

  function isEligibleCustomSource(source: PageSource): boolean {
    return (
      !source.is_default &&
      source.kind !== "builtin" &&
      source.kind !== "association"
    );
  }

  const exportableWebSources = $derived(
    sources.filter(
      (source) =>
        source.kind === "web" && !source.is_default && Boolean(source.is_custom),
    ),
  );
  const exportableActiveWebFeedCount = $derived(
    exportableWebSources.filter((source) => sourceEnabled(source)).length,
  );
  const exportablePausedWebFeedCount = $derived(
    exportableWebSources.filter((source) => !sourceEnabled(source)).length,
  );

  const visibleCustomSources = $derived(
    activePanel === "permanent"
      ? filteredPermanentSources.filter(isEligibleCustomSource)
      : activePanel === "one_time"
        ? filteredOneTimeSources.filter(isEligibleCustomSource)
        : activePanel === "pasted"
          ? filteredPastedSources.filter(isEligibleCustomSource)
          : [],
  );
  const visibleActiveCustomSources = $derived(
    visibleCustomSources.filter((source) => sourceEnabled(source)),
  );
  const visiblePausedCustomSources = $derived(
    visibleCustomSources.filter((source) => !sourceEnabled(source)),
  );
  const showBulkActionBar = $derived(
    activePanel !== "import" &&
      visibleCustomSources.length >= 2 &&
      (visibleActiveCustomSources.length > 0 ||
        visiblePausedCustomSources.length > 0),
  );

  let bulkActionBarEl = $state<HTMLDivElement | null>(null);
  let restoreFocusAfterBulkAction = $state(false);

  const handleBulkToggleEnhance: SubmitFunction = (input) => {
    restoreFocusAfterBulkAction = true;
    const inner = setPending("bulk-toggle-sources", optimisticBulkSourceToggle)(input);
    return async (result) => {
      if (typeof inner === "function") {
        await inner(result);
      }
      if (restoreFocusAfterBulkAction && typeof document !== "undefined") {
        restoreFocusAfterBulkAction = false;
        const active = document.activeElement;
        if (!active || active === document.body || (bulkActionBarEl && !document.contains(active))) {
          document.getElementById("sources-active-panel")?.focus({ preventScroll: true });
        }
      }
    };
  };

  const activeTriagePool = $derived(
    activePanel === "one_time"
      ? sortedOneTimeSources
      : activePanel === "pasted"
        ? sortedPastedSources
        : sortedPermanentSources,
  );
  const includeDefaultInChipCounts = $derived(activePanel === "permanent");

  function countForStatusChip(chip: SourceStatusFilter): number {
    const matchingCustom = activeTriagePool.filter(
      (source) =>
        matchesSourceSearch(source, sourceSearch) &&
        matchesSourceStatusFilter(
          {
            enabled: sourceEnabled(source),
            lastScannedAt: source.last_scanned_at,
            lastStatus: source.last_status,
          },
          chip,
        ),
    ).length;
    const matchingDefault =
      includeDefaultInChipCounts &&
      defaultSourceMatchesSearch &&
      matchesSourceStatusFilter({ enabled: defaultSourceEnabled }, chip)
        ? 1
        : 0;
    return matchingCustom + matchingDefault;
  }

  const statusChips = $derived<
    Array<{ value: SourceStatusFilter; label: string; count: number }>
  >([
    { value: "all", label: "All", count: countForStatusChip("all") },
    { value: "active", label: "Active", count: countForStatusChip("active") },
    {
      value: "needs_attention",
      label: "Needs attention",
      count: countForStatusChip("needs_attention"),
    },
    { value: "paused", label: "Paused", count: countForStatusChip("paused") },
  ]);

  const triageStatusMessage = $derived.by(() => {
    if (activePanel === "import") return "";
    if (activePanel === "permanent") {
      return formatSourceFilterStatus({
        matchedCount:
          filteredPermanentSources.length + (showDefaultSource ? 1 : 0),
        totalCount: permanentSources.length + 1,
        panelNoun: "permanent source",
        hasActiveFilter: hasActiveSourceFilter,
      });
    }
    if (activePanel === "one_time") {
      return formatSourceFilterStatus({
        matchedCount: filteredOneTimeSources.length,
        totalCount: oneTimeSources.length,
        panelNoun: "one-time import",
        hasActiveFilter: hasActiveSourceFilter,
      });
    }
    return formatSourceFilterStatus({
      matchedCount: filteredPastedSources.length,
      totalCount: pastedSources.length,
      panelNoun: "pasted list",
      hasActiveFilter: hasActiveSourceFilter,
    });
  });

  function updateSourceSearch(nextValue: string, immediate = false) {
    filterStatusImmediate = immediate;
    sourceSearch = nextValue;
  }

  async function clearSourceSearch() {
    updateSourceSearch("", true);
    await tick();
    if (typeof document !== "undefined") {
      document
        .getElementById("sources-search-input")
        ?.focus({ preventScroll: true });
    }
  }

  function selectStatusFilter(nextFilter: SourceStatusFilter) {
    filterStatusImmediate = true;
    statusFilter = nextFilter;
  }

  async function clearSourceFilters() {
    filterStatusImmediate = true;
    sourceSearch = "";
    statusFilter = "all";
    await tick();
    if (typeof document !== "undefined") {
      document
        .getElementById("sources-search-input")
        ?.focus({ preventScroll: true });
    }
  }

  function formatOpmlSummary(
    opml: NonNullable<NonNullable<FormState>["opmlImport"]>,
    separator: ", " | " · ",
  ): string {
    const reactivated = opml.reactivated ?? 0;
    const importedPaused = opml.importedPaused ?? 0;
    const parts = [
      importedPaused > 0
        ? `${opml.imported} added (${importedPaused} paused)`
        : `${opml.imported} added`,
    ];
    if (reactivated > 0) {
      parts.push(`${reactivated} reactivated`);
    }
    parts.push(
      `${opml.duplicates} duplicate${opml.duplicates === 1 ? "" : "s"}`,
      `${opml.skipped} skipped`,
    );
    return parts.join(separator);
  }

  function countNonEmptyLines(text: string): number {
    return text
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean).length;
  }

  function formatPastedPreviewSummary(
    preview: NonNullable<NonNullable<FormState>["pastedSourcePreview"]>,
  ): string {
    const bookLabel = preview.matched === 1 ? "book" : "books";
    if (preview.skipped > 0) {
      return `Matched ${preview.matched} ${bookLabel} from ${preview.totalLines} line${preview.totalLines === 1 ? "" : "s"} · ${preview.skipped} skipped`;
    }
    return `Matched ${preview.matched} ${bookLabel} from ${preview.totalLines} line${preview.totalLines === 1 ? "" : "s"}`;
  }

  function formatPastedImportSummary(
    imp: NonNullable<NonNullable<FormState>["pastedSourceImport"]>,
  ): string {
    const base = `Imported ${imp.imported} book${imp.imported === 1 ? "" : "s"} from ${imp.name}`;
    const skipped = imp.skipped ?? 0;
    return skipped > 0
      ? `${base} · ${skipped} ${skipped === 1 ? "line" : "lines"} skipped`
      : base;
  }

  function formatPastedAppendSummary(
    app: NonNullable<NonNullable<FormState>["pastedSourceAppend"]>,
  ): string {
    const parts = [
      app.added > 0
        ? `Added ${app.added} book${app.added === 1 ? "" : "s"}`
        : "No new books added",
    ];
    if (app.duplicates > 0) {
      parts.push(
        `${app.duplicates} duplicate${app.duplicates === 1 ? "" : "s"}`,
      );
    }
    if (app.skipped > 0) {
      parts.push(`${app.skipped} skipped`);
    }
    return parts.join(" · ");
  }

  const pasteLineCount = $derived(countNonEmptyLines(pasteText));

  const panelTabs = $derived([
    {
      value: "import" as const,
      label: "Import",
    },
    {
      value: "permanent" as const,
      label: "Permanent",
    },
    {
      value: "one_time" as const,
      label: "One-time",
    },
    {
      value: "pasted" as const,
      label: "Pasted lists",
    },
  ]);

  const importModes: Array<{ value: ImportMode; label: string }> = [
    { value: "paste", label: "Paste list" },
    { value: "ratings", label: "From ratings" },
    { value: "check", label: "Check a book" },
    { value: "url", label: "Web URL" },
    { value: "opml", label: "OPML" },
  ];
  const visibleImportModes = $derived(
    profile.community_ratings_enabled === false && importMode !== "ratings"
      ? importModes.filter((mode) => mode.value !== "ratings")
      : importModes,
  );

  $effect(() => {
    const targetId =
      formState?.editSource?.id ??
      formState?.sourcePreview?.id ??
      formState?.zeroMatchConfirm?.id ??
      formState?.editZeroMatchConfirm?.id ??
      formState?.pastedSourceAppend?.id ??
      formState?.pastedSourceAppendErrorId ??
      formState?.pastedSourcePreview?.sourceId ??
      formState?.pastedSourcePreviewSourceId;
    if (targetId != null) {
      const target = sources.find((s) => s.id === targetId);
      if (target) {
        if (target.kind === "pasted") activePanel = "pasted";
        else if (target.lifecycle === "one_time") activePanel = "one_time";
        else activePanel = "permanent";
      }
      if (
        formState?.pastedSourceAppend &&
        formState.pastedSourceAppend.id === targetId &&
        formState.pastedSourceAppend.added > 0
      ) {
        untrack(() => {
          if (targetId in sourceAppendDrafts) {
            const nextDrafts = { ...sourceAppendDrafts };
            delete nextDrafts[targetId];
            sourceAppendDrafts = nextDrafts;
          }
        });
      }
    } else if (formState?.sourceZeroMatchConfirm) {
      activePanel = "import";
      importMode = "url";
    } else if (formState?.opmlImport) {
      activePanel = "import";
      importMode = "opml";
    } else if (formState?.ratingPicks || formState?.ratingListImport || formState?.ratingPicksError) {
      activePanel = "import";
      importMode = "ratings";
      if (formState.ratingPicks) {
        const picks = formState.ratingPicks;
        ratingPicks = picks;
        selectedRatingBooks = untrack(() =>
          selectedRatingBooks.filter((key) => picks.some((book) => book.key === key)),
        );
      } else if (formState.ratingListImport) {
        ratingPicks = null;
        selectedRatingBooks = [];
        ratingListName = "";
      }
    } else if (formState?.bookSearch) {
      activePanel = "import";
      importMode = "check";
      bookSearchQuery = formState.bookSearch.query;
      bookSearchResults = formState.bookSearch.results;
      bookSearchAttempted = true;
      bookSearchValidationError = "";
    } else if (formState?.bookCheck) {
      activePanel = "import";
      importMode = "check";
      activeBookCheck = formState.bookCheck;
      const checkedCandidateId = formState.bookCheck.candidate_id;
      if (checkedCandidateId > 0) {
        const currentLocal = untrack(() => localCandidateStatusOverrides);
        if (checkedCandidateId in currentLocal) {
          const nextLocal = { ...currentLocal };
          delete nextLocal[checkedCandidateId];
          localCandidateStatusOverrides = nextLocal;
        }
        const currentResults = untrack(() => bookSearchResults);
        const currentSelectedKey = untrack(() => selectedMatchKey);
        const backfilled = backfillBookSearchResults(
          currentResults,
          formState.bookCheck,
          currentSelectedKey,
        );
        if (backfilled !== currentResults) {
          bookSearchResults = backfilled;
        }
      }
    } else if (formState?.pastedSourcePreview) {
      if (formState.pastedSourcePreview.sourceId == null) {
        activePanel = "import";
        importMode = "paste";
      } else {
        activePanel = "pasted";
      }
    } else if (formState?.pastedSourceImport) {
      if ((formState.pastedSourceImport.skipped ?? 0) === 0) {
        pasteName = "";
        pasteText = "";
      }
    }
  });

  function sourceHost(url: string) {
    try {
      return new URL(url).hostname.replace(/^www\./, "");
    } catch {
      return url;
    }
  }

  function formatSourceScan(source: PageSource) {
    return formatSourceScanStatus(source.last_scanned_at, source.last_status, {
      scanning: isSourceScanning(source),
    });
  }

  function sourceCardScanTone(source: PageSource) {
    return sourceScanTone(source.last_scanned_at, source.last_status, {
      scanning: isSourceScanning(source),
    });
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

  function setSourceEditOpen(id: number, isOpen: boolean) {
    if (openSourceEditIds.has(id) === isOpen) return;
    const next = new Set(openSourceEditIds);
    if (isOpen) next.add(id);
    else next.delete(id);
    openSourceEditIds = next;
  }

  function setSourceAppendOpen(id: number, isOpen: boolean) {
    if (openSourceAppendIds.has(id) === isOpen) return;
    const next = new Set(openSourceAppendIds);
    if (isOpen) next.add(id);
    else next.delete(id);
    openSourceAppendIds = next;
  }

  function sourceAppendDraftValue(sourceId: number): string {
    return sourceAppendDrafts[sourceId] ?? "";
  }

  function updateSourceAppendDraft(sourceId: number, value: string) {
    sourceAppendDrafts = {
      ...sourceAppendDrafts,
      [sourceId]: value,
    };
  }

  function sourceEditDraftValue(
    source: { id: number; label: string; url: string },
    field: "label" | "url",
  ) {
    const draft = sourceEditDrafts[source.id];
    if (draft) return draft[field];
    if (formState?.editSource?.id === source.id)
      return formState.editSource[field];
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
      isPending,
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
        onSourceEditSuccess(responseData, sourceId);
      },
    });
  }

  function formatSourcePreviewSummary(
    preview: NonNullable<NonNullable<FormState>["sourcePreview"]>,
  ): string {
    const untaggedCount = preview.untaggedCount ?? 0;
    const hasInclude = preview.includeGenres.trim().length > 0;
    if (hasInclude && untaggedCount > 0 && preview.rawCount > 0) {
      return preview.count === 0
        ? `0 of ${preview.rawCount} matched directly; ${untaggedCount} untagged queued for verification.`
        : `${preview.count} of ${preview.rawCount} matched (${untaggedCount} untagged queued).`;
    }
    return preview.count === 0
      ? `0 of ${preview.rawCount} matched.`
      : `${preview.count} of ${preview.rawCount} matched.`;
  }

  function setSourceFilterOpen(id: number, isOpen: boolean) {
    if (openSourceFilterIds.has(id) === isOpen) return;
    const next = new Set(openSourceFilterIds);
    if (isOpen) next.add(id);
    else next.delete(id);
    openSourceFilterIds = next;
  }

  function sourceFilterDraftValue(
    source: PageSource,
    field: "includeGenres" | "excludeGenres",
  ): string {
    const draft = sourceFilterDrafts[source.id];
    if (draft) return draft[field];
    if (formState?.sourcePreview?.id === source.id) {
      return formState.sourcePreview[field];
    }
    if (formState?.zeroMatchConfirm?.id === source.id) {
      return formState.zeroMatchConfirm[field];
    }
    return field === "includeGenres"
      ? source.filters.include_genres.join(", ")
      : source.filters.exclude_genres.join(", ");
  }

  function updateSourceFilterDraft(
    source: PageSource,
    field: "includeGenres" | "excludeGenres",
    value: string,
  ) {
    const existing = sourceFilterDrafts[source.id] ?? {
      includeGenres: sourceFilterDraftValue(source, "includeGenres"),
      excludeGenres: sourceFilterDraftValue(source, "excludeGenres"),
    };
    sourceFilterDrafts = {
      ...sourceFilterDrafts,
      [source.id]: { ...existing, [field]: value },
    };
  }

  function trackSourceFilterDraft(source: PageSource): OptimisticFactory {
    return (formData, context) => {
      const includeGenres = String(formData.get("includeGenres") ?? "");
      const excludeGenres = String(formData.get("excludeGenres") ?? "");
      const submitterIntent =
        context?.submitter?.getAttribute("name") === "intent"
          ? context.submitter.getAttribute("value")
          : null;
      const intent = String(formData.get("intent") ?? submitterIntent ?? "save");
      setSourceFilterOpen(source.id, true);
      sourceFilterDrafts = {
        ...sourceFilterDrafts,
        [source.id]: { includeGenres, excludeGenres },
      };
      return {
        commit: (result) => {
          const responseData =
            result &&
            typeof result === "object" &&
            "type" in result &&
            result.type === "success"
              ? ((result as { data?: FormState }).data ?? null)
              : null;
          if (
            intent === "save" &&
            responseData?.sourcePreview?.id !== source.id &&
            responseData?.zeroMatchConfirm?.id !== source.id
          ) {
            const next = { ...sourceFilterDrafts };
            delete next[source.id];
            sourceFilterDrafts = next;
          }
        },
        rollback: () => {
          setSourceFilterOpen(source.id, true);
        },
      };
    };
  }

  async function handleOpmlExportClick(event: MouseEvent) {
    if (
      event.defaultPrevented ||
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey ||
      typeof window === "undefined" ||
      typeof fetch !== "function"
    ) {
      return;
    }
    event.preventDefault();
    if (opmlExporting) return;
    opmlExporting = true;
    opmlExportError = "";
    try {
      const headers: Record<string, string> = {};
      if (data.user?.profile_id) {
        headers["x-bookward-profile"] = data.user.profile_id;
      }
      const response = await fetch("/api/sources/opml", { headers });
      if (!response.ok) {
        let message =
          "Could not export OPML sources. Please try again in a moment.";
        try {
          const payload = (await response.json()) as {
            message?: unknown;
            detail?: unknown;
          };
          if (typeof payload?.message === "string" && payload.message.trim()) {
            message = payload.message.trim();
          } else if (
            typeof payload?.detail === "string" &&
            payload.detail.trim()
          ) {
            message = payload.detail.trim();
          }
        } catch {
          // Fall back to default message if response body is not JSON.
        }
        opmlExportError = message;
        announceActionError(message);
        return;
      }
      const xmlBlob = await response.blob();
      const disposition = response.headers.get("content-disposition") ?? "";
      const filenameMatch = /filename="?([^";]+)"?/i.exec(disposition);
      const filename = filenameMatch?.[1]?.trim() || "bookward-sources.opml";
      if (typeof URL.createObjectURL === "function") {
        const objectUrl = URL.createObjectURL(xmlBlob);
        const tempLink = document.createElement("a");
        tempLink.href = objectUrl;
        tempLink.download = filename;
        tempLink.style.display = "none";
        document.body.appendChild(tempLink);
        tempLink.click();
        tempLink.remove();
        window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
      }
    } catch {
      const message =
        "Could not export OPML sources. Please try again in a moment.";
      opmlExportError = message;
      announceActionError(message);
    } finally {
      opmlExporting = false;
    }
  }
  function handleBrowseSourceClick(event: MouseEvent, sourceId: number) {
    if (
      !onBrowseSource ||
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
    onBrowseSource(sourceId);
  }
</script>

{#snippet sourceRow(source: PageSource, index: number)}
  {const sourceHeadingId = $derived(`source-heading-${source.id}`)}
  <article
    aria-labelledby={sourceHeadingId}
    in:fly={{
      y: 8,
      duration: motionDuration(220),
      delay: motionDelay(index % 6, 20),
    }}
    out:fade={{ duration: motionDuration(110) }}
    class="flex min-h-20 min-w-0 flex-wrap items-start gap-3 border-b border-surface-200-800 py-4 last:border-b-0 sm:items-center sm:gap-4"
  >
    <span
      class={`grid size-10 shrink-0 place-items-center ${source.kind === "pasted" ? "preset-tonal-primary" : source.lifecycle === "one_time" ? "preset-tonal-tertiary" : "preset-tonal-secondary"}`}
    >
      {#if source.kind === "pasted"}
        <ClipboardList size={18} />
      {:else}
        <Link2 size={18} />
      {/if}
    </span>
    <div class="min-w-0 flex-1 basis-[8rem]">
      <h3 id={sourceHeadingId} class="text-reflow font-medium text-surface-950-50">
        {source.label}
      </h3>
      {#if source.kind !== "pasted"}
        <p class="url-reflow mt-0.5 text-xs text-surface-700-300" title={source.url}>
          {sourceHost(source.url)}
        </p>
      {/if}
      <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-surface-700-300">
        {#if source.last_scanned_at || source.last_status}
        <span
          class={sourceCardScanTone(source) === "error"
            ? "font-medium text-error-700-300"
            : sourceCardScanTone(source) === "warning"
              ? "font-medium text-warning-700-300"
              : ""}
        >{formatSourceScan(source)}</span>
        {/if}
        {#if source.kind !== "association" && source.kind !== "builtin" && source.kind !== "pasted"}
          {#if source.last_scanned_at || source.last_status}<span aria-hidden="true">·</span>{/if}
          <form
            class="inline-flex"
            method="POST"
            action="?/switchSourceLifecycle"
            aria-labelledby={`source-lifecycle-btn-${source.id} ${sourceHeadingId}`}
            {@attach enhance(setPending(`source-lifecycle-${source.id}`))}
          >
            <ProfileField profileId={data.user?.profile_id} view={activeView} />
            <input type="hidden" name="id" value={source.id} />
            <input
              type="hidden"
              name="lifecycle"
              value={source.lifecycle === "one_time" ? "permanent" : "one_time"}
            />
            <button
              id={`source-lifecycle-btn-${source.id}`}
              class="inline-flex min-h-8 items-center text-left font-medium text-secondary-700-300 underline decoration-secondary-500/40 underline-offset-2 hover:text-secondary-800-200 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              type="submit"
              data-source-lifecycle={source.id}
              aria-disabled={isPending(`source-lifecycle-${source.id}`)}
              aria-busy={isPending(`source-lifecycle-${source.id}`)}
            >
              {source.lifecycle === "one_time"
                ? "Switch to Permanent Feed"
                : "Switch to One-Time Import"}
            </button>
          </form>
        {/if}
      </div>

      {#if source.kind === "pasted" || source.is_custom || (source.kind !== "association" && source.kind !== "builtin")}
        <div class="mt-2 flex flex-col gap-1">
          {#if source.is_custom || source.kind === "pasted"}
            <details
              class="w-full max-w-full"
              open={openSourceEditIds.has(source.id) || formState?.editSource?.id === source.id}
              ontoggle={(event) => {
                const isOpen = (event.currentTarget as HTMLDetailsElement).open;
                setSourceEditOpen(source.id, isOpen);
              }}
            >
              <summary
                id={`edit-source-summary-${source.id}`}
                class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-700-300 hover:text-secondary-800-200"
              >
                Edit
              </summary>
              <form
                class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                method="POST"
                action="?/editSource"
                aria-labelledby={`edit-source-summary-${source.id} ${sourceHeadingId}`}
                {@attach enhance(enhanceSourceEdit(source.id))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="id" value={source.id} />
                <label class="block text-xs font-medium text-surface-800-200">
                  Name<span class="sr-only">{` for ${source.label}`}</span>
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
                {#if source.kind !== "pasted"}
                  <label class="block text-xs font-medium text-surface-800-200">
                    Public URL<span class="sr-only">{` for ${source.label}`}</span>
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
                {/if}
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
                      0 of {formState.editZeroMatchConfirm.rawCount} matched active filters.
                    </p>
                    <button
                      class="btn btn-sm btn-reflow min-h-9 preset-filled-warning-500"
                      type="submit"
                      name="confirmZeroMatch"
                      value="1"
                      aria-disabled={isPending(`edit-source-${source.id}`)}
                      aria-busy={isPending(`edit-source-${source.id}`)}
                    ><TriangleAlert size={14} /> Confirm &amp; save</button>
                  </div>
                {/if}
                <button
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                  type="submit"
                  aria-disabled={isPending(`edit-source-${source.id}`)}
                  aria-busy={isPending(`edit-source-${source.id}`)}
                >{#if isPending(`edit-source-${source.id}`)}<RefreshCw size={14} class="animate-spin" />{:else}<Check size={14} />{/if} Save</button>
              </form>
            </details>
          {/if}
          {#if source.kind === "pasted"}
            {const appendDraft = $derived(sourceAppendDraftValue(source.id))}
            {const appendLineCount = $derived(countNonEmptyLines(appendDraft))}
            {const appendPreview = $derived(formState?.pastedSourcePreview?.sourceId === source.id ? formState.pastedSourcePreview : null)}
            {const appendResult = $derived(formState?.pastedSourceAppend?.id === source.id ? formState.pastedSourceAppend : null)}
            <details
              class="w-full max-w-full"
              open={openSourceAppendIds.has(source.id) ||
                appendPreview != null ||
                appendResult != null ||
                formState?.pastedSourcePreviewSourceId === source.id ||
                formState?.pastedSourceAppendErrorId === source.id ||
                undefined}
              ontoggle={(event) => {
                setSourceAppendOpen(
                  source.id,
                  (event.currentTarget as HTMLDetailsElement).open,
                );
              }}
            >
              <summary
                id={`append-source-summary-${source.id}`}
                class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-700-300 hover:text-secondary-800-200"
              >
                Add books
              </summary>
              <form
                class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                method="POST"
                action="?/appendPastedSource"
                aria-labelledby={`append-source-summary-${source.id} ${sourceHeadingId}`}
                {@attach enhance(setPending(`append-pasted-${source.id}`))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="id" value={source.id} />
                <input type="hidden" name="sourceId" value={source.id} />
                <label class="block text-xs font-medium text-surface-800-200">
                  <span class="flex items-center justify-between gap-2">
                    <span>Books to add<span class="sr-only">{` to ${source.label}`}</span></span>
                    {#if appendLineCount > 0}
                      <span class="font-normal text-surface-700-300">
                        {appendLineCount} line{appendLineCount === 1 ? "" : "s"}
                      </span>
                    {/if}
                  </span>
                  <textarea
                    class="textarea mt-1 min-h-28 w-full min-w-0 max-w-full font-mono text-xs leading-relaxed"
                    name="text"
                    value={appendDraft}
                    oninput={(event) =>
                      updateSourceAppendDraft(
                        source.id,
                        (event.currentTarget as HTMLTextAreaElement).value,
                      )}
                    placeholder={"Piranesi (Susanna Clarke)\nUrsula K. Le Guin: The Left Hand of Darkness"}
                    required
                  ></textarea>
                </label>
                <InlineAlert
                  size="sm"
                  message={formState?.error &&
                  (formState?.pastedSourceAppendErrorId === source.id ||
                    formState?.pastedSourcePreviewSourceId === source.id)
                    ? formState.message
                    : ""}
                />
                {#if appendPreview}
                  <div
                    transition:slide={{ duration: motionDuration(180) }}
                    class="space-y-2 text-xs leading-5"
                  >
                    <div
                      class={`border-l-2 p-2.5 ${appendPreview.matched === 0 ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                    >
                      <p
                        id={`append-preview-matched-heading-${source.id}`}
                        class="text-reflow font-medium"
                      >
                        {formatPastedPreviewSummary(appendPreview)}
                      </p>
                      {#if appendPreview.items.length > 0}
                        <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                        <ul
                          tabindex="0"
                          aria-labelledby={`append-preview-matched-heading-${source.id}`}
                          class="focus-ring mt-1.5 max-h-44 space-y-1 overflow-y-auto rounded-sm"
                        >
                          {#each appendPreview.items as item, idx (idx)}
                            <li class="text-reflow">
                              <span class="font-medium">{item.title}</span>{#if item.author}{" — "}{item.author}{/if}
                            </li>
                          {/each}
                        </ul>
                        {#if (appendPreview.truncatedItems ?? 0) > 0}
                          <p class="mt-1 text-surface-700-300">
                            +{appendPreview.truncatedItems} more matched book{appendPreview.truncatedItems === 1 ? "" : "s"}
                          </p>
                        {/if}
                      {/if}
                    </div>
                    {#if appendPreview.skipped > 0}
                      <div
                        class="border-l-2 border-warning-500 preset-tonal-warning p-2.5 text-xs leading-5"
                        role="alert"
                      >
                        <p
                          id={`append-preview-skipped-heading-${source.id}`}
                          class="font-medium"
                        >
                          {appendPreview.skipped} skipped line{appendPreview.skipped === 1 ? "" : "s"}
                        </p>
                        {#if appendPreview.skipReasons.length > 0}
                          <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                          <ul
                            tabindex="0"
                            aria-labelledby={`append-preview-skipped-heading-${source.id}`}
                            class="focus-ring mt-1.5 max-h-36 space-y-1 overflow-y-auto rounded-sm"
                          >
                            {#each appendPreview.skipReasons as item, idx (idx)}
                              <li class="text-reflow">
                                <span class="font-medium">Line {item.line}:</span>{" "}
                                {#if item.text}<span class="font-mono">{item.text}</span>{" — "}{/if}{item.reason}
                              </li>
                            {/each}
                          </ul>
                        {/if}
                      </div>
                    {/if}
                  </div>
                {/if}
                {#if appendResult}
                  <div
                    transition:slide={{ duration: motionDuration(180) }}
                    class={`border-l-2 p-2.5 text-xs leading-5 ${appendResult.skipped > 0 ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                  >
                    <p class="text-reflow font-medium">
                      {formatPastedAppendSummary(appendResult)}
                    </p>
                    {#if appendResult.skipReasons.length > 0}
                      <ul class="mt-1.5 space-y-1">
                        {#each appendResult.skipReasons as item, idx (idx)}
                          <li class="text-reflow">
                            <span class="font-medium">Line {item.line}:</span>{" "}
                            {#if item.text}<span class="font-mono">{item.text}</span>{" — "}{/if}{item.reason}
                          </li>
                        {/each}
                      </ul>
                    {/if}
                  </div>
                {/if}
                <div class="flex flex-wrap items-center gap-2">
                  <button
                    class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                    type="submit"
                    formaction="?/previewPasteSource"
                    aria-disabled={isPending(`append-pasted-${source.id}`) || isPending(`append-pasted-${source.id}-preview`)}
                    aria-busy={isPending(`append-pasted-${source.id}-preview`)}
                  >{#if isPending(`append-pasted-${source.id}-preview`)}<RefreshCw size={14} class="animate-spin" />{:else}<Search size={14} />{/if} Preview books</button>
                  <button
                    class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                    type="submit"
                    aria-disabled={isPending(`append-pasted-${source.id}`) || isPending(`append-pasted-${source.id}-preview`)}
                    aria-busy={isPending(`append-pasted-${source.id}`)}
                  >{#if isPending(`append-pasted-${source.id}`)}<RefreshCw size={14} class="animate-spin" />{:else}<Plus size={14} />{/if} Add books</button>
                </div>
              </form>
            </details>
          {/if}
          {#if source.kind !== "association" && source.kind !== "builtin"}
            <details
              class="w-full max-w-full"
              open={openSourceFilterIds.has(source.id) || formState?.sourcePreview?.id === source.id || formState?.zeroMatchConfirm?.id === source.id || undefined}
              ontoggle={(event) =>
                setSourceFilterOpen(
                  source.id,
                  (event.currentTarget as HTMLDetailsElement).open,
                )}
            >
              <summary
                id={`source-filters-summary-${source.id}`}
                class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-700-300 hover:text-secondary-800-200"
              >
                Filters{source.filters.include_genres.length || source.filters.exclude_genres.length
                  ? ` · ${source.filters.include_genres.length + source.filters.exclude_genres.length}`
                  : ""}
              </summary>
              <form
                class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                method="POST"
                action="?/configureSourceFilters"
                aria-labelledby={`source-filters-summary-${source.id} ${sourceHeadingId}`}
                {@attach enhance(setPending(`source-filters-${source.id}`, trackSourceFilterDraft(source)))}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="id" value={source.id} />
                {#if source.kind !== "pasted"}
                  <input type="hidden" name="url" value={source.url} />
                  <input type="hidden" name="currentUrl" value={source.url} />
                {/if}
                <input type="hidden" name="lifecycle" value={source.lifecycle} />
                <div class="grid gap-3 sm:grid-cols-2">
                  <label class="block text-xs font-medium text-surface-800-200">
                    Include genres<span class="sr-only">{` for ${source.label}`}</span>
                    <input
                      class="input mt-1 w-full min-w-0 max-w-full text-sm"
                      name="includeGenres"
                      value={sourceFilterDraftValue(source, "includeGenres")}
                      oninput={(event) =>
                        updateSourceFilterDraft(
                          source,
                          "includeGenres",
                          (event.currentTarget as HTMLInputElement).value,
                        )}
                      placeholder="science fiction, fantasy"
                    />
                  </label>
                  <label class="block text-xs font-medium text-surface-800-200">
                    Exclude genres<span class="sr-only">{` for ${source.label}`}</span>
                    <input
                      class="input mt-1 w-full min-w-0 max-w-full text-sm"
                      name="excludeGenres"
                      value={sourceFilterDraftValue(source, "excludeGenres")}
                      oninput={(event) =>
                        updateSourceFilterDraft(
                          source,
                          "excludeGenres",
                          (event.currentTarget as HTMLInputElement).value,
                        )}
                      placeholder="romance, cookbook"
                    />
                  </label>
                </div>
                {#if formState?.sourcePreview?.id === source.id}
                  <div
                    transition:slide={{ duration: motionDuration(180) }}
                    class={`border-l-2 p-2.5 text-xs leading-5 ${formState.sourcePreview.count === 0 && !(formState.sourcePreview.includeGenres.trim().length > 0 && (formState.sourcePreview.untaggedCount ?? 0) > 0) ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                  >
                    <p class="text-reflow font-medium">
                      {formatSourcePreviewSummary(formState.sourcePreview)}
                    </p>
                    {#if (formState.sourcePreview.sample?.length ?? 0) > 0}
                      <ul class="mt-1.5 space-y-1">
                        {#each (formState.sourcePreview.sample ?? []).slice(0, 5) as item, idx (idx)}
                          <li class="text-reflow">
                            <span class="font-medium">{item.title}</span>{#if item.author}{" — "}{item.author}{/if}
                          </li>
                        {/each}
                      </ul>
                    {/if}
                  </div>
                {/if}
                {#if formState?.zeroMatchConfirm?.id === source.id}
                  <div
                    transition:slide={{ duration: motionDuration(180) }}
                    class="space-y-2 border-l-2 border-warning-500 preset-tonal-warning p-3 text-xs leading-5"
                    role="alert"
                  >
                    <p class="font-medium">
                      0 of {formState.zeroMatchConfirm.rawCount} matched these filters.
                    </p>
                    <button
                      class="btn btn-sm btn-reflow min-h-9 preset-filled-warning-500"
                      type="submit"
                      name="confirmZeroMatch"
                      value="1"
                      aria-disabled={isPending(`source-filters-${source.id}`)}
                      aria-busy={isPending(`source-filters-${source.id}`)}
                    ><TriangleAlert size={14} /> Confirm &amp; save</button>
                  </div>
                {/if}
                <div class="flex flex-wrap items-center gap-2">
                  {#if source.kind !== "pasted"}
                    <button
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                      type="submit"
                      name="intent"
                      value="preview"
                      aria-disabled={isPending(`source-filters-${source.id}`)}
                      aria-busy={isPending(`source-filters-${source.id}`)}
                    ><Search size={14} /> Preview</button>
                  {/if}
                  <button
                    class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                    type="submit"
                    name="intent"
                    value="save"
                    aria-disabled={isPending(`source-filters-${source.id}`)}
                    aria-busy={isPending(`source-filters-${source.id}`)}
                  >{#if isPending(`source-filters-${source.id}`)}<RefreshCw size={14} class="animate-spin" />{:else}<Check size={14} />{/if} Save</button>
                </div>
              </form>
            </details>
          {/if}
        </div>
      {/if}
    </div>
    <div class="ml-auto flex min-w-0 max-w-full flex-wrap items-center gap-2">
      {#if sourceEnabled(source)}
        <a
          href={`/?source=${source.id}`}
          data-browse-source={source.id}
          class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
          onclick={(event) => handleBrowseSourceClick(event, source.id)}
        >
          <Compass size={15} aria-hidden="true" />
          <span>Browse in Discover<span class="sr-only">{` for ${source.label}`}</span></span>
        </a>
      {/if}
      {#if source.kind === "web" && sourceEnabled(source)}
        <form
          method="POST"
          action="?/refreshSource"
          aria-labelledby={`refresh-source-btn-${source.id}`}
          {@attach enhance(setPending(`refresh-source-${source.id}`))}
        >
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <input type="hidden" name="id" value={source.id} />
          <button
            id={`refresh-source-btn-${source.id}`}
            type="submit"
            class="btn btn-icon btn-sm min-h-10 min-w-10 preset-tonal-secondary"
            aria-label={`Refresh ${source.label}`}
            title={`Refresh ${source.label}`}
            aria-disabled={isPending(`refresh-source-${source.id}`) || isSourceScanning(source)}
            aria-busy={isPending(`refresh-source-${source.id}`) || isSourceScanning(source)}
          >
            <RefreshCw
              size={15}
              class={isPending(`refresh-source-${source.id}`) || isSourceScanning(source) ? "animate-spin" : ""}
            />
          </button>
        </form>
      {/if}
      <form
        class="shrink-0"
        method="POST"
        action="?/toggleSource"
        aria-labelledby={`toggle-source-switch-${source.id}`}
        {@attach enhance(setPending(`toggle-source-${source.id}`, optimisticSourceToggle))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <input type="hidden" name="id" value={source.id} />
        <SwitchControl
          id={`toggle-source-switch-${source.id}`}
          type="submit"
          checked={sourceEnabled(source)}
          ariaLabel={`Toggle ${source.label}`}
          busy={isPending(`toggle-source-${source.id}`)}
        />
      </form>
    </div>
  </article>
{/snippet}

{#snippet defaultSourceRow()}
  <article aria-labelledby="source-heading-default" class="flex min-h-20 flex-wrap items-center gap-4 border-b border-surface-200-800 py-4 last:border-b-0">
    <span class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary">
      <Sparkles size={18} />
    </span>
    <div class="min-w-0 flex-1 basis-[8rem]">
      <h3 id="source-heading-default" class="text-reflow font-medium text-surface-950-50">
        Bookward demo books
      </h3>
      <span class="mt-0.5 block text-xs text-surface-700-300">Bundled sample</span>
    </div>
    <div class="ml-auto flex min-w-0 max-w-full flex-wrap items-center gap-2">
      {#if defaultSourceEnabled && profile.default_source_id != null}
        {const defaultSourceId = $derived(profile.default_source_id)}
        <a
          href={`/?source=${defaultSourceId}`}
          data-browse-source={defaultSourceId}
          class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
          onclick={(event) => handleBrowseSourceClick(event, defaultSourceId)}
        >
          <Compass size={15} aria-hidden="true" />
          <span>Browse in Discover<span class="sr-only"> for Bookward demo books</span></span>
        </a>
      {/if}
      <form
        class="shrink-0"
        method="POST"
        action="?/toggleDefault"
        aria-labelledby="toggle-default-source-switch"
        {@attach enhance(setPending("toggle-default", () => optimisticDefaultToggle()))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <SwitchControl
          id="toggle-default-source-switch"
          type="submit"
          checked={defaultSourceEnabled}
          ariaLabel="Toggle Bookward demo books"
          busy={isPending("toggle-default")}
        />
      </form>
    </div>
  </article>
{/snippet}

<section class="mb-6 space-y-4" aria-labelledby="sources-view-heading">
  <div class="flex min-w-0 flex-wrap items-end justify-between gap-3">
    <h1
      id="sources-view-heading"
      tabindex="-1"
      data-view-heading
      class="text-reflow text-4xl font-semibold tracking-tight text-surface-950-50 sm:text-5xl"
    >
      Choose your sources.
    </h1>
    <div class="flex min-w-0 flex-wrap items-center gap-2">
      <span class="badge min-h-10 rounded-full preset-tonal-surface px-3 text-xs font-medium">
        {activeSourceCount} active
      </span>
      <form
        method="POST"
        action="?/runSync"
        aria-labelledby="sources-view-heading"
        {@attach enhance(setPending("sync"))}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <button
          type="submit"
          class="btn btn-sm btn-reflow min-h-10 rounded-full preset-tonal-primary"
          disabled={restoreFenced || activeSourceCount === 0}
          aria-disabled={restoreFenced || activeSourceCount === 0 || isPending("sync")}
          aria-busy={isPending("sync")}
        >
          {#if isPending("sync")}
            <RefreshCw size={15} class="animate-spin" />
          {:else}
            <RefreshCw size={15} />
          {/if}
          Refresh all
        </button>
      </form>
    </div>
  </div>
</section>

<StatusRegion
  message={formState?.sourcePreview
    ? formatSourcePreviewSummary(formState.sourcePreview)
    : formState?.pastedSourcePreview
      ? `${formatPastedPreviewSummary(formState.pastedSourcePreview)}.`
      : formState?.pastedSourceImport
        ? `${formatPastedImportSummary(formState.pastedSourceImport)}.`
        : formState?.pastedSourceAppend
          ? `${formatPastedAppendSummary(formState.pastedSourceAppend)}.`
          : formState?.opmlImport
            ? `${formatOpmlSummary(formState.opmlImport, ", ")}.`
            : formState?.bulkSourceToggle || formState?.ratingPicks || formState?.ratingListImport
              ? (formState.message ?? "")
              : ""}
  immediate
  paused={activeView !== "sources"}
/>

<StatusRegion
  message={triageStatusMessage}
  immediate={filterStatusImmediate}
  contextKey={`sources-${activePanel}`}
  paused={activeView !== "sources" || activePanel === "import"}
/>

<SegmentedTabs
  tabs={panelTabs}
  bind:value={activePanel}
  ariaLabel="Sources sections"
  idPrefix="sources-panel-tab"
  panelId="sources-active-panel"
  activeClass="preset-filled-secondary-500"
  inactiveClass="bg-surface-500/10 text-surface-800-200 hover:bg-surface-500/20 hover:text-surface-950-50"
  class="mb-5 grid min-w-0 grid-cols-2 gap-2 sm:flex sm:flex-wrap"
/>

<div
  id="sources-active-panel"
  role="tabpanel"
  aria-labelledby={`sources-panel-tab-${activePanel}`}
  tabindex="0"
  class="min-w-0"
>
  <div class="min-w-0 rounded-container bg-surface-50-950/60 p-4 sm:p-6">
    {#if activePanel !== "import"}
      <div
        role="group"
        aria-label="Search and filter sources"
        class="mb-4 flex min-w-0 flex-col gap-3 border-b border-surface-200-800 pb-4 lg:flex-row lg:items-center lg:justify-between"
      >
        <div class="relative flex min-w-0 flex-1 items-center gap-1.5">
          <label for="sources-search-input" class="sr-only">Search sources</label>
          <Search
            size={16}
            aria-hidden="true"
            class="pointer-events-none absolute left-3 text-surface-700-300"
          />
          <input
            id="sources-search-input"
            type="search"
            value={sourceSearch}
            oninput={(event) => updateSourceSearch(event.currentTarget.value)}
            class="input min-h-11 w-full min-w-0 max-w-full pl-9 text-sm"
            aria-label="Search sources"
            placeholder="Search sources by name or URL"
          />
          {#if sourceSearch}
            <button
              type="button"
              class="btn btn-icon btn-sm min-h-9 min-w-9 shrink-0 preset-tonal-surface"
              aria-label="Clear source search"
              onclick={() => void clearSourceSearch()}
            >
              <X size={15} />
            </button>
          {/if}
        </div>

        <div
          class="flex min-w-0 flex-wrap items-center gap-1.5"
          role="group"
          aria-label="Filter sources by status"
        >
          {#each statusChips as chip (chip.value)}
            <button
              type="button"
              class={`btn btn-sm btn-reflow min-h-9 rounded-full ${statusFilter === chip.value ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
              aria-pressed={statusFilter === chip.value}
              onclick={() => selectStatusFilter(chip.value)}
            >
              <span>{chip.label}</span>
              <span
                class={`rounded-full px-1.5 py-0.5 text-xs leading-none tabular-nums ${statusFilter === chip.value ? "preset-tonal-primary" : "border border-surface-300-700/60"}`}
              >{chip.count}</span>
            </button>
          {/each}
        </div>
      </div>
    {/if}
    {#key activePanel}
      <div
        in:fly={{ y: 10, duration: motionDuration(240) }}
        out:fade={{ duration: motionDuration(110) }}
        class="min-w-0"
      >
      {#if activePanel === "import"}
        <div
          class={`mx-auto transition-[max-width] duration-200 ${importMode === "check" && (bookSearchResults.length > 0 || activeBookCheck) ? "max-w-5xl" : "max-w-2xl"}`}
        >
<SegmentedTabs
            tabs={visibleImportModes}
            bind:value={importMode}
            ariaLabel="Import method"
            idPrefix="import-mode-tab"
            panelId="import-mode-panel"
            variant="underline"
            activeClass="text-primary-700-300"
            inactiveClass="text-surface-700-300 hover:text-surface-950-50"
            class="mb-6 flex min-w-0 flex-wrap gap-x-1 border-b border-surface-200-800"
          />

          <div
            id="import-mode-panel"
            role="tabpanel"
            aria-labelledby={`import-mode-tab-${importMode}`}
            tabindex="0"
          >
            {#key importMode}
              <div
                in:fly={{ x: 10, duration: motionDuration(200) }}
                out:fade={{ duration: motionDuration(90) }}
              >
                {#if importMode === "paste"}
                  <section aria-labelledby="sources-paste-heading">
                    <h2 id="sources-paste-heading" class="sr-only">Paste list</h2>
                    <form
                      class="space-y-4"
                      method="POST"
                      action="?/pasteSource"
                      aria-labelledby="sources-paste-heading"
                      {@attach enhance(setPending("paste-source"))}
                    >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <label class="block text-sm font-medium text-surface-800-200">
                      List name
                      <input
                        class="input mt-1.5 w-full min-w-0 max-w-full"
                        name="name"
                        bind:value={pasteName}
                        maxlength={100}
                        placeholder="e.g. NYT Notable Books 2026"
                      />
                    </label>
                    <label class="block text-sm font-medium text-surface-800-200">
                      <span class="flex items-center justify-between gap-2">
                        <span>Books</span>
                        {#if pasteLineCount > 0}
                          <span
                            transition:fade={{ duration: motionDuration(140) }}
                            class="text-xs font-normal text-surface-700-300"
                          >{pasteLineCount} line{pasteLineCount === 1 ? "" : "s"}</span>
                        {/if}
                      </span>
                      <textarea
                        bind:this={pasteTextareaEl}
                        class="textarea mt-1.5 min-h-48 w-full min-w-0 max-w-full font-mono text-sm leading-relaxed"
                        name="text"
                        bind:value={pasteText}
                        placeholder={"James — Percival Everett\nMartyr! by Kaveh Akbar\nPiranesi (Susanna Clarke)\nUrsula K. Le Guin: The Left Hand of Darkness"}
                        required
                      ></textarea>
                    </label>
                    {#if formState?.pastedSourcePreview && formState.pastedSourcePreview.sourceId == null}
                      {const pastePreview = $derived(formState.pastedSourcePreview)}
                      <div
                        transition:slide={{ duration: motionDuration(180) }}
                        class="space-y-3 text-xs leading-5"
                      >
                        <div
                          class={`border-l-2 p-3 ${pastePreview.matched === 0 ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                        >
                          <p
                            id="paste-preview-matched-heading"
                            class="text-reflow font-medium"
                          >
                            {formatPastedPreviewSummary(pastePreview)}
                          </p>
                          {#if pastePreview.items.length > 0}
                            <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                            <ul
                              tabindex="0"
                              aria-labelledby="paste-preview-matched-heading"
                              class="focus-ring mt-2 max-h-56 space-y-1 overflow-y-auto rounded-sm"
                            >
                              {#each pastePreview.items as item, idx (idx)}
                                <li class="text-reflow">
                                  <span class="font-medium">{item.title}</span>{#if item.author}{" — "}{item.author}{/if}
                                </li>
                              {/each}
                            </ul>
                            {#if (pastePreview.truncatedItems ?? 0) > 0}
                              <p class="mt-1.5 text-surface-700-300">
                                +{pastePreview.truncatedItems} more matched book{pastePreview.truncatedItems === 1 ? "" : "s"}
                              </p>
                            {/if}
                          {/if}
                        </div>
                        {#if pastePreview.skipped > 0}
                          <div
                            class="border-l-2 border-warning-500 preset-tonal-warning p-3 text-xs leading-5"
                            role="alert"
                          >
                            <p
                              id="paste-preview-skipped-heading"
                              class="font-medium"
                            >
                              {pastePreview.skipped} skipped line{pastePreview.skipped === 1 ? "" : "s"}
                            </p>
                            {#if pastePreview.skipReasons.length > 0}
                              <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
                              <ul
                                tabindex="0"
                                aria-labelledby="paste-preview-skipped-heading"
                                class="focus-ring mt-2 max-h-48 space-y-1 overflow-y-auto rounded-sm"
                              >
                                {#each pastePreview.skipReasons as item, idx (idx)}
                                  <li class="text-reflow">
                                    <span class="font-medium">Line {item.line}:</span>{" "}
                                    {#if item.text}<span class="font-mono">{item.text}</span>{" — "}{/if}{item.reason}
                                  </li>
                                {/each}
                              </ul>
                            {/if}
                            {#if pastePreview.truncatedSkips}
                              <p class="mt-1.5 text-surface-700-300">
                                Showing the first {pastePreview.skipReasons.length} skipped lines.
                              </p>
                            {/if}
                          </div>
                        {/if}
                      </div>
                    {/if}
                    {#if formState?.pastedSourceImport}
                      {const pasteImport = $derived(formState.pastedSourceImport)}
                      <div
                        transition:slide={{ duration: motionDuration(180) }}
                        class={`space-y-2 border-l-2 p-3 text-xs leading-5 ${(pasteImport.skipped ?? 0) > 0 ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                      >
                        <div class="flex flex-wrap items-center justify-between gap-2 font-medium">
                          <span class="text-reflow">
                            {formatPastedImportSummary(pasteImport)}.
                          </span>
                          <button
                            type="button"
                            class="underline underline-offset-2"
                            onclick={() => (activePanel = "pasted")}
                          >View pasted lists</button>
                        </div>
                        {#if (pasteImport.skipReasons?.length ?? 0) > 0}
                          <details class="border-t border-warning-500/25 pt-2">
                            <summary class="min-h-8 cursor-pointer py-1.5 font-medium select-none">
                              Skipped lines ({pasteImport.skipped ?? pasteImport.skipReasons?.length ?? 0})
                            </summary>
                            <ul class="mt-2 list-disc space-y-1 pl-4">
                              {#each pasteImport.skipReasons ?? [] as item, idx (idx)}
                                <li class="text-reflow">
                                  <span class="font-medium">Line {item.line}:</span>{" "}
                                  {#if item.text}<span class="font-mono">{item.text}</span>{" — "}{/if}{item.reason}
                                </li>
                              {/each}
                            </ul>
                            {#if (pasteImport.skipped ?? 0) > (pasteImport.skipReasons?.length ?? 0)}
                              <p class="mt-1.5 opacity-80">
                                Showing the first {pasteImport.skipReasons?.length ?? 0} skipped lines.
                              </p>
                            {/if}
                          </details>
                        {/if}
                      </div>
                    {/if}
                    <div class="flex flex-wrap items-center gap-2">
                      <button
                        class="btn btn-reflow min-h-11 flex-1 preset-tonal-secondary"
                        type="submit"
                        formaction="?/previewPasteSource"
                        aria-disabled={isPending("paste-source") || isPending("paste-source-preview")}
                        aria-busy={isPending("paste-source-preview")}
                      >
                        {#if isPending("paste-source-preview")}
                          <RefreshCw size={16} class="animate-spin" />
                        {:else}
                          <Search size={16} />
                        {/if}
                        Preview books
                      </button>
                      <button
                        class="btn btn-reflow min-h-11 flex-1 preset-filled-primary-500"
                        type="submit"
                        aria-disabled={isPending("paste-source") || isPending("paste-source-preview")}
                        aria-busy={isPending("paste-source")}
                      >
                        {#if isPending("paste-source")}
                          <RefreshCw size={16} class="animate-spin" />
                        {:else}
                          <ClipboardList size={16} />
                        {/if}
                        Import list
                      </button>
                    </div>
                  </form>
                  </section>
                {:else if importMode === "ratings" && profile.community_ratings_enabled === false}
                  <InlineAlert message="Community ratings are disabled for this installation." />
                {:else if importMode === "ratings"}
                  <section aria-labelledby="sources-ratings-heading" class="space-y-4 text-sm">
                    <div class="space-y-1.5">
                      <h2 id="sources-ratings-heading" class="text-base font-semibold">
                        Find books like your favorites
                      </h2>
                      <p class="text-reflow text-surface-700-300">
                        Find older titles using books you rated at least 3½ stars.
                        This preview runs on your server.
                      </p>
                    </div>
                    <form method="POST" action="?/previewRatingPicks" {@attach enhance(setPending("ratings-preview"))}>
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <button
                        type="submit"
                        class="btn btn-reflow min-h-11 {ratingPicks?.length ? 'preset-tonal-secondary' : 'preset-filled-primary-500'}"
                        disabled={ratingPicksBusy}
                        aria-busy={isPending("ratings-preview")}
                      >
                        {#if ratingPicks}
                          <RefreshCw size={16} />
                          Refresh suggestions
                        {:else}
                          <Sparkles size={16} />
                          Preview suggestions
                        {/if}
                      </button>
                    </form>
                    {#if formState?.ratingPicksError}
                      <InlineAlert message={formState.message} />
                    {:else if formState?.ratingListImport}
                      <div class="flex flex-wrap items-center justify-between gap-2 border-l-2 border-success-500 p-3 preset-tonal-success">
                        <span class="text-reflow">{formState.message}</span>
                        <button
                          type="button"
                          class="min-h-10 underline underline-offset-2"
                          onclick={() => (activePanel = "pasted")}
                        >View pasted lists</button>
                      </div>
                    {/if}
                    {#if ratingPicks?.length}
                      {const selectionSummary = $derived(`${selectedRatingBooks.length} of ${ratingPicks.length} selected`)}
                      <StatusRegion message={selectionSummary} paused={activeView !== "sources"} />
                      <form
                        class="space-y-4"
                        method="POST"
                        action="?/pasteSource"
                        aria-label="Import suggestions"
                        {@attach enhance(setPending("paste-source"))}
                      >
                        <ProfileField profileId={data.user?.profile_id} view={activeView} />
                        <input type="hidden" name="fromRatings" value="1" />
                        <fieldset class="min-w-0" disabled={ratingPicksBusy} aria-describedby="rating-warning-coverage">
                          <legend class="sr-only">Choose books to import</legend>
                          <p class="text-reflow text-xs text-surface-700-300" id="rating-warning-coverage">
                            Content warnings here can only check titles and available tags.
                          </p>
                          <div class="flex flex-wrap items-center gap-x-3">
                            <span class="font-medium tabular-nums">{selectionSummary}</span>
                            <button
                              type="button"
                              class="ms-auto min-h-11 underline underline-offset-2"
                              onclick={() => (selectedRatingBooks = selectedRatingBooks.length
                                ? []
                                : (ratingPicks ?? []).map((book) => book.key))}
                            >{selectedRatingBooks.length ? "Clear selection" : "Select all"}</button>
                            <button
                              type="button"
                              class="min-h-11 font-medium text-primary-700-300 underline underline-offset-2"
                              aria-controls="rating-list-name"
                              onclick={() => ratingListNameEl?.focus()}
                            >Go to import</button>
                          </div>
                          <ul class="divide-y divide-surface-200-800 border-y border-surface-200-800">
                            {#each ratingPicks as book (book.key)}
                              <li>
                                <label class="flex min-h-11 cursor-pointer items-start gap-3 py-3">
                                  <input
                                    type="checkbox"
                                    class="checkbox focus-ring size-6 shrink-0"
                                    name="ratingBook"
                                    value={book.key}
                                    bind:group={selectedRatingBooks}
                                  />
                                  <span class="text-reflow min-w-0 space-y-0.5">
                                    <span class="block font-semibold">{book.title}</span>
                                    <span class="block">{book.author}</span>
                                    {#if book.genres.length}
                                      <span class="block text-xs text-surface-700-300">{book.genres.slice(0, 3).join(" · ")}</span>
                                    {/if}
                                    {#if book.reason}
                                      <span class="block text-surface-700-300">{book.reason}</span>
                                    {/if}
                                    {#if book.matched_content_warnings.length}
                                      <span class="block font-medium text-warning-700-300">
                                        Flagged for {book.matched_content_warnings.join(", ")}
                                      </span>
                                    {/if}
                                  </span>
                                </label>
                              </li>
                            {/each}
                          </ul>
                        </fieldset>
                        <label class="block font-medium">
                          List name
                          <input
                            id="rating-list-name"
                            class="input mt-1.5 w-full min-w-0 max-w-full"
                            name="name"
                            maxlength={100}
                            placeholder="From my ratings"
                            bind:this={ratingListNameEl}
                            bind:value={ratingListName}
                            disabled={ratingPicksBusy}
                          />
                        </label>
                        <p class="text-reflow text-xs text-surface-700-300" id="ratings-import-guidance">
                          Selected books go to Pasted lists. Bookward may contact catalog providers
                          to check them before they appear in Discover.
                        </p>
                        <button
                          type="submit"
                          class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                          aria-describedby="ratings-import-guidance"
                          disabled={ratingPicksBusy || selectedRatingBooks.length === 0}
                          aria-busy={isPending("paste-source")}
                        >
                          <BookCheck size={16} />
                          {#if selectedRatingBooks.length}
                            Import {selectedRatingBooks.length} {selectedRatingBooks.length === 1 ? "book" : "books"}
                          {:else}
                            Import selected books
                          {/if}
                        </button>
                      </form>
                    {:else if ratingPicks}
                      <p class="text-reflow">No new matches. Try rating more books you enjoyed.</p>
                    {/if}
                    <p class="text-reflow text-xs text-surface-700-300">
                      Based on
                      <a
                        class="inline-flex min-h-6 items-center font-medium text-primary-700-300 underline underline-offset-2"
                        href="https://github.com/zygmuntz/goodbooks-10k/releases/tag/v1.0"
                        target="_blank"
                        rel="noopener noreferrer"
                      >Goodbooks-10k</a>
                      by Zygmunt Zając, adapted under
                      <a
                        class="inline-flex min-h-6 items-center font-medium text-primary-700-300 underline underline-offset-2"
                        href="https://creativecommons.org/licenses/by-sa/4.0/"
                        target="_blank"
                        rel="noopener noreferrer"
                      >CC BY-SA 4.0</a>.
                    </p>
                  </section>
                {:else if importMode === "check"}
                  <section aria-labelledby="sources-check-book-heading" class="space-y-5">
                    <div class="flex flex-wrap items-center justify-between gap-2">
                      <h2 id="sources-check-book-heading" class="sr-only">Check a book</h2>
                      <div
                        class="inline-flex flex-wrap items-center gap-1 rounded-container border border-surface-300-700/70 bg-surface-500/10 p-1"
                        role="group"
                        aria-label="Check a book mode"
                      >
                        <button
                          type="button"
                          data-check-mode="single"
                          aria-pressed={checkMode === "single"}
                          class={`btn btn-sm btn-reflow min-h-9 ${checkMode === "single" ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
                          onclick={() => {
                            checkMode = "single";
                          }}
                        >
                          <Search size={14} />
                          Single book
                        </button>
                        <button
                          type="button"
                          data-check-mode="batch"
                          aria-pressed={checkMode === "batch"}
                          class={`btn btn-sm btn-reflow min-h-9 ${checkMode === "batch" ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
                          onclick={() => {
                            checkMode = "batch";
                          }}
                        >
                          <ScanBarcode size={14} />
                          Batch ISBN queue{#if batchQueueCount > 0} ({batchQueueCount}){/if}
                        </button>
                      </div>
                    </div>

                    <div
                      data-check-batch-panel
                      hidden={checkMode !== "batch"}
                      inert={checkMode !== "batch"}
                      aria-hidden={checkMode !== "batch"}
                    >
                      {#key data.user?.profile_id ?? ""}
                        <BatchIsbnQueue
                          bind:this={batchQueueRef}
                          profileId={data.user?.profile_id}
                          {activeView}
                          {canScanIsbn}
                          onOpenScanner={(opener) => {
                            scannerOpener = opener;
                            scannerContinuous = true;
                            scannerOpen = true;
                          }}
                          onQueueCountChange={(count) => {
                            batchQueueCount = count;
                          }}
                          onCommitSuccess={(responseData) => {
                            onSourceEditSuccess(responseData);
                          }}
                        />
                      {/key}
                    </div>
                    {#if checkMode === "single"}
                    <form
                      bind:this={bookSearchFormEl}
                      class="space-y-3"
                      method="POST"
                      action="?/searchBook"
                      aria-labelledby="sources-check-book-heading"
                      novalidate
                      {@attach enhance(handleBookSearchSubmit)}
                    >
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <p id="check-book-guidance" class="text-xs text-surface-700-300">
                        Search Open Library and Google Books by title, author, or a 10-digit or 13-digit ISBN with a valid checksum, then select the right edition to score and act on.
                      </p>
                      <div class="flex flex-col gap-2 sm:flex-row sm:items-end">
                        <label class="block min-w-0 flex-1 text-sm font-medium text-surface-800-200">
                          Title, author, or ISBN
                          <input
                            bind:this={bookSearchInputEl}
                            class="input mt-1.5 w-full min-w-0 max-w-full"
                            name="q"
                            type="search"
                            maxlength={300}
                            placeholder="e.g. Dune Messiah, Frank Herbert, or 9780441172719"
                            bind:value={bookSearchQuery}
                            oninput={() => {
                              if (bookSearchValidationError) bookSearchValidationError = "";
                            }}
                            aria-invalid={Boolean(bookSearchValidationError) ? "true" : undefined}
                            aria-describedby={bookSearchValidationError ? "check-book-validation-guidance" : "check-book-guidance"}
                          />
                        </label>
                        {#if canScanIsbn}
                          <button
                            type="button"
                            class="btn btn-reflow min-h-11 shrink-0 preset-tonal-secondary"
                            aria-disabled={isPending("search-book")}
                            onclick={(event) => {
                              if (isPending("search-book")) return;
                              scannerOpener = event.currentTarget;
                              scannerContinuous = false;
                              scannerOpen = true;
                            }}
                          >
                            <ScanBarcode size={16} />
                            Scan ISBN
                          </button>
                        {/if}
                        <button
                          class="btn btn-reflow min-h-11 shrink-0 preset-filled-primary-500"
                          type="submit"
                          aria-disabled={isPending("search-book")}
                          aria-busy={isPending("search-book")}
                        >
                          {#if isPending("search-book")}
                            <RefreshCw size={16} class="animate-spin" />
                          {:else}
                            <Search size={16} />
                          {/if}
                          Search catalog
                        </button>
                      </div>
                      {#if bookSearchValidationError}
                        <p
                          id="check-book-validation-guidance"
                          role="alert"
                          class="text-xs font-medium text-warning-700-300"
                        >
                          {bookSearchValidationError}
                        </p>
                      {/if}
                    </form>

                    {#if bookSearchResults.length > 0 || activeBookCheck}
                      {const check = $derived(activeBookCheck)}
                      <div
                        class={`grid min-w-0 gap-4 ${bookSearchResults.length > 0 && check ? "lg:grid-cols-[minmax(0,20rem)_minmax(0,1fr)] lg:items-start" : ""}`}
                      >
                        {#if bookSearchResults.length > 0}
                          <div class="min-w-0 space-y-2" aria-label="Catalog search matches">
                            <p class="text-xs font-medium text-surface-700-300">
                              Catalog matches ({bookSearchResults.length})
                            </p>
                            <ul class="space-y-2">
                              {#each bookSearchResults as match, idx (catalogMatchKey(match) + "-" + idx)}
                                {const matchKey = $derived(catalogMatchKey(match))}
                                {const matchPendingKey = $derived(`check-book-${matchKey}`)}
                                {const isSelected =
                                  $derived(Boolean(
                                    check &&
                                      ((match.candidate_id != null && check.candidate_id === match.candidate_id) ||
                                        (match.isbn13 && check.isbn13 === match.isbn13) ||
                                        (match.title.toLowerCase() === check.title.toLowerCase() &&
                                          match.author.toLowerCase() === check.author.toLowerCase())),
                                  ) || selectedMatchKey === matchKey)}
                                {const matchStatus = $derived(effectiveLibraryStatus(match.candidate_id, match.library_status))}
                                <li>
                                  <form
                                    method="POST"
                                    action="?/checkBook"
                                    {@attach enhance(handleSelectCatalogMatch(matchKey))}
                                  >
                                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                    <input type="hidden" name="title" value={match.title} />
                                    <input type="hidden" name="author" value={match.author} />
                                    <input type="hidden" name="isbn13" value={match.isbn13} />
                                    <input type="hidden" name="isbn10" value={match.isbn10} />
                                    <input type="hidden" name="description" value={match.description} />
                                    <input type="hidden" name="cover_url" value={match.cover_url} />
                                    <input type="hidden" name="release_date" value={match.release_date ?? ""} />
                                    <input type="hidden" name="date_kind" value={match.date_kind ?? "unknown"} />
                                    <input type="hidden" name="genres" value={JSON.stringify(match.genres ?? [])} />
                                    <input type="hidden" name="provider" value={match.provider} />
                                    <input type="hidden" name="provider_id" value={match.provider_id} />
                                    <input type="hidden" name="openlibrary_work_id" value={match.openlibrary_work_id ?? ""} />
                                    <button
                                      type="submit"
                                      data-catalog-match={matchKey}
                                      aria-pressed={isSelected}
                                      aria-busy={isPending(matchPendingKey)}
                                      class={`flex w-full min-w-0 items-start gap-3 rounded-container p-3 text-left transition-colors ${isSelected ? "border-primary-500 preset-tonal-primary" : "border-surface-300-700 preset-tonal-surface hover:border-primary-400"}`}
                                    >
                                      {#if match.cover_url}
                                        <img
                                          src={match.cover_url}
                                          alt={`Cover of ${match.title}`}
                                          class="h-16 w-11 shrink-0 rounded object-cover shadow-sm"
                                        />
                                      {:else}
                                        <div
                                          class="flex h-16 w-11 shrink-0 items-center justify-center rounded-container bg-surface-500/10 text-surface-700-300"
                                          aria-hidden="true"
                                        >
                                          <BookOpen size={16} />
                                        </div>
                                      {/if}
                                      <div class="min-w-0 flex-1 space-y-1">
                                        <div class="flex items-start justify-between gap-2">
                                          <p class="text-reflow text-sm font-semibold text-surface-950-50">
                                            {match.title}
                                          </p>
                                          {#if isPending(matchPendingKey)}
                                            <RefreshCw size={14} class="mt-0.5 shrink-0 animate-spin text-primary-700-300" />
                                          {/if}
                                        </div>
                                        <p class="text-xs text-surface-700-300">
                                          {match.author}{#if match.publish_year}{" · "}{match.publish_year}{/if}
                                        </p>
                                        {#if matchStatus}
                                          <span
                                            data-library-status={matchStatus}
                                            class={`badge text-xs font-medium ${libraryStatusBadgeClass(matchStatus)}`}
                                          >
                                            {libraryStatusLabel(matchStatus, match.library_rating)}
                                          </span>
                                        {/if}
                                      </div>
                                    </button>
                                  </form>
                                </li>
                              {/each}
                            </ul>
                          </div>
                        {/if}

                        {#if check}
                          {const detailStatus = $derived(effectiveLibraryStatus(check.candidate_id, check.library_status))}
                          {const isShortlisted = $derived(detailStatus === "saved" || detailStatus === "imported")}
                          {const isRead = $derived(detailStatus === "read")}
                          {const historyFilter = $derived(historyFilterForLibraryStatus(detailStatus))}
                          {const releaseDisplay = $derived(formatReleaseDisplay(check.release_date, check.date_kind))}
                          <article
                            transition:slide={{ duration: motionDuration(220) }}
                            aria-label={`Book details for ${check.title}`}
                            data-book-check-detail={check.candidate_id}
                            class="min-w-0 space-y-4 rounded-container border-l-2 border-primary-500 preset-tonal-surface p-4 sm:p-5"
                          >
                            <div class="flex min-w-0 flex-wrap items-start gap-4">
                              {#if check.cover_url}
                                <img
                                  src={check.cover_url}
                                  alt={`Cover of ${check.title}`}
                                  class="h-28 w-20 shrink-0 rounded object-cover shadow-sm"
                                />
                              {:else}
                                <div
                                  class="flex h-28 w-20 shrink-0 items-center justify-center rounded-container bg-surface-500/10 text-surface-700-300"
                                  aria-hidden="true"
                                >
                                  <BookOpen size={22} />
                                </div>
                              {/if}
                              <div class="min-w-0 flex-1 space-y-2">
                                <div class="flex flex-wrap items-start justify-between gap-2">
                                  <div class="min-w-0">
                                    <h3 class="text-reflow text-lg font-semibold text-surface-950-50">
                                      {check.title}
                                    </h3>
                                    <p class="text-sm text-surface-700-300">
                                      {check.author}{#if releaseDisplay}{" · "}{releaseDisplay}{/if}
                                    </p>
                                    {#if check.isbn13 || check.isbn10}
                                      <p class="mt-0.5 text-xs text-surface-700-300">
                                        ISBN {check.isbn13 || check.isbn10}
                                      </p>
                                    {/if}
                                  </div>
                                  <div class="flex flex-wrap items-center gap-1.5">
                                    {#if detailStatus}
                                      <span
                                        data-library-status={detailStatus}
                                        class={`badge text-xs font-medium ${libraryStatusBadgeClass(detailStatus)}`}
                                      >
                                        {libraryStatusLabel(detailStatus, check.library_rating)}
                                      </span>
                                    {/if}
                                    <span
                                      class={`badge text-xs font-semibold ${check.has_reads && check.score != null ? (check.score >= 75 ? "preset-filled-success-500" : check.score >= 60 ? "preset-filled-primary-500" : check.score >= 45 ? "preset-filled-warning-500" : "preset-tonal-surface") : "preset-tonal-surface"}`}
                                    >
                                      {#if check.has_reads && check.score != null}
                                        {Math.round(check.score)} · {check.verdict}
                                      {:else}
                                        {check.verdict}
                                      {/if}
                                    </span>
                                  </div>
                                </div>

                                {#if check.genres && check.genres.length > 0}
                                  <div class="flex flex-wrap gap-1.5" aria-label="Genres">
                                    {#each check.genres.slice(0, 6) as genre (genre)}
                                      <span class="badge preset-tonal-surface text-xs">
                                        {genre}
                                      </span>
                                    {/each}
                                  </div>
                                {/if}
                              </div>
                            </div>

                            {#if check.explanation.length > 0}
                              <div class="space-y-1">
                                <p class="text-xs font-semibold text-surface-700-300">
                                  Why it fits
                                </p>
                                <ul class="space-y-1 text-xs leading-5 text-surface-700-300">
                                  {#each check.explanation as reason, idx (idx)}
                                    <li class="text-reflow">· {reason}</li>
                                  {/each}
                                </ul>
                              </div>
                            {/if}

                            {#if check.description}
                              <div class="space-y-1">
                                <p class="text-xs font-semibold text-surface-700-300">
                                  Synopsis
                                </p>
                                <p class="text-reflow text-sm leading-relaxed text-surface-800-200">
                                  {check.description}
                                </p>
                              </div>
                            {/if}

                            {#if check.candidate_id > 0 || !detailStatus || isShortlisted || historyFilter !== null}
                              <div class="flex flex-wrap items-center gap-2 border-t border-surface-300-700 pt-3">
                                {#if check.candidate_id > 0}
                                  <form
                                    method="POST"
                                    action="?/decide"
                                    {@attach enhance(handleCheckedBookShortlist(
                                      check,
                                      isShortlisted ? "recommended" : "saved",
                                    ))}
                                  >
                                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                    <input type="hidden" name="id" value={check.candidate_id} />
                                    <input
                                      type="hidden"
                                      name="status"
                                      value={isShortlisted ? "recommended" : "saved"}
                                    />
                                    <button
                                      type="submit"
                                      data-check-action="shortlist"
                                      class={`btn btn-sm btn-reflow min-h-10 ${isShortlisted ? "preset-tonal-success" : "preset-filled-primary-500"}`}
                                      aria-disabled={isPending(`check-decide-${check.candidate_id}`)}
                                      aria-busy={isPending(`check-decide-${check.candidate_id}`)}
                                    >
                                      {#if isPending(`check-decide-${check.candidate_id}`)}
                                        <RefreshCw size={15} class="animate-spin" />
                                      {:else if isShortlisted}
                                        <Check size={15} />
                                      {:else}
                                        <Bookmark size={15} />
                                      {/if}
                                      {isShortlisted ? "In Shortlist" : "Shortlist"}
                                    </button>
                                  </form>

                                  {#if onOpenMarkRead}
                                    <button
                                      type="button"
                                      data-check-action="mark-read"
                                      class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                                      onclick={() => onOpenMarkRead(bookCheckToPageBook(check))}
                                    >
                                      <BookCheck size={15} />
                                      {isRead ? "Update read" : "Mark Read"}
                                    </button>
                                  {:else}
                                    <form
                                      method="POST"
                                      action="?/markRead"
                                      {@attach enhance(setPending(`check-read-${check.candidate_id}`))}
                                    >
                                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                                      <input type="hidden" name="id" value={check.candidate_id} />
                                      <button
                                        type="submit"
                                        data-check-action="mark-read"
                                        class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                                        aria-busy={isPending(`check-read-${check.candidate_id}`)}
                                      >
                                        <BookCheck size={15} />
                                        {isRead ? "Update read" : "Mark Read"}
                                      </button>
                                    </form>
                                  {/if}

                                  {#if librarrConnected && onOpenLibrarrSearch}
                                    <button
                                      type="button"
                                      data-check-action="librarr"
                                      class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
                                      onclick={() =>
                                        onOpenLibrarrSearch({
                                          id: check.candidate_id,
                                          title: check.title,
                                          author: check.author,
                                        })}
                                    >
                                      <Search size={15} />
                                      Request in Librarr
                                    </button>
                                  {/if}
                                {/if}

                                {#if isShortlisted}
                                  <a
                                    href="/?view=saved"
                                    data-check-action="view-shortlist"
                                    class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                                    onclick={(event) => handleLibraryNavigation(event, "saved")}
                                  >
                                    <ArrowUpRight size={15} />
                                    View in Shortlist
                                  </a>
                                {:else if historyFilter}
                                  <a
                                    href={`/?view=decisions&filter=${historyFilter}`}
                                    data-check-action="view-history"
                                    class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                                    onclick={(event) =>
                                      handleLibraryNavigation(
                                        event,
                                        "decisions",
                                        historyFilter,
                                      )}
                                  >
                                    <ArrowUpRight size={15} />
                                    View in History
                                  </a>
                                {:else if !detailStatus}
                                  <button
                                    type="button"
                                    data-check-action="paste-list"
                                    class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                                    onclick={() => void sendCheckedBookToPasteList(check)}
                                  >
                                    <ClipboardList size={15} />
                                    Send to Paste a list
                                  </button>
                                  {#if check.matched_candidate_id == null}
                                    <span class="ml-auto text-xs text-surface-700-300">
                                      Not in your sources yet
                                    </span>
                                  {/if}
                                {/if}
                              </div>
                            {/if}
                          </article>
                        {/if}
                      </div>
                    {:else if bookSearchAttempted}
                      <p class="rounded-container bg-surface-500/10 p-4 text-sm text-surface-700-300">
                        No catalog matches found. Try a different title, author name, or 10/13-digit ISBN.
                      </p>
                    {/if}
                    {/if}
                  </section>
                {:else if importMode === "url"}
                  <section aria-labelledby="sources-add-url-heading">
                    <h2 id="sources-add-url-heading" class="sr-only">Add a source</h2>
                    <form
                      class="space-y-4"
                      method="POST"
                      action="?/source"
                      aria-labelledby="sources-add-url-heading"
                      {@attach enhance(setPending("source"))}
                    >
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <label class="block text-sm font-medium text-surface-800-200">
                        Name (optional)<span class="sr-only"> for new source</span>
                        <input
                          class="input mt-1.5 w-full min-w-0 max-w-full"
                          name="label"
                          value={formState?.sourceZeroMatchConfirm?.label ?? ""}
                          placeholder="Defaults to site name"
                        />
                      </label>
                      <label class="block text-sm font-medium text-surface-800-200">
                        Public URL<span class="sr-only"> for new source</span>
                        <input
                          class="input mt-1.5 w-full min-w-0 max-w-full"
                          name="url"
                          type="url"
                          value={formState?.sourceZeroMatchConfirm?.url ?? ""}
                          placeholder="https://…"
                          required
                        />
                      </label>
                      <label class="block text-sm font-medium text-surface-800-200">
                        Source type<span class="sr-only"> for new source</span>
                        <select class="select mt-1.5 w-full min-w-0 max-w-full" name="lifecycle">
                          <option value="permanent" selected={(formState?.sourceZeroMatchConfirm?.lifecycle ?? "permanent") === "permanent"}>Permanent feed</option>
                          <option value="one_time" selected={formState?.sourceZeroMatchConfirm?.lifecycle === "one_time"}>One-time import</option>
                        </select>
                      </label>
                      <details
                        class="border-l-2 border-tertiary-500/30 pl-3"
                        open={Boolean(formState?.sourceZeroMatchConfirm) || undefined}
                      >
                        <summary class="min-h-8 cursor-pointer py-1.5 text-sm font-medium text-tertiary-700-300 hover:text-tertiary-800-200">
                          Filters
                        </summary>
                        <div class="mt-2 grid gap-3 sm:grid-cols-2">
                          <label class="block text-xs font-medium text-surface-800-200">
                            Include genres<span class="sr-only"> for new source</span>
                            <input
                              class="input mt-1 w-full min-w-0 max-w-full text-sm"
                              name="includeGenres"
                              value={formState?.sourceZeroMatchConfirm?.includeGenres ?? ""}
                              placeholder="science fiction, fantasy"
                            />
                          </label>
                          <label class="block text-xs font-medium text-surface-800-200">
                            Exclude genres<span class="sr-only"> for new source</span>
                            <input
                              class="input mt-1 w-full min-w-0 max-w-full text-sm"
                              name="excludeGenres"
                              value={formState?.sourceZeroMatchConfirm?.excludeGenres ?? ""}
                              placeholder="romance, cookbook"
                            />
                          </label>
                        </div>
                      </details>
                      {#if formState?.sourceZeroMatchConfirm}
                        <div
                          transition:slide={{ duration: motionDuration(180) }}
                          class="space-y-2.5 border-l-2 border-warning-500 preset-tonal-warning p-3 text-xs leading-5"
                          role="alert"
                        >
                          <p class="font-medium">
                            0 of {formState.sourceZeroMatchConfirm.rawCount} matched these filters.
                          </p>
                          <button
                            class="btn btn-reflow min-h-11 w-full preset-filled-warning-500"
                            type="submit"
                            name="confirmZeroMatch"
                            value="1"
                            aria-disabled={isPending("source")}
                            aria-busy={isPending("source")}
                          ><TriangleAlert size={16} /> Confirm &amp; add anyway</button>
                        </div>
                      {/if}
                      <button
                        class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                        type="submit"
                        aria-disabled={isPending("source")}
                        aria-busy={isPending("source")}
                      >
                        {#if isPending("source")}
                          <RefreshCw size={16} class="animate-spin" />
                        {:else}
                          <Link2 size={16} />
                        {/if}
                        Add source
                      </button>
                    </form>
                  </section>
                {:else}
                  <section class="space-y-4" aria-labelledby="sources-opml-heading">
                    <h2 id="sources-opml-heading" class="sr-only">OPML import &amp; export</h2>
                    <form
                      class="space-y-4"
                      method="POST"
                      action="?/importOpml"
                      aria-labelledby="sources-opml-heading"
                      enctype="multipart/form-data"
                      {@attach enhance(setPending("opml-import"))}
                    >
                      <ProfileField profileId={data.user?.profile_id} view={activeView} />
                      <label class="block min-w-0 text-sm font-medium text-surface-800-200">
                        OPML or XML file
                        <input
                          class="input mt-1.5 w-full min-w-0 max-w-full"
                          name="file"
                          type="file"
                          accept=".opml,.xml,text/x-opml,application/xml,text/xml"
                          required
                        />
                      </label>
                      <label class="block text-sm font-medium text-surface-800-200">
                        Source type<span class="sr-only"> for OPML import</span>
                        <select class="select mt-1.5 w-full min-w-0 max-w-full" name="lifecycle">
                          <option value="permanent">Permanent feed</option>
                          <option value="one_time">One-time import</option>
                        </select>
                      </label>
                      <details class="border-l-2 border-secondary-500/30 pl-3">
                        <summary class="min-h-8 cursor-pointer py-1.5 text-sm font-medium text-secondary-700-300 hover:text-secondary-800-200">
                          Filters
                        </summary>
                        <div class="mt-2 grid gap-3 sm:grid-cols-2">
                          <label class="block text-xs font-medium text-surface-800-200">
                            Include genres<span class="sr-only"> for OPML import</span>
                            <input
                              class="input mt-1 w-full min-w-0 max-w-full text-sm"
                              name="includeGenres"
                              placeholder="science fiction, fantasy"
                            />
                          </label>
                          <label class="block text-xs font-medium text-surface-800-200">
                            Exclude genres<span class="sr-only"> for OPML import</span>
                            <input
                              class="input mt-1 w-full min-w-0 max-w-full text-sm"
                              name="excludeGenres"
                              placeholder="romance, cookbook"
                            />
                          </label>
                        </div>
                      </details>
                      <label class="flex min-h-11 cursor-pointer items-center gap-2.5 py-1 text-xs leading-5 text-surface-700-300">
                        <input
                          type="checkbox"
                          class="checkbox size-6 shrink-0"
                          name="overrideMetadata"
                          value="1"
                        />
                        <span>
                          Override embedded Bookward feed settings (paused state, source type, and genre filters) with the form defaults above.
                        </span>
                      </label>
                      <button
                        class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                        type="submit"
                        aria-disabled={isPending("opml-import")}
                        aria-busy={isPending("opml-import")}
                      >
                        {#if isPending("opml-import")}
                          <RefreshCw size={16} class="animate-spin" />
                        {:else}
                          <Upload size={16} />
                        {/if}
                        Import OPML
                      </button>
                    </form>

                    {#if formState?.opmlImport}
                      <div
                        transition:slide={{ duration: motionDuration(180) }}
                        class={`border-l-2 p-3 text-xs leading-5 ${formState.opmlImport.skipped > 0 ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                      >
                        <p class="text-reflow font-medium">
                          {formatOpmlSummary(formState.opmlImport, " · ")}
                        </p>
                        {#if formState.opmlImport.skipReasons.length > 0}
                          <ul class="mt-2 space-y-1">
                            {#each formState.opmlImport.skipReasons as item, idx (idx)}
                              <li class="text-reflow">
                                {#if item.url}<span class="url-reflow font-medium">{item.url}</span>{" — "}{/if}{item.reason}
                              </li>
                            {/each}
                          </ul>
                        {/if}
                      </div>
                    {/if}

                    <div class="space-y-3 border-t border-surface-200-800 pt-4">
                      <div
                        class="space-y-1 border-l-2 border-surface-400-600 pl-3 text-xs leading-5 text-surface-700-300"
                        data-opml-export-scope
                      >
                        <p class="font-medium text-surface-900-100">
                          Export includes {exportableActiveWebFeedCount} active and {exportablePausedWebFeedCount} paused custom web feed{exportableWebSources.length === 1 ? "" : "s"} with lifecycles and genre filters.
                        </p>
                        <p>
                          Pasted lists{pastedSources.length > 0 ? ` (${pastedSources.length})` : ""} and the bundled demo source are omitted from OPML exports.
                        </p>
                      </div>
                      <InlineAlert message={opmlExportError} size="sm" />
                      <a
                        class="btn btn-reflow min-h-11 w-full preset-tonal-surface"
                        href="/api/sources/opml"
                        download="bookward-sources.opml"
                        data-sveltekit-reload
                        aria-busy={opmlExporting || undefined}
                        onclick={(event) => void handleOpmlExportClick(event)}
                      ><Download size={16} /> Export sources (.opml)</a>
                    </div>
                  </section>
                {/if}
              </div>
            {/key}
          </div>
        </div>
      {:else}
        {#if activePanel === "permanent"}
        <h2 id="sources-schedule-heading" class="sr-only">Refresh cadence</h2>
        <form
          class="mb-4 flex min-w-0 flex-wrap items-end justify-between gap-3 border-b border-surface-200-800 pb-4"
          method="POST"
          action="?/configureSourceSchedule"
          aria-labelledby="sources-schedule-heading"
          {@attach enhance(setPending("source-schedule", optimisticSourceSchedule))}
        >
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <label class="min-w-0 flex-1 basis-[12rem] text-xs font-medium text-surface-700-300">
            Refresh cadence
            <select
              class="select mt-1 w-full min-w-0 max-w-full text-sm"
              name="intervalHours"
            >
              <option value="0" selected={sourceSyncIntervalHours === 0}>Manual only</option>
              <option value="6" selected={sourceSyncIntervalHours === 6}>Every 6 hours</option>
              <option value="24" selected={sourceSyncIntervalHours === 24}>Daily (UTC)</option>
              <option value="168" selected={sourceSyncIntervalHours === 168}>Weekly</option>
            </select>
          </label>
          <button
            class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
            type="submit"
            aria-disabled={isPending("source-schedule")}
            aria-busy={isPending("source-schedule")}
          >
            {#if isPending("source-schedule")}
              <RefreshCw size={14} class="animate-spin" />
            {:else}
              <Check size={14} />
            {/if}
            Save cadence
          </button>
        </form>
        {/if}

        <section aria-labelledby="sources-available-heading">
          <h2 id="sources-available-heading" class="sr-only">Available sources</h2>
          {#if showBulkActionBar}
            <div
              bind:this={bulkActionBarEl}
              class="mb-3 flex min-w-0 flex-wrap items-center justify-between gap-2 border-b border-surface-200-800 pb-3"
              role="region"
              aria-label="Bulk source actions"
              data-bulk-source-actions
            >
              <p class="text-xs text-surface-700-300">
                {visibleCustomSources.length} custom sources shown
              </p>
              <div class="flex min-w-0 flex-wrap items-center gap-2">
                {#if visibleActiveCustomSources.length > 0}
                  <form
                    method="POST"
                    action="?/bulkToggleSources"
                    aria-labelledby="bulk-pause-shown-btn"
                    {@attach enhance(handleBulkToggleEnhance)}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <input type="hidden" name="enabled" value="0" />
                    <input
                      type="hidden"
                      name="sourceIds"
                      value={visibleActiveCustomSources.map((source) => source.id).join(",")}
                    />
                    <button
                      id="bulk-pause-shown-btn"
                      type="submit"
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-warning"
                      disabled={restoreFenced}
                      aria-disabled={restoreFenced || isPending("bulk-toggle-sources")}
                      aria-busy={isPending("bulk-toggle-sources")}
                    >
                      {#if isPending("bulk-toggle-sources")}
                        <RefreshCw size={14} class="animate-spin" />
                      {:else}
                        <Pause size={14} />
                      {/if}
                      Pause all shown ({visibleActiveCustomSources.length})
                    </button>
                  </form>
                {/if}
                {#if visiblePausedCustomSources.length > 0}
                  <form
                    method="POST"
                    action="?/bulkToggleSources"
                    aria-labelledby="bulk-resume-shown-btn"
                    {@attach enhance(handleBulkToggleEnhance)}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <input type="hidden" name="enabled" value="1" />
                    <input
                      type="hidden"
                      name="sourceIds"
                      value={visiblePausedCustomSources.map((source) => source.id).join(",")}
                    />
                    <button
                      id="bulk-resume-shown-btn"
                      type="submit"
                      class="btn btn-sm btn-reflow min-h-9 preset-tonal-primary"
                      disabled={restoreFenced}
                      aria-disabled={restoreFenced || isPending("bulk-toggle-sources")}
                      aria-busy={isPending("bulk-toggle-sources")}
                    >
                      {#if isPending("bulk-toggle-sources")}
                        <RefreshCw size={14} class="animate-spin" />
                      {:else}
                        <Play size={14} />
                      {/if}
                      Resume all shown ({visiblePausedCustomSources.length})
                    </button>
                  </form>
                {/if}
              </div>
            </div>
          {/if}
          {#if activePanel === "permanent"}
            {#if permanentAttentionSources.length || permanentHealthySources.length || permanentPausedSources.length || showDefaultSource}
              <div>
                {#each permanentAttentionSources as source, index (source.id)}
                  {@render sourceRow(source, index)}
                {/each}
                {#if showDefaultSource && defaultSourceEnabled}
                  {@render defaultSourceRow()}
                {/if}
                {#each permanentHealthySources as source, index (source.id)}
                  {@render sourceRow(source, permanentAttentionSources.length + index)}
                {/each}
                {#if showDefaultSource && !defaultSourceEnabled}
                  {@render defaultSourceRow()}
                {/if}
                {#each permanentPausedSources as source, index (source.id)}
                  {@render sourceRow(
                    source,
                    permanentAttentionSources.length + permanentHealthySources.length + index,
                  )}
                {/each}
              </div>
            {:else}
              <div class="py-8 text-center">
                <p class="text-sm text-surface-700-300">No permanent sources match these filters.</p>
                {#if hasActiveSourceFilter}
                  <button
                    type="button"
                    data-clear-source-filters
                    class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
                    onclick={() => void clearSourceFilters()}
                  >Clear filters</button>
                {/if}
              </div>
            {/if}
          {:else if activePanel === "one_time"}
            {#if filteredOneTimeSources.length}
              <div>
                {#each filteredOneTimeSources as source, index (source.id)}
                  {@render sourceRow(source, index)}
                {/each}
              </div>
            {:else if oneTimeSources.length && hasActiveSourceFilter}
              <div class="py-8 text-center">
                <p class="text-sm text-surface-700-300">No one-time imports match these filters.</p>
                <button
                  type="button"
                  data-clear-source-filters
                  class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
                  onclick={() => void clearSourceFilters()}
                >Clear filters</button>
              </div>
            {:else}
              <div class="py-8 text-center">
                <p class="text-sm text-surface-700-300">No one-time imports yet.</p>
                <button
                  type="button"
                  class="btn btn-sm mt-3 preset-tonal-tertiary"
                  onclick={() => {
                    activePanel = "import";
                    importMode = "url";
                  }}
                ><Link2 size={14} /> Add a URL</button>
              </div>
            {/if}
          {:else}
            {#if filteredPastedSources.length}
              <div>
                {#each filteredPastedSources as source, index (source.id)}
                  {@render sourceRow(source, index)}
                {/each}
              </div>
            {:else if pastedSources.length && hasActiveSourceFilter}
              <div class="py-8 text-center">
                <p class="text-sm text-surface-700-300">No pasted lists match these filters.</p>
                <button
                  type="button"
                  data-clear-source-filters
                  class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
                  onclick={() => void clearSourceFilters()}
                >Clear filters</button>
              </div>
            {:else}
              <div class="py-8 text-center">
                <p class="text-sm text-surface-700-300">No pasted lists yet.</p>
                <button
                  type="button"
                  class="btn btn-sm mt-3 preset-tonal-primary"
                  onclick={() => {
                    activePanel = "import";
                    importMode = "paste";
                  }}
                ><ClipboardList size={14} /> Paste a list</button>
              </div>
            {/if}
          {/if}
        </section>
      {/if}
      </div>
    {/key}
  </div>
</div>

<IsbnScannerModal
  open={scannerOpen}
  opener={scannerOpener}
  fallback={bookSearchInputEl}
  restoreFocus={scannerContinuous ? checkMode === "batch" : undefined}
  mode={scannerContinuous ? "continuous" : "single"}
  scannedCount={scannerContinuous ? batchQueueCount : undefined}
  continuousCountLabel="queued"
  onDetected={(isbn) => handleIsbnScanned(isbn)}
  onClose={(reason) => void handleIsbnScannerClose(reason)}
/>
