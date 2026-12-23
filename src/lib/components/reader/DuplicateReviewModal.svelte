<script lang="ts">
  import { tick } from "svelte";
  import { Check, RefreshCw, TriangleAlert, X } from "@lucide/svelte";
  import { BOOK_FORMAT_OPTIONS, type BookFormat } from "#lib/book-format.js";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import {
    computeCombinedMergePreview,
    duplicateMatchReasonLabel,
    type DuplicateGroup,
    type DuplicateScanResponse,
    type MergeReadRequest,
    type MergeReadResponse,
  } from "#lib/reading-history-duplicates.js";

  type GroupOverrideDraft = {
    title: string;
    author: string;
    rating: string;
    isbn: string;
    page_count: string;
    book_format: BookFormat | "";
    owned: boolean;
    exclude_from_recommendations: boolean;
  };

  let {
    open = false,
    opener = null,
    profileHeaders = {},
    onClose,
    onMerged,
    announceActionSuccess = () => {},
    announceActionError = () => {},
  }: {
    open: boolean;
    opener?: Element | null;
    profileHeaders?: Record<string, string>;
    onClose: () => void;
    onMerged: (result: MergeReadResponse) => void | Promise<void>;
    announceActionSuccess?: (message: string) => void;
    announceActionError?: (message: string) => void;
  } = $props();

  let scanState = $state<"idle" | "loading" | "ready" | "error">("idle");
  let scanError = $state("");
  let groups = $state<DuplicateGroup[]>([]);
  let dismissedPairsCount = $state(0);
  let selectedKeeperByCluster = $state<Record<string, number>>({});
  let overridesByCluster = $state<Record<string, GroupOverrideDraft>>({});
  let pendingClusterId = $state<string | null>(null);
  let pendingAction = $state<"merge" | "dismiss" | null>(null);
  let clusterErrorByCluster = $state<Record<string, string>>({});
  let statusNotice = $state("");
  let scanGeneration = 0;
  let modalContentEl = $state<HTMLDivElement | null>(null);
  let closeButton = $state<HTMLButtonElement | null>(null);

  async function restoreFocusAfterGroupRemoval(
    removedIndex: number,
    preferredAction: "dismiss" | "merge",
    expectedGeneration: number,
  ) {
    await tick();
    if (!open || expectedGeneration !== scanGeneration || typeof document === "undefined") {
      return;
    }
    const active = document.activeElement;
    const dialogEl = modalContentEl?.closest("dialog");
    const activeIsDisabled =
      active instanceof HTMLElement && active.matches(":disabled");
    const focusInsideDialog = Boolean(
      active &&
        !activeIsDisabled &&
        (dialogEl
          ? dialogEl.contains(active) && active !== dialogEl
          : modalContentEl?.contains(active)),
    );
    if (focusInsideDialog) return;

    const nextGroup = groups[removedIndex] ?? groups[removedIndex - 1] ?? null;
    if (nextGroup && modalContentEl) {
      const groupArticles = modalContentEl.querySelectorAll<HTMLElement>(
        "[data-duplicate-group]",
      );
      let nextGroupEl: HTMLElement | null = null;
      for (const article of groupArticles) {
        if (article.getAttribute("data-duplicate-group") === nextGroup.cluster_id) {
          nextGroupEl = article;
          break;
        }
      }
      if (nextGroupEl) {
        const preferredSelector =
          preferredAction === "merge"
            ? "[data-duplicate-merge]:not(:disabled), [data-duplicate-dismiss]:not(:disabled)"
            : "[data-duplicate-dismiss]:not(:disabled), [data-duplicate-merge]:not(:disabled)";
        const target =
          nextGroupEl.querySelector<HTMLElement>(preferredSelector) ??
          nextGroupEl.querySelector<HTMLElement>(
            "button:not(:disabled), input:not(:disabled), select:not(:disabled), summary",
          );
        if (target) {
          target.focus({ preventScroll: true });
          return;
        }
      }
    }
    closeButton?.focus({ preventScroll: true });
  }

  function buildOverrideDraft(
    group: DuplicateGroup,
    keeperId: number,
  ): GroupOverrideDraft {
    const preview = computeCombinedMergePreview(group, keeperId);
    return {
      title: preview.title,
      author: preview.author,
      rating: preview.rating !== null ? String(preview.rating) : "",
      isbn: preview.isbn ?? "",
      page_count: preview.page_count !== null ? String(preview.page_count) : "",
      book_format: preview.book_format ?? "",
      owned: preview.owned,
      exclude_from_recommendations: preview.exclude_from_recommendations,
    };
  }

  function selectKeeper(group: DuplicateGroup, keeperId: number) {
    selectedKeeperByCluster = {
      ...selectedKeeperByCluster,
      [group.cluster_id]: keeperId,
    };
    overridesByCluster = {
      ...overridesByCluster,
      [group.cluster_id]: buildOverrideDraft(group, keeperId),
    };
    if (clusterErrorByCluster[group.cluster_id]) {
      const nextErrors = { ...clusterErrorByCluster };
      delete nextErrors[group.cluster_id];
      clusterErrorByCluster = nextErrors;
    }
  }

  export async function runScan() {
    const generation = ++scanGeneration;
    scanState = "loading";
    scanError = "";
    statusNotice = "";
    clusterErrorByCluster = {};
    try {
      const response = await fetch("/api/reading-history/duplicates", {
        headers: profileHeaders,
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<DuplicateScanResponse> & {
        message?: string;
        detail?: string;
      };
      if (generation !== scanGeneration) return;
      if (!response.ok) {
        scanError = payloadErrorMessage(
          payload,
          "Could not scan reading history for duplicates.",
        );
        scanState = "error";
        return;
      }
      const scannedGroups = Array.isArray(payload.groups) ? payload.groups : [];
      groups = scannedGroups;
      dismissedPairsCount =
        typeof payload.dismissed_pairs_count === "number"
          ? payload.dismissed_pairs_count
          : 0;
      const nextKeepers: Record<string, number> = {};
      const nextOverrides: Record<string, GroupOverrideDraft> = {};
      for (const group of scannedGroups) {
        const defaultKeeper = group.default_keeper_id;
        nextKeepers[group.cluster_id] = defaultKeeper;
        nextOverrides[group.cluster_id] = buildOverrideDraft(
          group,
          defaultKeeper,
        );
      }
      selectedKeeperByCluster = nextKeepers;
      overridesByCluster = nextOverrides;
      scanState = "ready";
    } catch (error) {
      if (generation !== scanGeneration) return;
      scanError = clientFetchErrorMessage(
        error,
        "Could not scan reading history for duplicates.",
      );
      scanState = "error";
    }
  }

  $effect(() => {
    if (open) {
      void runScan();
    } else {
      scanGeneration += 1;
      pendingClusterId = null;
      pendingAction = null;
    }
  });

  async function handleDismissGroup(group: DuplicateGroup) {
    if (pendingClusterId !== null) return;
    const generation = scanGeneration;
    const removedIndex = groups.findIndex(
      (item) => item.cluster_id === group.cluster_id,
    );
    let didRemoveGroup = false;
    pendingClusterId = group.cluster_id;
    pendingAction = "dismiss";
    const nextErrors = { ...clusterErrorByCluster };
    delete nextErrors[group.cluster_id];
    clusterErrorByCluster = nextErrors;
    statusNotice = "";

    try {
      const response = await fetch("/api/reading-history/duplicates/dismiss", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          read_ids: group.reads.map((entry) => entry.id),
        }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        dismissed?: boolean;
        dismissed_pairs_count?: number;
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        const message = payloadErrorMessage(
          payload,
          "Could not keep these entries separate.",
        );
        clusterErrorByCluster = {
          ...clusterErrorByCluster,
          [group.cluster_id]: message,
        };
        announceActionError(message);
        return;
      }
      groups = groups.filter((item) => item.cluster_id !== group.cluster_id);
      didRemoveGroup = true;
      if (typeof payload.dismissed_pairs_count === "number") {
        dismissedPairsCount = payload.dismissed_pairs_count;
      }
      const message = "Marked as separate books.";
      statusNotice = message;
      announceActionSuccess(message);
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Could not keep these entries separate.",
      );
      clusterErrorByCluster = {
        ...clusterErrorByCluster,
        [group.cluster_id]: message,
      };
      announceActionError(message);
    } finally {
      pendingClusterId = null;
      pendingAction = null;
      if (didRemoveGroup) {
        await restoreFocusAfterGroupRemoval(removedIndex, "dismiss", generation);
      }
    }
  }

  async function handleMergeGroup(group: DuplicateGroup) {
    if (pendingClusterId !== null) return;
    const keeperId =
      selectedKeeperByCluster[group.cluster_id] ?? group.default_keeper_id;
    const absorbedIds = group.reads
      .map((entry) => entry.id)
      .filter((id) => id !== keeperId);
    if (absorbedIds.length === 0) return;

    const preview = computeCombinedMergePreview(group, keeperId);
    if (preview.hasActiveLoanConflict) return;
    const generation = scanGeneration;
    const removedIndex = groups.findIndex(
      (item) => item.cluster_id === group.cluster_id,
    );
    let didRemoveGroup = false;
    const draft = overridesByCluster[group.cluster_id];
    const requestBody: MergeReadRequest = {
      keeper_id: keeperId,
      absorbed_ids: absorbedIds,
    };

    if (draft) {
      const trimmedTitle = draft.title.trim();
      if (trimmedTitle && trimmedTitle !== preview.title) {
        requestBody.title = trimmedTitle;
      }
      const trimmedAuthor = draft.author.trim();
      if (trimmedAuthor && trimmedAuthor !== preview.author) {
        requestBody.author = trimmedAuthor;
      }
      const trimmedRating = draft.rating.trim();
      const parsedRating = trimmedRating === "" ? null : Number(trimmedRating);
      if (
        (trimmedRating === "" && preview.rating !== null) ||
        (parsedRating !== null &&
          !Number.isNaN(parsedRating) &&
          parsedRating !== preview.rating)
      ) {
        requestBody.rating = parsedRating;
      }
      const trimmedIsbn = draft.isbn.trim();
      if ((trimmedIsbn || null) !== (preview.isbn || null)) {
        requestBody.isbn = trimmedIsbn || null;
      }
      const trimmedPages = draft.page_count.trim();
      const parsedPages =
        trimmedPages === "" ? null : Number.parseInt(trimmedPages, 10);
      if (
        (trimmedPages === "" && preview.page_count !== null) ||
        (parsedPages !== null &&
          Number.isFinite(parsedPages) &&
          parsedPages > 0 &&
          parsedPages !== preview.page_count)
      ) {
        requestBody.page_count = parsedPages;
      }
      const nextFormat = draft.book_format || null;
      if (nextFormat !== preview.book_format) {
        requestBody.book_format = nextFormat;
      }
      if (draft.owned !== preview.owned) {
        requestBody.owned = draft.owned;
      }
      if (
        draft.exclude_from_recommendations !==
        preview.exclude_from_recommendations
      ) {
        requestBody.exclude_from_recommendations =
          draft.exclude_from_recommendations;
      }
    }

    pendingClusterId = group.cluster_id;
    pendingAction = "merge";
    const nextErrors = { ...clusterErrorByCluster };
    delete nextErrors[group.cluster_id];
    clusterErrorByCluster = nextErrors;
    statusNotice = "";

    try {
      const response = await fetch("/api/reading-history/merge", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(requestBody),
      });
      const payload = (await response.json().catch(() => ({}))) as Partial<MergeReadResponse> & {
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        const message = payloadErrorMessage(
          payload,
          "Could not merge these reading history entries.",
        );
        clusterErrorByCluster = {
          ...clusterErrorByCluster,
          [group.cluster_id]: message,
        };
        announceActionError(message);
        return;
      }
      groups = groups.filter((item) => item.cluster_id !== group.cluster_id);
      didRemoveGroup = true;
      await onMerged(payload as MergeReadResponse);
      const mergedTitle = payload.merged?.title || preview.title;
      const message = `Merged duplicate entries into "${mergedTitle}".`;
      statusNotice = message;
      announceActionSuccess(message);
    } catch (error) {
      const message = clientFetchErrorMessage(
        error,
        "Could not merge these reading history entries.",
      );
      clusterErrorByCluster = {
        ...clusterErrorByCluster,
        [group.cluster_id]: message,
      };
      announceActionError(message);
    } finally {
      pendingClusterId = null;
      pendingAction = null;
      if (didRemoveGroup) {
        await restoreFocusAfterGroupRemoval(removedIndex, "merge", generation);
      }
    }
  }
</script>

<ModalDialog
  id="reading-history-duplicate-review-modal"
  {open}
  ariaLabelledby="duplicate-review-modal-heading"
  {opener}
  onClose={onClose}
  class="w-full max-w-3xl rounded-xl border border-surface-300-700 bg-surface-50-950 p-5 shadow-xl sm:p-6"
>
  <div bind:this={modalContentEl} data-duplicate-review-modal>
  <div class="flex items-start justify-between gap-4 border-b border-surface-300-700/60 pb-4">
    <div class="min-w-0">
      <h2
        id="duplicate-review-modal-heading"
        class="text-reflow text-xl font-semibold text-surface-950-50"
      >
        Review duplicate books
      </h2>
      <p class="mt-1 text-sm leading-6 text-surface-700-300">
        Inspect near-duplicate entries, pick the primary record to keep, and merge without losing completions, quotes, lists, loans, or challenge links.
      </p>
    </div>
    <div class="flex shrink-0 items-center gap-2">
      <button
        type="button"
        class="btn btn-sm btn-reflow min-h-10 border border-surface-300-700 preset-tonal-surface"
        disabled={scanState === "loading" || pendingClusterId !== null}
        onclick={() => void runScan()}
      >
        <RefreshCw
          size={14}
          aria-hidden="true"
          class={scanState === "loading" ? "animate-spin motion-reduce:animate-none" : ""}
        />
        <span>Rescan</span>
      </button>
      <button
        type="button"
        bind:this={closeButton}
        data-duplicate-review-close
        class="btn-icon min-h-10 min-w-10 preset-tonal-surface"
        aria-label="Close duplicate review dialog"
        onclick={onClose}
      >
        <X size={18} aria-hidden="true" />
      </button>
    </div>
  </div>

  {#if statusNotice}
    <p
      role="status"
      data-duplicate-review-status
      class="mt-4 flex items-center gap-2 rounded-lg border border-success-500/40 preset-tonal-success px-3 py-2 text-sm"
    >
      <Check size={15} aria-hidden="true" />
      <span>{statusNotice}</span>
    </p>
  {/if}

  <div class="mt-4 space-y-5">
    {#if scanState === "loading"}
      <div
        class="flex min-h-40 items-center justify-center gap-3 rounded-lg preset-tonal-surface p-6 text-sm text-surface-700-300"
        aria-busy="true"
        data-duplicate-review-loading
      >
        <RefreshCw size={16} aria-hidden="true" class="animate-spin motion-reduce:animate-none" />
        <span>Scanning your reading history for duplicate editions…</span>
      </div>
    {:else if scanState === "error"}
      <div class="space-y-3 rounded-lg preset-tonal-surface p-5">
        <InlineAlert message={scanError} />
        <button
          type="button"
          class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500"
          onclick={() => void runScan()}
        >
          <RefreshCw size={14} aria-hidden="true" /> Try again
        </button>
      </div>
    {:else if groups.length === 0}
      <div
        class="rounded-lg border border-surface-300-700/60 preset-tonal-surface p-6 text-center"
        data-duplicate-review-empty
      >
        <p class="text-base font-semibold text-surface-950-50">
          No duplicate books found
        </p>
        <p class="mt-1 text-sm text-surface-700-300">
          Your reading history looks clean.
          {#if dismissedPairsCount > 0}
            {dismissedPairsCount} {dismissedPairsCount === 1 ? "pair is" : "pairs are"} marked to keep separate.
          {/if}
        </p>
      </div>
    {:else}
      <p class="text-xs font-medium text-surface-700-300" data-duplicate-group-count>
        Found {groups.length} candidate {groups.length === 1 ? "group" : "groups"} to review.
      </p>

      {#each groups as group (group.cluster_id)}
        {@const selectedKeeperId =
          selectedKeeperByCluster[group.cluster_id] ?? group.default_keeper_id}
        {@const preview = computeCombinedMergePreview(group, selectedKeeperId)}
        {@const draft = overridesByCluster[group.cluster_id]}
        {@const isPendingGroup = pendingClusterId === group.cluster_id}
        {@const clusterError = clusterErrorByCluster[group.cluster_id] ?? ""}

        <article
          class="rounded-xl border border-surface-300-700/80 preset-tonal-surface p-4 sm:p-5"
          data-duplicate-group={group.cluster_id}
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex flex-wrap items-center gap-2">
              <span
                class="badge preset-tonal-primary text-xs font-medium"
                data-duplicate-match-reason
              >
                {duplicateMatchReasonLabel(group.match_reason)}
              </span>
              <span class="text-xs text-surface-700-300">
                {group.reads.length} matching entries
              </span>
            </div>
          </div>

          <fieldset class="mt-3 space-y-2.5">
            <legend class="text-xs font-semibold uppercase tracking-wide text-surface-700-300">
              Choose primary record to keep
            </legend>
            {#each group.reads as entry (entry.id)}
              {@const isKeeper = selectedKeeperId === entry.id}
              <label
                class={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 transition-colors ${
                  isKeeper
                    ? "border-primary-500 bg-primary-500/5"
                    : "border-surface-300-700/60 hover:border-surface-400-600"
                }`}
                data-duplicate-candidate={entry.id}
              >
                <input
                  type="radio"
                  name={`keeper-${group.cluster_id}`}
                  value={entry.id}
                  checked={isKeeper}
                  disabled={pendingClusterId !== null}
                  onchange={() => selectKeeper(group, entry.id)}
                  class="mt-1"
                />
                <div class="min-w-0 flex-1">
                  <div class="flex flex-wrap items-baseline justify-between gap-2">
                    <p class="text-sm font-semibold text-surface-950-50">
                      {entry.title}
                    </p>
                    {#if entry.id === group.default_keeper_id}
                      <span class="badge preset-tonal-surface text-[11px]">
                        Recommended keeper
                      </span>
                    {/if}
                  </div>
                  <p class="text-xs text-surface-700-300">
                    {entry.author}
                    {#if entry.read_at} · Read {entry.read_at}{/if}
                    {#if entry.rating !== null} · {entry.rating}★{/if}
                    {#if entry.page_count} · {entry.page_count} pages{/if}
                    {#if entry.isbn} · ISBN {entry.isbn}{/if}
                    {#if entry.source} · {entry.source}{/if}
                  </p>
                  <div class="mt-2 flex flex-wrap gap-1.5 text-[11px] text-surface-700-300">
                    <span class="badge preset-tonal-surface border border-surface-300-700/50">
                      {entry.counts.completions} {entry.counts.completions === 1 ? "completion" : "completions"}
                    </span>
                    {#if entry.counts.quotes > 0}
                      <span class="badge preset-tonal-surface border border-surface-300-700/50">
                        {entry.counts.quotes} {entry.counts.quotes === 1 ? "quote" : "quotes"}
                      </span>
                    {/if}
                    {#if entry.counts.custom_lists > 0}
                      <span class="badge preset-tonal-surface border border-surface-300-700/50">
                        {entry.counts.custom_lists} {entry.counts.custom_lists === 1 ? "list" : "lists"}
                      </span>
                    {/if}
                    {#if entry.counts.loans > 0}
                      {@const activeHolds = Math.max(0, entry.counts.active_holds ?? 0)}
                      {@const activeNonHoldLoans = Math.max(0, entry.counts.active_loans - activeHolds)}
                      {#if activeHolds > 0}
                        <span class="badge preset-tonal-warning border border-warning-500/50">
                          {activeHolds} {activeHolds === 1 ? "active hold" : "active holds"}
                        </span>
                      {/if}
                      {#if activeNonHoldLoans > 0}
                        <span class="badge preset-tonal-warning border border-warning-500/50">
                          {activeNonHoldLoans} {activeNonHoldLoans === 1 ? "active loan" : "active loans"}
                        </span>
                      {/if}
                      {#if activeHolds === 0 && activeNonHoldLoans === 0}
                        <span class="badge preset-tonal-surface border border-surface-300-700/50">
                          {entry.counts.loans} {entry.counts.loans === 1 ? "loan" : "loans"}
                        </span>
                      {/if}
                    {/if}
                    {#if entry.counts.challenge_prompts > 0}
                      <span class="badge preset-tonal-surface border border-surface-300-700/50">
                        {entry.counts.challenge_prompts} challenge {entry.counts.challenge_prompts === 1 ? "prompt" : "prompts"}
                      </span>
                    {/if}
                    {#if entry.has_verified_metadata}
                      <span class="badge preset-tonal-success">Verified metadata</span>
                    {/if}
                  </div>
                </div>
              </label>
            {/each}
          </fieldset>

          {#if preview.hasActiveLoanConflict}
            <div
              role="alert"
              data-duplicate-loan-conflict={group.cluster_id}
              class="mt-3 flex items-start gap-2.5 rounded-lg border border-warning-500/60 preset-tonal-warning p-3 text-xs leading-5"
            >
              <TriangleAlert size={16} aria-hidden="true" class="mt-0.5 shrink-0" />
              <p>
                <strong>Active loan conflict:</strong> Multiple entries in this group have an active loan or hold. Return one loan or cancel one hold first before merging these records.
              </p>
            </div>
          {/if}

          <div
            class="mt-3 rounded-lg border border-surface-300-700/60 bg-surface-50-950/60 p-3 text-xs"
            data-duplicate-preview={group.cluster_id}
          >
            <p class="font-semibold text-surface-950-50">Combined result preview</p>
            <p class="mt-1 text-surface-700-300">
              Keeping <strong>{draft?.title || preview.title}</strong> by {draft?.author || preview.author}
              {#if (draft?.rating ?? "") !== ""} · {draft.rating}★{:else if preview.rating !== null} · {preview.rating}★{/if}
              {#if preview.owned || draft?.owned} · Owned{/if}
            </p>
            <p class="mt-1 text-surface-700-300">
              Preserves up to {preview.totalCompletions} {preview.totalCompletions === 1 ? "completion" : "completions"},
              {preview.totalQuotes} {preview.totalQuotes === 1 ? "quote" : "quotes"},
              {preview.totalCustomLists} list {preview.totalCustomLists === 1 ? "membership" : "memberships"},
              {preview.totalLoans} {preview.totalLoans === 1 ? "loan" : "loans"},
              and {preview.totalChallengePrompts} challenge {preview.totalChallengePrompts === 1 ? "prompt" : "prompts"}.
            </p>
            {#if preview.tags.length > 0}
              <p class="mt-1 text-surface-700-300">
                Combined tags: {preview.tags.join(", ")}
              </p>
            {/if}

            {#if draft}
              <details class="mt-2.5">
                <summary class="cursor-pointer font-medium text-primary-600-400">
                  Customize merged fields (optional)
                </summary>
                <div class="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label
                      for={`merge-title-${group.cluster_id}`}
                      class="block text-xs font-medium text-surface-800-200"
                    >
                      Title
                    </label>
                    <input
                      id={`merge-title-${group.cluster_id}`}
                      type="text"
                      class="input mt-1 min-h-9 w-full text-xs"
                      bind:value={draft.title}
                      disabled={pendingClusterId !== null}
                    />
                  </div>
                  <div>
                    <label
                      for={`merge-author-${group.cluster_id}`}
                      class="block text-xs font-medium text-surface-800-200"
                    >
                      Author
                    </label>
                    <input
                      id={`merge-author-${group.cluster_id}`}
                      type="text"
                      class="input mt-1 min-h-9 w-full text-xs"
                      bind:value={draft.author}
                      disabled={pendingClusterId !== null}
                    />
                  </div>
                  <div>
                    <label
                      for={`merge-isbn-${group.cluster_id}`}
                      class="block text-xs font-medium text-surface-800-200"
                    >
                      ISBN
                    </label>
                    <input
                      id={`merge-isbn-${group.cluster_id}`}
                      type="text"
                      class="input mt-1 min-h-9 w-full text-xs"
                      bind:value={draft.isbn}
                      disabled={pendingClusterId !== null}
                    />
                  </div>
                  <div>
                    <label
                      for={`merge-pages-${group.cluster_id}`}
                      class="block text-xs font-medium text-surface-800-200"
                    >
                      Page count
                    </label>
                    <input
                      id={`merge-pages-${group.cluster_id}`}
                      type="number"
                      min="1"
                      max="50000"
                      class="input mt-1 min-h-9 w-full text-xs"
                      bind:value={draft.page_count}
                      disabled={pendingClusterId !== null}
                    />
                  </div>
                  <div>
                    <label
                      for={`merge-format-${group.cluster_id}`}
                      class="block text-xs font-medium text-surface-800-200"
                    >
                      Format
                    </label>
                    <select
                      id={`merge-format-${group.cluster_id}`}
                      class="select mt-1 min-h-9 w-full text-xs"
                      bind:value={draft.book_format}
                      disabled={pendingClusterId !== null}
                    >
                      <option value="">Unspecified</option>
                      {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
                        <option value={opt.value}>{opt.label}</option>
                      {/each}
                    </select>
                  </div>
                  <div class="flex flex-col justify-end gap-2 pt-1">
                    <label class="inline-flex items-center gap-2 text-xs text-surface-800-200">
                      <input
                        type="checkbox"
                        bind:checked={draft.owned}
                        disabled={pendingClusterId !== null}
                      />
                      <span>Owned copy</span>
                    </label>
                    <label class="inline-flex items-center gap-2 text-xs text-surface-800-200">
                      <input
                        type="checkbox"
                        bind:checked={draft.exclude_from_recommendations}
                        disabled={pendingClusterId !== null}
                      />
                      <span>Exclude from recommendations</span>
                    </label>
                  </div>
                </div>
              </details>
            {/if}
          </div>

          {#if clusterError}
            <div class="mt-3">
              <InlineAlert message={clusterError} />
            </div>
          {/if}

          <div class="mt-4 flex flex-wrap items-center justify-end gap-2.5">
            <button
              type="button"
              data-duplicate-dismiss={group.cluster_id}
              class="btn btn-sm btn-reflow min-h-10 border border-surface-300-700 preset-tonal-surface aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              aria-disabled={pendingClusterId !== null || undefined}
              aria-busy={isPendingGroup && pendingAction === "dismiss"}
              onclick={() => void handleDismissGroup(group)}
            >
              {isPendingGroup && pendingAction === "dismiss"
                ? "Keeping separate…"
                : "Keep separate"}
            </button>
            <button
              type="button"
              data-duplicate-merge={group.cluster_id}
              class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              disabled={preview.hasActiveLoanConflict}
              aria-disabled={pendingClusterId !== null || undefined}
              aria-busy={isPendingGroup && pendingAction === "merge"}
              onclick={() => void handleMergeGroup(group)}
            >
              {isPendingGroup && pendingAction === "merge"
                ? "Merging…"
                : "Merge"}
            </button>
          </div>
        </article>
      {/each}
    {/if}
  </div>
  </div>
</ModalDialog>
