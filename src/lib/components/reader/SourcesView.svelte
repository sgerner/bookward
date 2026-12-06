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
      formStateProp?.pastedSourceImport
        ? "import"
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
  let pasteText = $state("");
  let sourceSearch = $state("");
  let statusFilter = $state<SourceStatusFilter>("all");
  let filterStatusImmediate = $state(false);
  let openSourceEditIds = $state(new Set<number>());
  let sourceEditDrafts = $state<Record<number, { label: string; url: string }>>(
    {},
  );
  let sourceScheduleOverride = $state<number | null>(null);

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

  const pasteLineCount = $derived(
    pasteText
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean).length,
  );

  const panelTabs = $derived([
    {
      value: "import" as const,
      label: "Import",
      count: null as number | null,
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
      formState?.editZeroMatchConfirm?.id;
    if (targetId != null) {
      const target = sources.find((s) => s.id === targetId);
      if (target) {
        if (target.kind === "pasted") activePanel = "pasted";
        else if (target.lifecycle === "one_time") activePanel = "one_time";
        else activePanel = "permanent";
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
    } else if (formState?.pastedSourceImport) {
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

  function handlePanelKeydown(event: KeyboardEvent, currentValue: SourcesPanel) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const current = panelTabs.findIndex((item) => item.value === currentValue);
    const next =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? panelTabs.length - 1
          : (current + (event.key === "ArrowRight" ? 1 : -1) + panelTabs.length) %
            panelTabs.length;
    activePanel = panelTabs[next].value;
    document.getElementById(`sources-panel-tab-${panelTabs[next].value}`)?.focus();
  }

  function handleImportModeKeydown(event: KeyboardEvent, currentValue: ImportMode) {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const current = importModes.findIndex((item) => item.value === currentValue);
    const next =
      event.key === "Home"
        ? 0
        : event.key === "End"
          ? importModes.length - 1
          : (current + (event.key === "ArrowRight" ? 1 : -1) + importModes.length) %
            importModes.length;
    importMode = importModes[next].value;
    document.getElementById(`import-mode-tab-${importModes[next].value}`)?.focus();
  }
</script>

{#snippet sourceRow(source: PageSource, index: number)}
  <div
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
      <h3 class="text-reflow font-medium text-surface-950-50">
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

      {#if source.kind !== "pasted" && (source.is_custom || (source.kind !== "association" && source.kind !== "builtin"))}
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
              <summary class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-600-400 hover:text-secondary-800-200">
                Edit
              </summary>
              <form
                class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                method="POST"
                action="?/editSource"
                use:enhance={enhanceSourceEdit(source.id)}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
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
                  URL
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
          {#if source.kind !== "association" && source.kind !== "builtin"}
            <details
              class="w-full max-w-full"
              open={formState?.sourcePreview?.id === source.id || formState?.zeroMatchConfirm?.id === source.id || undefined}
            >
              <summary class="min-h-8 cursor-pointer py-1.5 text-xs font-medium text-secondary-600-400 hover:text-secondary-800-200">
                Filters{source.filters.include_genres.length || source.filters.exclude_genres.length
                  ? ` · ${source.filters.include_genres.length + source.filters.exclude_genres.length}`
                  : ""}
              </summary>
              <form
                class="mt-2 w-full min-w-0 space-y-3 border-l-2 border-secondary-500/30 pl-3"
                method="POST"
                action="?/configureSourceFilters"
                use:enhance={setPending(`source-filters-${source.id}`)}
              >
                <ProfileField profileId={data.user?.profile_id} view={activeView} />
                <input type="hidden" name="id" value={source.id} />
                <input type="hidden" name="url" value={source.url} />
                <input type="hidden" name="currentUrl" value={source.url} />
                <div class="grid gap-3 sm:grid-cols-2">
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
                </div>
                {#if formState?.sourcePreview?.id === source.id}
                  <div
                    transition:slide={{ duration: motionDuration(180) }}
                    class={`border-l-2 p-2.5 text-xs leading-5 ${formState.sourcePreview.count === 0 && !(formState.sourcePreview.includeGenres.trim().length > 0 && (formState.sourcePreview.untaggedCount ?? 0) > 0) ? "border-warning-500 preset-tonal-warning" : "border-success-500 preset-tonal-success"}`}
                  >
                    {formatSourcePreviewSummary(formState.sourcePreview)}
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
                  <button
                    class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                    type="submit"
                    name="intent"
                    value="preview"
                    aria-disabled={isPending(`source-filters-${source.id}`)}
                    aria-busy={isPending(`source-filters-${source.id}`)}
                  ><Search size={14} /> Preview</button>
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
          use:enhance={setPending(`refresh-source-${source.id}`)}
        >
          <ProfileField profileId={data.user?.profile_id} view={activeView} />
          <input type="hidden" name="id" value={source.id} />
          <button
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
        use:enhance={setPending(`toggle-source-${source.id}`, optimisticSourceToggle)}
      >
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
        <input type="hidden" name="id" value={source.id} />
        <SwitchControl
          type="submit"
          tone="primary"
          checked={sourceEnabled(source)}
          ariaLabel={`Toggle ${source.label}`}
          busy={isPending(`toggle-source-${source.id}`)}
        />
      </form>
    </div>
  </div>
{/snippet}

{#snippet defaultSourceRow()}
  <div class="flex min-h-20 flex-wrap items-center gap-4 border-b border-surface-200-800 py-4 last:border-b-0">
    <span class="grid size-10 shrink-0 place-items-center preset-tonal-tertiary">
      <Sparkles size={18} />
    </span>
    <div class="min-w-0 flex-1 basis-[8rem]">
      <h3 class="text-reflow font-medium text-surface-950-50">
        Bookward demo books
      </h3>
      <span class="mt-0.5 block text-xs text-surface-600-400">Bundled sample</span>
    </div>
    <form
      class="ml-auto shrink-0"
      method="POST"
      action="?/toggleDefault"
      use:enhance={setPending("toggle-default", () => optimisticDefaultToggle())}
    >
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
      <SwitchControl
        type="submit"
        tone="primary"
        checked={defaultSourceEnabled}
        ariaLabel="Toggle Bookward demo books"
        busy={isPending("toggle-default")}
      />
    </form>
  </div>
{/snippet}

<section class="mb-6 space-y-4">
  <div class="flex min-w-0 flex-wrap items-end justify-between gap-3">
    <h1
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
</section>

<StatusRegion
  message={formState?.sourcePreview
    ? formatSourcePreviewSummary(formState.sourcePreview)
    : formState?.pastedSourceImport
      ? `Imported ${formState.pastedSourceImport.imported} book${formState.pastedSourceImport.imported === 1 ? "" : "s"} from ${formState.pastedSourceImport.name}.`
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

<div
  class="mb-5 flex min-w-0 flex-wrap items-center gap-1.5 card preset-tonal-surface p-1.5"
  role="tablist"
  aria-label="Sources sections"
>
  {#each panelTabs as tab}
    <button
      type="button"
      role="tab"
      id={`sources-panel-tab-${tab.value}`}
      aria-controls="sources-active-panel"
      aria-selected={activePanel === tab.value}
      tabindex={activePanel === tab.value ? 0 : -1}
      class={`text-reflow flex min-h-10 min-w-0 flex-1 basis-[7rem] items-center justify-center gap-1.5 px-3 py-2 text-sm font-medium transition sm:flex-none sm:basis-auto sm:px-4 ${activePanel === tab.value ? "preset-filled-primary-500 shadow-sm" : "text-surface-700-300 hover:preset-tonal-primary"}`}
      onclick={() => (activePanel = tab.value)}
      onkeydown={(event) => handlePanelKeydown(event, tab.value)}
    >
      {#if tab.value === "import"}
        <Plus size={15} />
      {:else if tab.value === "pasted"}
        <ClipboardList size={15} />
      {:else}
        <Link2 size={15} />
      {/if}
      <span>{tab.label}</span>
      {#if tab.count !== null}
        <span class="text-xs opacity-75">{tab.count}</span>
      {/if}
    </button>
  {/each}
</div>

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
          <div
            class="mb-6 flex min-w-0 flex-wrap items-center gap-1 border-b border-surface-200-800 pb-4"
            role="tablist"
            aria-label="Import method"
          >
            {#each importModes as mode}
              <button
                type="button"
                role="tab"
                id={`import-mode-tab-${mode.value}`}
                aria-controls="import-mode-panel"
                aria-selected={importMode === mode.value}
                tabindex={importMode === mode.value ? 0 : -1}
                class={`text-reflow flex min-h-9 min-w-0 flex-1 basis-[6.5rem] items-center justify-center gap-1.5 px-3 py-1.5 text-xs font-medium transition sm:flex-none sm:basis-auto sm:px-4 ${importMode === mode.value ? "preset-filled-secondary-500" : "text-surface-700-300 hover:preset-tonal-secondary"}`}
                onclick={() => (importMode = mode.value)}
                onkeydown={(event) => handleImportModeKeydown(event, mode.value)}
              >
                {#if mode.value === "paste"}
                  <ClipboardList size={14} />
                {:else if mode.value === "check"}
                  <Sparkles size={14} />
                {:else if mode.value === "url"}
                  <Link2 size={14} />
                {:else}
                  <Upload size={14} />
                {/if}
                {mode.label}
              </button>
            {/each}
          </div>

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
                  <form
                    class="space-y-4"
                    method="POST"
                    action="?/pasteSource"
                    use:enhance={setPending("paste-source")}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <label class="block text-sm font-medium text-surface-800-200">
                      List name
                      <input
                        class="input mt-1.5 w-full min-w-0 max-w-full"
                        name="name"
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
                        placeholder={"James — Percival Everett\nMartyr! by Kaveh Akbar\nTHE MINISTRY OF TIME, by Kaliane Bradley."}
                        required
                      ></textarea>
                    </label>
                    {#if formState?.pastedSourceImport}
                      <div
                        transition:slide={{ duration: motionDuration(180) }}
                        class="flex flex-wrap items-center justify-between gap-2 border-l-2 border-success-500 preset-tonal-success p-3 text-xs font-medium"
                      >
                        <span>
                          Imported {formState.pastedSourceImport.imported} book{formState.pastedSourceImport.imported === 1 ? "" : "s"} from {formState.pastedSourceImport.name}.
                        </span>
                        <button
                          type="button"
                          class="underline underline-offset-2"
                          onclick={() => (activePanel = "pasted")}
                        >View pasted lists</button>
                      </div>
                    {/if}
                    <button
                      class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                      type="submit"
                      aria-disabled={isPending("paste-source")}
                      aria-busy={isPending("paste-source")}
                    >
                      {#if isPending("paste-source")}
                        <RefreshCw size={16} class="animate-spin" />
                      {:else}
                        <ClipboardList size={16} />
                      {/if}
                      Import list
                    </button>
                  </form>
                {:else if importMode === "check"}
                  <form
                    class="space-y-4"
                    method="POST"
                    action="?/checkBook"
                    use:enhance={setPending("check-book")}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <div class="grid gap-3 sm:grid-cols-2">
                      <label class="block text-sm font-medium text-surface-800-200">
                        Title
                        <input
                          class="input mt-1.5 w-full min-w-0 max-w-full"
                          name="title"
                          maxlength={300}
                          placeholder="e.g. Dune Messiah"
                        />
                      </label>
                      <label class="block text-sm font-medium text-surface-800-200">
                        Author (optional)
                        <input
                          class="input mt-1.5 w-full min-w-0 max-w-full"
                          name="author"
                          maxlength={200}
                          placeholder="e.g. Frank Herbert"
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
                      />
                    </label>
                    <button
                      class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
                      type="submit"
                      aria-disabled={isPending("check-book")}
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
                {:else if importMode === "url"}
                  <form
                    class="space-y-4"
                    method="POST"
                    action="?/source"
                    use:enhance={setPending("source")}
                  >
                    <ProfileField profileId={data.user?.profile_id} view={activeView} />
                    <label class="block text-sm font-medium text-surface-800-200">
                      Name (optional)
                      <input
                        class="input mt-1.5 w-full min-w-0 max-w-full"
                        name="label"
                        value={formState?.sourceZeroMatchConfirm?.label ?? ""}
                        placeholder="Defaults to site name"
                      />
                    </label>
                    <label class="block text-sm font-medium text-surface-800-200">
                      Public URL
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
                      Type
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
                {:else}
                  <div class="space-y-4">
                    <h2 class="sr-only">OPML import &amp; export</h2>
                    <form
                      class="space-y-4"
                      method="POST"
                      action="?/importOpml"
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
                        Type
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

                    <div class="border-t border-surface-200-800 pt-4">
                      <a
                        class="btn btn-reflow min-h-11 w-full preset-tonal-surface"
                        href="/api/sources/opml"
                        download="bookward-sources.opml"
                        data-sveltekit-reload
                      ><Download size={16} /> Export sources (.opml)</a>
                    </div>
                  </div>
                {/if}
              </div>
            {/key}
          </div>
        </div>
      {:else if activePanel === "permanent"}
        <form
          class="mb-4 flex min-w-0 flex-wrap items-end justify-between gap-3 border-b border-surface-200-800 pb-4"
          method="POST"
          action="?/configureSourceSchedule"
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
            <p class="text-sm text-surface-600-400">
              No permanent sources match these filters.
            </p>
            {#if hasActiveSourceFilter}
              <button
                type="button"
                class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
                onclick={clearSourceFilters}
              >
                Clear filters
              </button>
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
            <p class="text-sm text-surface-600-400">
              No one-time imports match these filters.
            </p>
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
              onclick={clearSourceFilters}
            >
              Clear filters
            </button>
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
            <p class="text-sm text-surface-600-400">
              No pasted lists match these filters.
            </p>
            <button
              type="button"
              class="btn btn-sm btn-reflow min-h-9 mt-3 preset-tonal-secondary"
              onclick={clearSourceFilters}
            >
              Clear filters
            </button>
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
    </div>
  {/key}
</div>
