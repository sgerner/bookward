<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import { fade, fly } from "svelte/transition";
  import {
    Check,
    Download,
    Link2,
    RefreshCw,
    Search,
    Sparkles,
    TriangleAlert,
    Upload,
  } from "@lucide/svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import SwitchControl from "#lib/components/SwitchControl.svelte";
  import type { View } from "#lib/page-state.js";
  import { createSourceEditSubmit } from "#lib/reader-form-actions.js";
  import { formatSourceScanStatus, sourceScanTone } from "#lib/source-health.js";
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

  type SourceFilter = "all" | "permanent" | "one_time";

  let {
    data,
    sources,
    profile,
    formState: formStateProp,
    activeView,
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

  let sourceFilter = $state<SourceFilter>("all");
  let openSourceEditIds = $state(new Set<number>());
  let sourceEditDrafts = $state<Record<number, { label: string; url: string }>>(
    {},
  );
  let sourceScheduleOverride = $state<number | null>(null);

  const sourceSyncIntervalHours = $derived(
    sourceScheduleOverride ?? profile.source_sync_interval_hours,
  );

  const permanentSources = $derived(
    sources.filter((source) => source.lifecycle !== "one_time"),
  );
  const oneTimeSources = $derived(
    sources.filter((source) => source.lifecycle === "one_time"),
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
        ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} directly; ${untaggedCount} untagged book${untaggedCount === 1 ? "" : "s"} will be verified in catalog audits.`
        : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"} (${untaggedCount} untagged queued for catalog verification).`;
    }
    return preview.count === 0
      ? `Preview matched 0 of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}. Saving zero-match filters will keep existing candidates.`
      : `Preview matched ${preview.count} of ${preview.rawCount} book${preview.rawCount === 1 ? "" : "s"}.`;
  }
</script>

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
                            <ProfileField profileId={data.user?.profile_id} view={activeView} />
                            <input type="hidden" name="id" value={source.id} />
                            <input type="hidden" name="lifecycle" value="permanent" />
                            <button
                              class="inline-flex min-h-8 items-center text-left font-medium text-secondary-600-400 underline decoration-secondary-500/50 underline-offset-2 hover:text-secondary-800-200 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
                              type="submit"
                              data-source-lifecycle={source.id}
                              aria-disabled={isPending(`source-lifecycle-${source.id}`)}
                              aria-busy={isPending(`source-lifecycle-${source.id}`)}
                            >Switch to Permanent Feed</button>
                          </form>
                        {/if}
                        <span aria-hidden="true"> · </span>
                        <span
                          class={sourceCardScanTone(source) === "error"
                            ? "font-medium text-error-600-400"
                            : sourceCardScanTone(source) === "warning"
                              ? "font-medium text-warning-700-300"
                              : ""}
                        >{formatSourceScan(source)}</span>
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
                            <ProfileField profileId={data.user?.profile_id} view={activeView} />
                            <input type="hidden" name="id" value={source.id} />
                            <input type="hidden" name="lifecycle" value="one_time" />
                            <button
                              class="inline-flex min-h-8 items-center text-left font-medium text-secondary-600-400 underline decoration-secondary-500/50 underline-offset-2 hover:text-secondary-800-200 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
                              type="submit"
                              data-source-lifecycle={source.id}
                              aria-disabled={isPending(`source-lifecycle-${source.id}`)}
                              aria-busy={isPending(`source-lifecycle-${source.id}`)}
                            >Switch to One-Time Import</button>
                          </form>
                        {/if}
                        <span aria-hidden="true"> · </span>
                        <span
                          class={sourceCardScanTone(source) === "error"
                            ? "font-medium text-error-600-400"
                            : sourceCardScanTone(source) === "warning"
                              ? "font-medium text-warning-700-300"
                              : ""}
                        >{formatSourceScan(source)}</span>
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
                          <summary class="min-h-8 cursor-pointer py-2 text-xs font-medium text-secondary-600-400 hover:text-secondary-800-200">
                            Edit source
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
                                  aria-disabled={isPending(`edit-source-${source.id}`)}
                                  aria-busy={isPending(`edit-source-${source.id}`)}
                                ><TriangleAlert size={14} /> Confirm &amp; save zero-match source</button>
                              </div>
                            {/if}
                            <button
                              class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                              type="submit"
                              aria-disabled={isPending(`edit-source-${source.id}`)}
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
                          <summary class="min-h-8 cursor-pointer py-2 text-xs font-medium text-secondary-600-400 hover:text-secondary-800-200">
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
                            <ProfileField profileId={data.user?.profile_id} view={activeView} />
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
                                  aria-disabled={isPending(`source-filters-${source.id}`)}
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
                                aria-disabled={isPending(`source-filters-${source.id}`)}
                                aria-busy={isPending(`source-filters-${source.id}`)}
                              ><Search size={14} /> Preview matches</button>
                              <button
                                class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                                type="submit"
                                name="intent"
                                value="save"
                                aria-disabled={isPending(`source-filters-${source.id}`)}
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
                      <input
                        type="hidden"
                        name="id"
                        value={source.id}
                      /><SwitchControl
                        type="submit"
                        tone="primary"
                        checked={sourceEnabled(source)}
                        ariaLabel={`Toggle ${source.label}`}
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
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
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
        aria-disabled={isPending("source-schedule")}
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
      <ProfileField profileId={data.user?.profile_id} view={activeView} />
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
        <summary class="min-h-8 cursor-pointer py-2 text-sm font-medium text-tertiary-600-400 hover:text-tertiary-800-200">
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
            aria-disabled={isPending("source")}
            aria-busy={isPending("source")}
          ><TriangleAlert size={16} /> Confirm &amp; add zero-match source</button>
        </div>{/if}<button
        class="btn btn-reflow mt-5 min-h-11 w-full preset-filled-tertiary-500"
        type="submit"
        aria-disabled={isPending("source")}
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
        <ProfileField profileId={data.user?.profile_id} view={activeView} />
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
          <summary class="min-h-8 cursor-pointer py-2 text-sm font-medium text-secondary-600-400 hover:text-secondary-800-200">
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
          aria-disabled={isPending("opml-import")}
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
