<script lang="ts">
  import { untrack } from "svelte";
  import { enhance, type SubmitFunction } from "$app/forms";
  import { fade, fly, slide } from "svelte/transition";
  import {
    Check,
    ClipboardList,
    Download,
    Link2,
    Plus,
    RefreshCw,
    Search,
    Sparkles,
    TriangleAlert,
    Upload,
    X,
  } from "@lucide/svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import SegmentedTabs from "#lib/components/SegmentedTabs.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import SwitchControl from "#lib/components/SwitchControl.svelte";
  import type { View } from "#lib/page-state.js";
  import { createSourceEditSubmit } from "#lib/reader-form-actions.js";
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
    FormState,
    OptimisticChange,
    OptimisticFactory,
    PageProfile,
    PageSource,
    ReaderPageData,
    SetPendingFn,
  } from "./types.js";

  type SourcesPanel = "import" | "permanent" | "one_time" | "pasted";
  type ImportMode = "paste" | "check" | "url" | "opml";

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
    setPending,
    withPending,
    isPending,
    isSourceScanning = () => false,
    announceActionError,
    onSourceEditSuccess,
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
    setPending: SetPendingFn;
    withPending: (key: string, add: boolean) => void;
    isPending: (key: string) => boolean;
    isSourceScanning?: (source: PageSource) => boolean;
    announceActionError: (message: string) => void;
    onSourceEditSuccess: (data?: ActionResponseData, sourceId?: number) => void;
    motionDuration: (duration: number) => number;
    motionDelay: (index: number, step?: number) => number;
  } = $props();

  const formState = $derived(formStateProp);

  let activePanel = $state<SourcesPanel>(
    untrack(() =>
      formStateProp?.opmlImport ||
      formStateProp?.sourceZeroMatchConfirm ||
      formStateProp?.bookCheck ||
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
          : formStateProp?.bookCheck
            ? "check"
            : "paste",
    ),
  );
  let pasteName = $state("");
  let pasteText = $state("");
  let checkBookTitle = $state("");
  let checkBookAuthor = $state("");
  let checkBookIsbn = $state("");
  let checkBookValidationError = $state("");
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

  const checkBookHasIsbn = $derived(checkBookIsbn.trim().length > 0);
  const checkBookNeedsAuthor = $derived(
    checkBookTitle.trim().length > 0 &&
      checkBookAuthor.trim().length === 0 &&
      !checkBookHasIsbn,
  );

  const handleCheckBookSubmit: SubmitFunction = (input) => {
    const title = String(input.formData.get("title") ?? "").trim();
    const author = String(input.formData.get("author") ?? "").trim();
    const isbn = String(input.formData.get("isbn") ?? "").trim();
    if (!title && !isbn) {
      checkBookValidationError = "Enter a book title and author, or an ISBN.";
      input.cancel();
      return;
    }
    if (title && !author && !isbn) {
      checkBookValidationError =
        "Enter an author alongside the title, or provide an ISBN instead.";
      input.cancel();
      return;
    }
    checkBookValidationError = "";
    return setPending("check-book")(input);
  };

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
        return "Did not finish";
      case "to-read":
        return "Want to read";
      case "saved":
        return "Saved to shortlist";
      case "imported":
        return "Imported";
      case "maybe_later":
        return "Maybe later";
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
    if (status === "rejected" || status === "did-not-finish") {
      return "preset-tonal-warning";
    }
    return "preset-tonal-primary";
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

  const activeTriagePool = $derived(
    activePanel === "one_time"
      ? sortedOneTimeSources
      : activePanel === "pasted"
        ? sortedPastedSources
        : sortedPermanentSources,
  );
  const includeDefaultInChipCounts = $derived(
    activePanel === "permanent" || activePanel === "import",
  );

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

  function ensureListPanelForTriage(
    nextQuery: string,
    nextStatus: SourceStatusFilter,
  ) {
    if (activePanel !== "import") return;
    const permanentMatches =
      permanentSources.some((source) =>
        sourceMatchesFilters(source, nextQuery, nextStatus),
      ) ||
      (matchesSourceSearch(defaultDemoSearchTarget, nextQuery) &&
        matchesSourceStatusFilter(
          { enabled: defaultSourceEnabled },
          nextStatus,
        ));
    if (permanentMatches) {
      activePanel = "permanent";
    } else if (
      oneTimeSources.some((source) =>
        sourceMatchesFilters(source, nextQuery, nextStatus),
      )
    ) {
      activePanel = "one_time";
    } else if (
      pastedSources.some((source) =>
        sourceMatchesFilters(source, nextQuery, nextStatus),
      )
    ) {
      activePanel = "pasted";
    } else {
      activePanel = "permanent";
    }
  }

  function updateSourceSearch(nextValue: string, immediate = false) {
    filterStatusImmediate = immediate;
    sourceSearch = nextValue;
    if (normalizeSourceSearchQuery(nextValue)) {
      ensureListPanelForTriage(nextValue, statusFilter);
    }
  }

  function selectStatusFilter(nextFilter: SourceStatusFilter) {
    filterStatusImmediate = true;
    statusFilter = nextFilter;
    ensureListPanelForTriage(sourceSearch, nextFilter);
  }

  function clearSourceFilters() {
    filterStatusImmediate = true;
    sourceSearch = "";
    statusFilter = "all";
  }

  function formatOpmlSummary(
    opml: NonNullable<NonNullable<FormState>["opmlImport"]>,
    separator: ", " | " · ",
  ): string {
    const reactivated = opml.reactivated ?? 0;
    const parts = [`${opml.imported} added`];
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
    return skipped > 0 ? `${base} · ${skipped} skipped` : base;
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
      count: permanentSources.length,
    },
    {
      value: "one_time" as const,
      label: "One-time",
      count: oneTimeSources.length,
    },
    {
      value: "pasted" as const,
      label: "Pasted lists",
      count: pastedSources.length,
    },
  ]);

  const importModes: Array<{ value: ImportMode; label: string }> = [
    { value: "paste", label: "Paste list" },
    { value: "check", label: "Check a book" },
    { value: "url", label: "Web URL" },
    { value: "opml", label: "OPML" },
  ];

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
    } else if (formState?.bookCheck) {
      activePanel = "import";
      importMode = "check";
    } else if (formState?.pastedSourcePreview) {
      activePanel = "import";
      importMode = "paste";
    } else if (formState?.pastedSourceImport) {
      pasteName = "";
      pasteText = "";
    }
  });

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
</script>

{#snippet sourceRow(source: PageSource, index: number)}
  {@const sourceHeadingId = `source-heading-${source.id}`}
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
        <p class="url-reflow mt-0.5 text-xs text-surface-600-400">
          {source.url}
        </p>
      {/if}
      <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-surface-600-400">
        <span
          class={sourceCardScanTone(source) === "error"
            ? "font-medium text-error-600-400"
            : sourceCardScanTone(source) === "warning"
              ? "font-medium text-warning-700-300"
              : ""}
        >{formatSourceScan(source)}</span>
        {#if source.kind !== "association" && source.kind !== "builtin" && source.kind !== "pasted"}
          <span aria-hidden="true">·</span>
          <form
            class="inline-flex"
            method="POST"
            action="?/switchSourceLifecycle"
            aria-labelledby={`source-lifecycle-btn-${source.id} ${sourceHeadingId}`}
            use:enhance={setPending(`source-lifecycle-${source.id}`)}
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
              class="inline-flex min-h-8 items-center text-left font-medium text-secondary-600-400 underline decoration-secondary-500/40 underline-offset-2 hover:text-secondary-800-200 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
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
                class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-600-400 hover:text-secondary-800-200"
              >
                Edit
              </summary>
              <form
                class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                method="POST"
                action="?/editSource"
                aria-labelledby={`edit-source-summary-${source.id} ${sourceHeadingId}`}
                use:enhance={enhanceSourceEdit(source.id)}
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
            {@const appendDraft = sourceAppendDraftValue(source.id)}
            {@const appendLineCount = countNonEmptyLines(appendDraft)}
            {@const appendPreview = formState?.pastedSourcePreview?.sourceId === source.id ? formState.pastedSourcePreview : null}
            {@const appendResult = formState?.pastedSourceAppend?.id === source.id ? formState.pastedSourceAppend : null}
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
                class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-600-400 hover:text-secondary-800-200"
              >
                Add books
              </summary>
              <form
                class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                method="POST"
                action="?/appendPastedSource"
                aria-labelledby={`append-source-summary-${source.id} ${sourceHeadingId}`}
                use:enhance={setPending(`append-pasted-${source.id}`)}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="id" value={source.id} />
                <input type="hidden" name="sourceId" value={source.id} />
                <label class="block text-xs font-medium text-surface-800-200">
                  <span class="flex items-center justify-between gap-2">
                    <span>Books to add<span class="sr-only">{` to ${source.label}`}</span></span>
                    {#if appendLineCount > 0}
                      <span class="font-normal text-surface-600-400">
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
                      <p class="text-reflow font-medium">
                        {formatPastedPreviewSummary(appendPreview)}
                      </p>
                      {#if appendPreview.items.length > 0}
                        <ul class="mt-1.5 max-h-44 space-y-1 overflow-y-auto">
                          {#each appendPreview.items as item, idx (idx)}
                            <li class="text-reflow">
                              <span class="font-medium">{item.title}</span>{#if item.author}{" — "}{item.author}{/if}
                            </li>
                          {/each}
                        </ul>
                        {#if (appendPreview.truncatedItems ?? 0) > 0}
                          <p class="mt-1 text-surface-600-400">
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
                        <p class="font-medium">
                          {appendPreview.skipped} skipped line{appendPreview.skipped === 1 ? "" : "s"}
                        </p>
                        {#if appendPreview.skipReasons.length > 0}
                          <ul class="mt-1.5 max-h-36 space-y-1 overflow-y-auto">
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
                class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-600-400 hover:text-secondary-800-200"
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
                use:enhance={setPending(`source-filters-${source.id}`, trackSourceFilterDraft(source))}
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
    <div class="ml-auto flex shrink-0 items-center gap-2">
      {#if source.kind === "web" && sourceEnabled(source)}
        <form
          method="POST"
          action="?/refreshSource"
          aria-labelledby={`refresh-source-btn-${source.id}`}
          use:enhance={setPending(`refresh-source-${source.id}`)}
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
        use:enhance={setPending(`toggle-source-${source.id}`, optimisticSourceToggle)}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <input type="hidden" name="id" value={source.id} />
        <SwitchControl
          id={`toggle-source-switch-${source.id}`}
          type="submit"
          tone="primary"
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
      <span class="mt-0.5 block text-xs text-surface-600-400">Bundled sample</span>
    </div>
    <form
      class="ml-auto shrink-0"
      method="POST"
      action="?/toggleDefault"
      aria-labelledby="toggle-default-source-switch"
      use:enhance={setPending("toggle-default", () => optimisticDefaultToggle())}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <SwitchControl
        id="toggle-default-source-switch"
        type="submit"
        tone="primary"
        checked={defaultSourceEnabled}
        ariaLabel="Toggle Bookward demo books"
        busy={isPending("toggle-default")}
      />
    </form>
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
      <span class="badge preset-tonal-surface text-xs font-medium">
        {activeSourceCount} active
      </span>
      <form
        method="POST"
        action="?/runSync"
        aria-labelledby="sources-view-heading"
        use:enhance={setPending("sync")}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <button
          type="submit"
          class="btn btn-sm btn-reflow min-h-10 preset-tonal-primary"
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

  {#if activePanel !== "import"}
  <div class="flex min-w-0 flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
    <div class="relative flex min-w-0 flex-1 items-center gap-1.5">
      <label for="sources-search-input" class="sr-only">Search sources</label>
      <Search
        size={16}
        aria-hidden="true"
        class="pointer-events-none absolute left-3 text-surface-600-400"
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
          onclick={() => updateSourceSearch("", true)}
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
          class={`btn btn-sm btn-reflow min-h-9 ${statusFilter === chip.value ? "preset-filled-secondary-500" : "preset-tonal-surface"}`}
          aria-pressed={statusFilter === chip.value}
          onclick={() => selectStatusFilter(chip.value)}
        >
          <span>{chip.label}</span>
          <span class="text-xs opacity-80">{chip.count}</span>
        </button>
      {/each}
    </div>
  </div>
  {/if}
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
  activeClass="preset-filled-primary-500 shadow-sm"
  inactiveClass="preset-tonal-surface text-surface-700-300 hover:preset-tonal-primary"
  class="mb-5 flex min-w-0 w-full flex-wrap items-center gap-1.5 card preset-tonal-surface p-1.5"
/>

<div
  id="sources-active-panel"
  role="tabpanel"
  aria-labelledby={`sources-panel-tab-${activePanel}`}
  tabindex="0"
  class="min-w-0"
>
  {#key activePanel}
    <div
      in:fly={{ y: 10, duration: motionDuration(240) }}
      out:fade={{ duration: motionDuration(110) }}
      class="card min-w-0 preset-tonal-surface p-4 sm:p-6"
    >
      {#if activePanel === "import"}
        <div class="mx-auto max-w-2xl">
<SegmentedTabs
            tabs={importModes}
            bind:value={importMode}
            ariaLabel="Import method"
            idPrefix="import-mode-tab"
            panelId="import-mode-panel"
            activeClass="preset-filled-secondary-500"
            inactiveClass="preset-tonal-surface text-surface-700-300 hover:preset-tonal-secondary"
            class="mb-6 flex min-w-0 w-full flex-wrap items-center gap-1 rounded-container preset-tonal-surface p-1"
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
                      use:enhance={setPending("paste-source")}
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
                            class="text-xs font-normal text-surface-600-400"
                          >{pasteLineCount} line{pasteLineCount === 1 ? "" : "s"}</span>
                        {/if}
                      </span>
                      <textarea
                        class="textarea mt-1.5 min-h-48 w-full min-w-0 max-w-full font-mono text-sm leading-relaxed"
                        name="text"
                        bind:value={pasteText}
                        placeholder={"James — Percival Everett\nMartyr! by Kaveh Akbar\nPiranesi (Susanna Clarke)\nUrsula K. Le Guin: The Left Hand of Darkness"}
                        required
                      ></textarea>
                    </label>
                    {#if formState?.pastedSourcePreview && formState.pastedSourcePreview.sourceId == null}
                      {@const pastePreview = formState.pastedSourcePreview}
                      <div
                        transition:slide={{ duration: motionDuration(180) }}
                        class="space-y-3 text-xs leading-5"
                      >
                        <div
                          class={`border-l-2 p-3 ${pastePreview.matched === 0 ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                        >
                          <p class="text-reflow font-medium">
                            {formatPastedPreviewSummary(pastePreview)}
                          </p>
                          {#if pastePreview.items.length > 0}
                            <ul class="mt-2 max-h-56 space-y-1 overflow-y-auto">
                              {#each pastePreview.items as item, idx (idx)}
                                <li class="text-reflow">
                                  <span class="font-medium">{item.title}</span>{#if item.author}{" — "}{item.author}{/if}
                                </li>
                              {/each}
                            </ul>
                            {#if (pastePreview.truncatedItems ?? 0) > 0}
                              <p class="mt-1.5 text-surface-600-400">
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
                            <p class="font-medium">
                              {pastePreview.skipped} skipped line{pastePreview.skipped === 1 ? "" : "s"}
                            </p>
                            {#if pastePreview.skipReasons.length > 0}
                              <ul class="mt-2 max-h-48 space-y-1 overflow-y-auto">
                                {#each pastePreview.skipReasons as item, idx (idx)}
                                  <li class="text-reflow">
                                    <span class="font-medium">Line {item.line}:</span>{" "}
                                    {#if item.text}<span class="font-mono">{item.text}</span>{" — "}{/if}{item.reason}
                                  </li>
                                {/each}
                              </ul>
                            {/if}
                            {#if pastePreview.truncatedSkips}
                              <p class="mt-1.5 text-surface-600-400">
                                Showing the first {pastePreview.skipReasons.length} skipped lines.
                              </p>
                            {/if}
                          </div>
                        {/if}
                      </div>
                    {/if}
                    {#if formState?.pastedSourceImport}
                      {@const pasteImport = formState.pastedSourceImport}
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
                          <ul class="space-y-1">
                            {#each pasteImport.skipReasons ?? [] as item, idx (idx)}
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
                {:else if importMode === "check"}
                  <section aria-labelledby="sources-check-book-heading">
                    <h2 id="sources-check-book-heading" class="sr-only">Check a book</h2>
                    <form
                      class="space-y-4"
                      method="POST"
                      action="?/checkBook"
                      aria-labelledby="sources-check-book-heading"
                      novalidate
                      use:enhance={handleCheckBookSubmit}
                    >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <p id="check-book-guidance" class="text-xs text-surface-600-400">
                      Enter both a title and author, or enter an ISBN alone.
                    </p>
                    <div class="grid gap-3 sm:grid-cols-2">
                      <label class="block text-sm font-medium text-surface-800-200">
                        Title
                        <input
                          class="input mt-1.5 w-full min-w-0 max-w-full"
                          name="title"
                          maxlength={300}
                          placeholder="e.g. Dune Messiah"
                          bind:value={checkBookTitle}
                          oninput={() => {
                            if (checkBookValidationError) checkBookValidationError = "";
                          }}
                          aria-describedby="check-book-guidance"
                        />
                      </label>
                      <label class="block text-sm font-medium text-surface-800-200">
                        Author (required without ISBN)
                        <input
                          class="input mt-1.5 w-full min-w-0 max-w-full"
                          name="author"
                          maxlength={200}
                          placeholder="e.g. Frank Herbert"
                          bind:value={checkBookAuthor}
                          oninput={() => {
                            if (checkBookValidationError) checkBookValidationError = "";
                          }}
                          aria-invalid={checkBookNeedsAuthor || Boolean(checkBookValidationError) ? "true" : undefined}
                          aria-describedby={checkBookNeedsAuthor || checkBookValidationError ? "check-book-validation-guidance" : "check-book-guidance"}
                        />
                      </label>
                    </div>
                    <label class="block text-sm font-medium text-surface-800-200">
                      ISBN (optional)
                      <input
                        class="input mt-1.5 w-full min-w-0 max-w-full"
                        name="isbn"
                        maxlength={32}
                        placeholder="978…"
                        bind:value={checkBookIsbn}
                        oninput={() => {
                          if (checkBookValidationError) checkBookValidationError = "";
                        }}
                        aria-describedby="check-book-guidance"
                      />
                    </label>
                    {#if checkBookValidationError || checkBookNeedsAuthor}
                      <p
                        id="check-book-validation-guidance"
                        role={checkBookValidationError ? "alert" : undefined}
                        class="text-xs font-medium text-warning-700-300"
                      >
                        {checkBookValidationError || "Enter an author alongside the title, or provide an ISBN instead."}
                      </p>
                    {/if}
                    <button
                      class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                      type="submit"
                      aria-disabled={isPending("check-book") || checkBookNeedsAuthor}
                      aria-busy={isPending("check-book")}
                    >
                      {#if isPending("check-book")}
                        <RefreshCw size={16} class="animate-spin" />
                      {:else}
                        <Sparkles size={16} />
                      {/if}
                      Check fit
                    </button>
                  </form>

                  {#if formState?.bookCheck}
                    {@const check = formState.bookCheck}
                    <div
                      transition:slide={{ duration: motionDuration(220) }}
                      class="mt-5 flex min-w-0 flex-wrap items-start gap-4 border-l-2 border-primary-500 preset-tonal-surface p-4"
                    >
                      {#if check.cover_url}
                        <img
                          src={check.cover_url}
                          alt={`Cover of ${check.title}`}
                          class="h-24 w-16 shrink-0 rounded object-cover shadow-sm"
                        />
                      {/if}
                      <div class="min-w-0 flex-1 space-y-2">
                        <div class="flex flex-wrap items-center justify-between gap-2">
                          <div class="min-w-0">
                            <h3 class="text-reflow font-semibold text-surface-950-50">
                              {check.title}
                            </h3>
                            <p class="text-xs text-surface-600-400">{check.author}</p>
                          </div>
                          <div class="flex flex-wrap items-center gap-1.5">
                            {#if check.library_status}
                              <span
                                data-library-status={check.library_status}
                                class={`badge text-xs font-medium ${libraryStatusBadgeClass(check.library_status)}`}
                              >
                                {libraryStatusLabel(check.library_status, check.library_rating)}
                              </span>
                            {/if}
                            <span
                              class={`badge text-xs font-semibold ${check.score >= 75 ? "preset-filled-success-500" : check.score >= 60 ? "preset-filled-primary-500" : check.score >= 45 ? "preset-filled-warning-500" : "preset-tonal-surface"}`}
                            >
                              {#if check.has_reads}
                                {Math.round(check.score)}% · {check.verdict}
                              {:else}
                                {check.verdict}
                              {/if}
                            </span>
                          </div>
                        </div>
                        {#if check.explanation.length > 0}
                          <ul class="space-y-1 text-xs leading-5 text-surface-700-300">
                            {#each check.explanation as reason, idx (idx)}
                              <li class="text-reflow">· {reason}</li>
                            {/each}
                          </ul>
                        {/if}
                      </div>
                    </div>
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
                      use:enhance={setPending("source")}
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
                        <summary class="min-h-8 cursor-pointer py-1.5 text-sm font-medium text-tertiary-600-400 hover:text-tertiary-800-200">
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
                        class="btn btn-reflow min-h-11 w-full preset-filled-tertiary-500"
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
                      use:enhance={setPending("opml-import")}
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
                        <summary class="min-h-8 cursor-pointer py-1.5 text-sm font-medium text-secondary-600-400 hover:text-secondary-800-200">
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
                      <button
                        class="btn btn-reflow min-h-11 w-full preset-filled-secondary-500"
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
          use:enhance={setPending("source-schedule", optimisticSourceSchedule)}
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
                <p class="text-sm text-surface-600-400">No permanent sources match these filters.</p>
                {#if hasActiveSourceFilter}
                  <button
                    type="button"
                    class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
                    onclick={clearSourceFilters}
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
                <p class="text-sm text-surface-600-400">No one-time imports match these filters.</p>
                <button
                  type="button"
                  class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
                  onclick={clearSourceFilters}
                >Clear filters</button>
              </div>
            {:else}
              <div class="py-8 text-center">
                <p class="text-sm text-surface-600-400">No one-time imports yet.</p>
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
                <p class="text-sm text-surface-600-400">No pasted lists match these filters.</p>
                <button
                  type="button"
                  class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
                  onclick={clearSourceFilters}
                >Clear filters</button>
              </div>
            {:else}
              <div class="py-8 text-center">
                <p class="text-sm text-surface-600-400">No pasted lists yet.</p>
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
