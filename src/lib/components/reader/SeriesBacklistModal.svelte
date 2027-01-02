<script lang="ts">
  import { tick } from "svelte";
  import {
    Bookmark,
    Library,
    RefreshCw,
    RotateCcw,
    X,
  } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import type { AuthorBacklistLocalStatus } from "../../../routes/api/authors/backlist/+server.js";
  import type {
    StartedSeriesChecklistEntry,
    StartedSeriesVolumeRole,
  } from "../../../routes/api/reading-history/started-series/+server.js";
  import type {
    SeriesBacklistResponse,
    SeriesBacklistWorkItem,
  } from "../../../routes/api/series/backlist/+server.js";
  import type { SeriesBacklistShortlistResponse } from "../../../routes/api/series/backlist/shortlist/+server.js";

  type SeriesSortMode = "volume" | "publication";

  type RecentlyShortlistedSeriesWork = {
    workId: string;
    candidateId: number;
    decisionId: number;
    previousStatus: string;
    previousLocalStatus: AuthorBacklistLocalStatus;
    previousLocalCandidateId: number | null;
  };

  let {
    open = false,
    seriesName = "",
    seriesKey = "",
    author = "",
    missingVolumes = [],
    localEntries = [],
    opener = undefined,
    fallback = undefined,
    profileHeaders = {},
    announceActionError = undefined,
    onShortlistChanged = undefined,
    onClose,
  }: {
    open?: boolean;
    seriesName?: string;
    seriesKey?: string;
    author?: string;
    missingVolumes?: readonly string[];
    localEntries?: readonly StartedSeriesChecklistEntry[];
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    profileHeaders?: Record<string, string>;
    announceActionError?: (message: string) => void;
    onShortlistChanged?: () => void;
    onClose: () => void;
  } = $props();

  let loading = $state(false);
  let loadingMore = $state(false);
  let error = $state("");
  let loadMoreError = $state("");
  let shortlistError = $state("");
  let works = $state<SeriesBacklistWorkItem[]>([]);
  let totalWorks = $state(0);
  let hasMore = $state(false);
  let nextOffset = $state<number | null>(null);
  let responseSeries = $state("");
  let responseAuthor = $state("");
  let responseMissingVolumes = $state<string[]>([]);
  let sortMode = $state<SeriesSortMode>("volume");
  let retrySeq = $state(0);

  let shortlistPending = $state<Record<string, boolean>>({});
  let undoPending = $state<Record<string, boolean>>({});
  let recentlyShortlisted = $state<Record<string, RecentlyShortlistedSeriesWork>>({});

  let loadMoreController: AbortController | null = null;
  let modalInstanceOpen = false;
  let modalSessionEpoch = 0;
  let modalContentEl = $state<HTMLDivElement | null>(null);
  let closeButton = $state<HTMLButtonElement | null>(null);

  const resolvedSeriesName = $derived(
    responseSeries.trim() || seriesName.trim() || seriesKey.trim() || "Series",
  );
  const resolvedAuthor = $derived(responseAuthor.trim() || author.trim());
  const effectiveMissingVolumes = $derived(
    responseMissingVolumes.length > 0 ? responseMissingVolumes : [...missingVolumes],
  );
  const unreadCount = $derived(
    works.filter((work) => work.local_status === "unread").length,
  );

  function parseVolumeBounds(volume: string | null): [number, number] | null {
    if (!volume) return null;
    const trimmed = volume.trim();
    if (!trimmed) return null;
    if (trimmed.includes("-")) {
      const [startRaw, endRaw] = trimmed.split("-", 2);
      const start = Number(startRaw);
      const end = Number(endRaw);
      if (Number.isFinite(start) && Number.isFinite(end)) {
        return [start, end];
      }
      return null;
    }
    const numeric = Number(trimmed);
    return Number.isFinite(numeric) ? [numeric, numeric] : null;
  }

  function compareVolumeOrder(
    left: SeriesBacklistWorkItem,
    right: SeriesBacklistWorkItem,
  ): number {
    const leftBounds = parseVolumeBounds(left.series_volume);
    const rightBounds = parseVolumeBounds(right.series_volume);
    if (leftBounds && rightBounds) {
      if (leftBounds[0] !== rightBounds[0]) return leftBounds[0] - rightBounds[0];
      if (leftBounds[1] !== rightBounds[1]) return leftBounds[1] - rightBounds[1];
    } else if (leftBounds || rightBounds) {
      return leftBounds ? -1 : 1;
    }
    const leftHasYear =
      typeof left.first_publication_year === "number" &&
      Number.isFinite(left.first_publication_year);
    const rightHasYear =
      typeof right.first_publication_year === "number" &&
      Number.isFinite(right.first_publication_year);
    if (
      leftHasYear &&
      rightHasYear &&
      left.first_publication_year !== right.first_publication_year
    ) {
      return (
        (left.first_publication_year as number) -
        (right.first_publication_year as number)
      );
    }
    if (leftHasYear !== rightHasYear) {
      return leftHasYear ? -1 : 1;
    }
    return left.title.localeCompare(right.title, undefined, { sensitivity: "base" });
  }

  const orderedWorks = $derived.by(() => {
    if (sortMode === "publication") {
      return works
        .map((work, index) => ({ work, index }))
        .sort((left, right) => {
          const leftYear = left.work.first_publication_year;
          const rightYear = right.work.first_publication_year;
          const leftHasYear = typeof leftYear === "number" && Number.isFinite(leftYear);
          const rightHasYear =
            typeof rightYear === "number" && Number.isFinite(rightYear);
          if (leftHasYear && rightHasYear && leftYear !== rightYear) {
            return leftYear - rightYear;
          }
          if (leftHasYear !== rightHasYear) {
            return leftHasYear ? -1 : 1;
          }
          const volCmp = compareVolumeOrder(left.work, right.work);
          if (volCmp !== 0) return volCmp;
          return left.index - right.index;
        })
        .map((item) => item.work);
    }
    return [...works].sort(compareVolumeOrder);
  });

  function formatLocalStatus(status: AuthorBacklistLocalStatus): string {
    if (status === "read") return "Read";
    if (status === "shortlist") return "Shortlist";
    if (status === "discover") return "Discover";
    if (status === "past_decisions") return "Past decisions";
    return "Unread";
  }

  function localStatusBadgeClass(status: AuthorBacklistLocalStatus): string {
    if (status === "read") return "preset-tonal-success";
    if (status === "shortlist") return "preset-tonal-secondary";
    if (status === "discover") return "preset-tonal-primary";
    return "preset-tonal-surface";
  }

  function formatRoleLabel(role: StartedSeriesVolumeRole | null): string {
    if (role === "core") return "Core";
    if (role === "novella") return "Novella";
    if (role === "omnibus") return "Omnibus";
    return "";
  }

  function roleBadgeClass(role: StartedSeriesVolumeRole | null): string {
    if (role === "novella") return "preset-tonal-tertiary";
    if (role === "omnibus") return "preset-tonal-secondary";
    return "preset-tonal-surface";
  }

  function mapRestoredStatusToLocalStatus(
    restoredStatus: string,
  ): AuthorBacklistLocalStatus {
    if (restoredStatus === "saved" || restoredStatus === "imported") {
      return "shortlist";
    }
    if (restoredStatus === "recommended") {
      return "discover";
    }
    if (
      restoredStatus === "maybe_later" ||
      restoredStatus === "dnf" ||
      restoredStatus === "rejected"
    ) {
      return "past_decisions";
    }
    if (restoredStatus === "read") {
      return "read";
    }
    return "unread";
  }

  $effect(() => {
    const isOpen = open;
    const trimmedSeries = seriesName.trim();
    const trimmedKey = seriesKey.trim();
    const trimmedAuthor = author.trim();
    void trimmedSeries;
    void trimmedKey;
    void trimmedAuthor;

    modalSessionEpoch += 1;
    modalInstanceOpen = isOpen;
    loadMoreController?.abort();
    loadMoreController = null;
    loading = false;
    loadingMore = false;
    error = "";
    loadMoreError = "";
    shortlistError = "";
    works = [];
    totalWorks = 0;
    hasMore = false;
    nextOffset = null;
    responseSeries = "";
    responseAuthor = "";
    responseMissingVolumes = [];
    sortMode = "volume";
    shortlistPending = {};
    undoPending = {};
    recentlyShortlisted = {};

    return () => {
      modalInstanceOpen = false;
      loadMoreController?.abort();
      loadMoreController = null;
    };
  });

  $effect(() => {
    const trimmedSeries = seriesName.trim();
    const trimmedKey = seriesKey.trim();
    const trimmedAuthor = author.trim();
    const currentRetry = retrySeq;
    const headers = profileHeaders;
    void currentRetry;

    if (!open || (!trimmedSeries && !trimmedKey)) {
      loading = false;
      error = "";
      return;
    }

    const controller = new AbortController();
    const requestEpoch = modalSessionEpoch;
    loading = true;
    error = "";
    loadMoreError = "";
    shortlistError = "";

    const params = new URLSearchParams();
    if (trimmedSeries) params.set("series", trimmedSeries);
    if (trimmedKey) params.set("key", trimmedKey);
    if (trimmedAuthor) params.set("author", trimmedAuthor);
    params.set("offset", "0");
    params.set("limit", "20");

    void fetch(`/api/series/backlist?${params.toString()}`, {
      headers,
      signal: controller.signal,
    })
      .then(async (response) => {
        const payload = (await response.json().catch(() => null)) as
          | (SeriesBacklistResponse & { message?: string })
          | null;
        if (!response.ok) {
          const message =
            payload && typeof payload.message === "string" && payload.message.trim()
              ? payload.message
              : "Open Library series backlist could not be loaded.";
          throw new Error(message);
        }
        if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
        const data = payload as SeriesBacklistResponse;
        works = Array.isArray(data.works) ? data.works : [];
        totalWorks = typeof data.total_works === "number" ? data.total_works : 0;
        hasMore = Boolean(data.has_more);
        nextOffset = typeof data.next_offset === "number" ? data.next_offset : null;
        responseSeries = typeof data.series === "string" ? data.series : "";
        responseAuthor = typeof data.author === "string" ? data.author : "";
        responseMissingVolumes = Array.isArray(data.missing_volumes)
          ? data.missing_volumes
          : [];
        loading = false;
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
        error =
          err instanceof Error && err.message.trim()
            ? err.message
            : "Open Library series backlist could not be loaded.";
        loading = false;
      });

    return () => {
      controller.abort();
    };
  });

  function retryLoad() {
    retrySeq += 1;
  }

  async function loadMoreWorks() {
    if (loadingMore || !hasMore || nextOffset === null) return;
    const trimmedSeries = seriesName.trim();
    const trimmedKey = seriesKey.trim();
    const trimmedAuthor = author.trim();
    if (!trimmedSeries && !trimmedKey) return;

    loadMoreController?.abort();
    const controller = new AbortController();
    loadMoreController = controller;
    const requestEpoch = modalSessionEpoch;
    loadingMore = true;
    loadMoreError = "";

    const params = new URLSearchParams();
    if (trimmedSeries) params.set("series", trimmedSeries);
    if (trimmedKey) params.set("key", trimmedKey);
    if (trimmedAuthor) params.set("author", trimmedAuthor);
    params.set("offset", String(nextOffset));
    params.set("limit", "20");

    try {
      const response = await fetch(`/api/series/backlist?${params.toString()}`, {
        headers: profileHeaders,
        signal: controller.signal,
      });
      const payload = (await response.json().catch(() => null)) as
        | (SeriesBacklistResponse & { message?: string })
        | null;
      if (!response.ok) {
        const message =
          payload && typeof payload.message === "string" && payload.message.trim()
            ? payload.message
            : "More Open Library works could not be loaded.";
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const data = payload as SeriesBacklistResponse;
      const incoming = Array.isArray(data.works) ? data.works : [];
      const seen = new Set(works.map((item) => item.work_id));
      const merged = [...works];
      for (const item of incoming) {
        if (!seen.has(item.work_id)) {
          seen.add(item.work_id);
          merged.push(item);
        }
      }
      works = merged;
      totalWorks = typeof data.total_works === "number" ? data.total_works : totalWorks;
      hasMore = Boolean(data.has_more);
      nextOffset = typeof data.next_offset === "number" ? data.next_offset : null;
      loadingMore = false;
    } catch (err: unknown) {
      if (controller.signal.aborted) return;
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      loadMoreError =
        err instanceof Error && err.message.trim()
          ? err.message
          : "More Open Library works could not be loaded.";
      loadingMore = false;
    }
  }

  async function shortlistWork(work: SeriesBacklistWorkItem) {
    if (shortlistPending[work.work_id]) return;
    const requestEpoch = modalSessionEpoch;
    shortlistPending = {
      ...shortlistPending,
      [work.work_id]: true,
    };
    shortlistError = "";

    try {
      const response = await fetch("/api/series/backlist/shortlist", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          title: work.title,
          author: work.author || resolvedAuthor || "Unknown author",
          work_id: work.work_id,
          first_publication_year: work.first_publication_year,
          series_name: work.series_name || resolvedSeriesName,
          series_volume: work.series_volume,
        }),
      });
      const payload = (await response.json().catch(() => null)) as
        | (SeriesBacklistShortlistResponse & { message?: string; detail?: string })
        | null;
      if (!response.ok || !payload?.candidate) {
        const message =
          (payload && typeof payload.message === "string" && payload.message.trim()) ||
          (payload && typeof payload.detail === "string" && payload.detail.trim()) ||
          "Book could not be added to your Shortlist.";
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;

      const savedCandidate = payload.candidate;
      const previousLocalStatus = work.local_status;
      const previousLocalCandidateId = work.local_candidate_id;

      works = works.map((item) =>
        item.work_id === work.work_id
          ? {
              ...item,
              local_status: "shortlist",
              local_candidate_id: savedCandidate.id,
            }
          : item,
      );

      const alreadyShortlisted = Boolean(payload.already_shortlisted);
      const decisionId =
        typeof payload.decision_id === "number" &&
        Number.isInteger(payload.decision_id) &&
        payload.decision_id > 0
          ? payload.decision_id
          : undefined;
      const previousStatus =
        typeof payload.previous_status === "string" && payload.previous_status.trim()
          ? payload.previous_status.trim()
          : undefined;

      if (!alreadyShortlisted && decisionId !== undefined) {
        recentlyShortlisted = {
          ...recentlyShortlisted,
          [work.work_id]: {
            workId: work.work_id,
            candidateId: savedCandidate.id,
            decisionId,
            previousStatus: previousStatus ?? "new",
            previousLocalStatus,
            previousLocalCandidateId,
          },
        };
      }
      onShortlistChanged?.();

      await tick();
      if (
        open &&
        requestEpoch === modalSessionEpoch &&
        typeof document !== "undefined"
      ) {
        const active = document.activeElement;
        const dialogEl = modalContentEl?.closest("dialog");
        const focusInsideDialog = Boolean(
          active &&
            (dialogEl
              ? dialogEl.contains(active) && active !== dialogEl
              : modalContentEl?.contains(active)),
        );
        if (!focusInsideDialog) {
          const undoBtn = modalContentEl?.querySelector<HTMLElement>(
            `[data-series-backlist-undo="${CSS.escape(work.work_id)}"]`,
          );
          (undoBtn ?? closeButton)?.focus({ preventScroll: true });
        }
      }
    } catch (err: unknown) {
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const message =
        err instanceof Error && err.message.trim()
          ? err.message
          : "Book could not be added to your Shortlist.";
      shortlistError = message;
      announceActionError?.(message);
    } finally {
      if (modalInstanceOpen && requestEpoch === modalSessionEpoch) {
        const nextPending = { ...shortlistPending };
        delete nextPending[work.work_id];
        shortlistPending = nextPending;
      }
    }
  }

  async function undoShortlist(
    work: SeriesBacklistWorkItem,
    recent: RecentlyShortlistedSeriesWork,
  ) {
    if (undoPending[work.work_id]) return;
    const requestEpoch = modalSessionEpoch;
    undoPending = {
      ...undoPending,
      [work.work_id]: true,
    };
    shortlistError = "";

    try {
      const response = await fetch("/api/recommendations/bulk-undo", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          decisions: [{ id: recent.candidateId, decision_id: recent.decisionId }],
        }),
      });
      const payload = (await response.json().catch(() => null)) as {
        items?: Array<Record<string, unknown>>;
        message?: string;
        detail?: string;
      } | null;
      if (!response.ok) {
        const message =
          (payload && typeof payload.message === "string" && payload.message.trim()) ||
          (payload && typeof payload.detail === "string" && payload.detail.trim()) ||
          "Shortlist action could not be undone.";
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;

      const firstItem = Array.isArray(payload?.items)
        ? payload.items.find(
            (entry) =>
              entry &&
              typeof entry === "object" &&
              Number(entry.id) === recent.candidateId,
          ) ?? payload.items[0]
        : undefined;
      const restoredStatus =
        firstItem && typeof firstItem.status === "string" && firstItem.status.trim()
          ? firstItem.status.trim()
          : recent.previousStatus;

      const hiddenFromDiscover =
        restoredStatus === "recommended" && recent.previousLocalStatus === "unread";
      const nextLocalStatus = hiddenFromDiscover
        ? "unread"
        : mapRestoredStatusToLocalStatus(restoredStatus);
      const nextLocalCandidateId =
        nextLocalStatus === "unread" ? null : recent.candidateId;

      works = works.map((item) =>
        item.work_id === recent.workId
          ? {
              ...item,
              local_status: nextLocalStatus,
              local_candidate_id: nextLocalCandidateId,
            }
          : item,
      );
      const nextRecent = { ...recentlyShortlisted };
      delete nextRecent[recent.workId];
      recentlyShortlisted = nextRecent;
      onShortlistChanged?.();

      await tick();
      if (
        open &&
        requestEpoch === modalSessionEpoch &&
        typeof document !== "undefined"
      ) {
        const active = document.activeElement;
        const dialogEl = modalContentEl?.closest("dialog");
        const focusInsideDialog = Boolean(
          active &&
            (dialogEl
              ? dialogEl.contains(active) && active !== dialogEl
              : modalContentEl?.contains(active)),
        );
        if (!focusInsideDialog) {
          const shortlistBtn = modalContentEl?.querySelector<HTMLElement>(
            `[data-series-backlist-shortlist="${CSS.escape(work.work_id)}"]`,
          );
          (shortlistBtn ?? closeButton)?.focus({ preventScroll: true });
        }
      }
    } catch (err: unknown) {
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const message =
        err instanceof Error && err.message.trim()
          ? err.message
          : "Shortlist action could not be undone.";
      shortlistError = message;
      announceActionError?.(message);
    } finally {
      if (modalInstanceOpen && requestEpoch === modalSessionEpoch) {
        const nextPending = { ...undoPending };
        delete nextPending[work.work_id];
        undoPending = nextPending;
      }
    }
  }
</script>

<ModalDialog
  {open}
  ariaLabelledby="series-backlist-modal-title"
  {opener}
  {fallback}
  {onClose}
  class="card w-[min(46rem,calc(100vw-1.5rem))] preset-filled-surface-100-900 p-5 shadow-2xl sm:p-6"
>
  <div
    bind:this={modalContentEl}
    data-series-backlist-modal={seriesKey || resolvedSeriesName}
    class="flex flex-col gap-4"
  >
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="text-xs font-semibold uppercase tracking-[0.16em] text-surface-700-300">
          Series backlist
        </p>
        <h2
          id="series-backlist-modal-title"
          class="text-reflow mt-0.5 text-xl font-semibold text-surface-950-50 sm:text-2xl"
        >
          {resolvedSeriesName}
        </h2>
        {#if resolvedAuthor}
          <p
            data-series-backlist-author
            class="mt-0.5 text-sm text-surface-700-300"
          >
            by {resolvedAuthor}
          </p>
        {/if}
        {#if effectiveMissingVolumes.length > 0}
          <div
            data-series-backlist-missing-pills
            class="mt-2 flex flex-wrap items-center gap-1.5"
          >
            {#each effectiveMissingVolumes as missingVol (missingVol)}
              <span
                data-series-backlist-missing-pill={missingVol}
                class="badge badge-sm preset-tonal-warning tabular-nums"
              >
                Missing #{missingVol}
              </span>
            {/each}
          </div>
        {/if}
      </div>
      <button
        type="button"
        bind:this={closeButton}
        data-series-backlist-close
        class="btn btn-icon btn-sm focus-ring min-h-10 min-w-10 shrink-0 preset-tonal-surface"
        aria-label={`Close ${resolvedSeriesName} series backlist`}
        onclick={onClose}
      >
        <X size={16} aria-hidden="true" />
      </button>
    </div>

    <section
      aria-labelledby="series-backlist-works-heading"
      data-series-backlist-section
      class="border-t border-surface-300-700/40 pt-4"
    >
      <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3
          id="series-backlist-works-heading"
          class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
        >
          <Library size={15} aria-hidden="true" />
          <span>Open Library installments</span>
          {#if !loading && !error && works.length > 0}
            <span
              class="badge badge-sm preset-tonal-primary tabular-nums"
              data-series-backlist-unread-count
            >
              {unreadCount} unread
            </span>
          {/if}
        </h3>
        <div
          role="group"
          aria-label={`Sort ${resolvedSeriesName} installments`}
          class="inline-flex flex-wrap items-center gap-1"
        >
          <button
            type="button"
            data-series-backlist-sort-volume
            aria-pressed={sortMode === "volume"}
            class={`btn btn-xs btn-reflow focus-ring min-h-9 ${
              sortMode === "volume"
                ? "preset-tonal-primary font-semibold"
                : "preset-tonal-surface"
            }`}
            onclick={() => (sortMode = "volume")}
          >
            Volume order
          </button>
          <button
            type="button"
            data-series-backlist-sort-publication
            aria-pressed={sortMode === "publication"}
            class={`btn btn-xs btn-reflow focus-ring min-h-9 ${
              sortMode === "publication"
                ? "preset-tonal-primary font-semibold"
                : "preset-tonal-surface"
            }`}
            onclick={() => (sortMode = "publication")}
          >
            Publication year
          </button>
        </div>
      </div>

      {#if shortlistError}
        <div class="mb-3" data-series-backlist-shortlist-error>
          <InlineAlert message={shortlistError} size="sm" />
        </div>
      {/if}

      {#if loading}
        <div
          data-series-backlist-loading
          aria-busy="true"
          class="flex items-center gap-2 rounded-container bg-surface-500/10 p-3 text-xs text-surface-700-300"
        >
          <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
          <span>Checking Open Library for {resolvedSeriesName}…</span>
        </div>
      {:else if error}
        <div
          data-series-backlist-error
          class="flex flex-col items-start gap-2.5 rounded-container bg-surface-500/10 p-3"
        >
          <InlineAlert message={error} size="sm" />
          <button
            type="button"
            data-series-backlist-retry
            class="btn btn-xs btn-reflow focus-ring min-h-9 px-3 text-xs preset-tonal-primary"
            onclick={retryLoad}
          >
            <RefreshCw size={12} aria-hidden="true" />
            <span>Retry</span>
          </button>
        </div>
      {:else if orderedWorks.length === 0 && !hasMore}
        <div data-series-backlist-empty class="space-y-3">
          <p class="text-xs text-surface-700-300">
            No matching Open Library installments were found for {resolvedSeriesName}.
          </p>
          {#if localEntries.length > 0}
            <div
              data-series-backlist-local-fallback
              class="rounded-container border border-surface-300-700/40 bg-surface-500/5 p-3"
            >
              <p class="mb-2 text-xs font-semibold text-surface-800-200">
                Your local series entries ({localEntries.length})
              </p>
              <ol class="space-y-1.5">
                {#each localEntries as entry, idx (`${entry.status}-${entry.volume ?? "unnumbered"}-${entry.title}-${idx}`)}
                  <li class="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <span class="min-w-0 flex-1">
                      {#if entry.volume}
                        <span class="mr-1.5 font-semibold text-surface-800-200 tabular-nums">
                          #{entry.volume}
                        </span>
                      {/if}
                      <span class="text-reflow font-medium text-surface-950-50">
                        {entry.title}
                      </span>
                    </span>
                    <span
                      class={`badge badge-sm ${
                        entry.status === "read"
                          ? "preset-tonal-success"
                          : "preset-tonal-surface"
                      }`}
                    >
                      {entry.status === "read" ? "Read" : "Unread"}
                    </span>
                  </li>
                {/each}
              </ol>
            </div>
          {/if}
        </div>
      {:else}
        {#if orderedWorks.length === 0}
          <p class="text-xs text-surface-700-300">
            No installments in these results yet. Load more to keep looking.
          </p>
        {/if}
        <ol class="space-y-2" data-series-backlist-list>
          {#each orderedWorks as work (work.work_id)}
            {const isSaving = $derived(Boolean(shortlistPending[work.work_id]))}
            {const recentShortlist = $derived(recentlyShortlisted[work.work_id] ?? null)}
            {const isUndoing = $derived(Boolean(undoPending[work.work_id]))}
            {const roleText = $derived(formatRoleLabel(work.series_role))}
            <li
              data-series-backlist-work-id={work.work_id}
              data-series-backlist-status={work.local_status}
              class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
            >
              <div class="min-w-0 flex-1">
                <p class="text-reflow text-sm font-medium text-surface-950-50">
                  {#if work.series_volume}
                    <span
                      data-series-backlist-volume
                      class="mr-1.5 font-semibold text-surface-800-200 tabular-nums"
                    >
                      #{work.series_volume}
                    </span>
                  {/if}
                  <span data-series-backlist-title>{work.title}</span>
                </p>
                <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                  {#if work.first_publication_year !== null}
                    <span class="tabular-nums" data-series-backlist-year>
                      {work.first_publication_year}
                    </span>
                  {/if}
                  {#if roleText}
                    <span
                      data-series-backlist-role={work.series_role ?? ""}
                      class={`badge badge-sm ${roleBadgeClass(work.series_role)}`}
                    >
                      {roleText}
                    </span>
                  {/if}
                  {#if work.fills_missing_volume && work.local_status !== "read"}
                    <span
                      data-series-backlist-fills-gap={work.work_id}
                      class="badge badge-sm preset-tonal-warning"
                    >
                      Fills gap
                    </span>
                  {/if}
                  {#if work.local_status !== "unread"}
                    <span
                      data-series-backlist-local-badge={work.local_status}
                      class={`badge badge-sm ${localStatusBadgeClass(work.local_status)}`}
                    >
                      {formatLocalStatus(work.local_status)}
                    </span>
                  {/if}
                </div>
              </div>
              {#if work.local_status === "unread"}
                <div class="flex shrink-0 items-center">
                  <button
                    type="button"
                    data-series-backlist-shortlist={work.work_id}
                    aria-label={`Shortlist ${work.title}`}
                    aria-disabled={isSaving || undefined}
                    aria-busy={isSaving}
                    class="btn btn-xs btn-reflow focus-ring min-h-9 px-2.5 text-xs preset-filled-primary-500"
                    onclick={() => void shortlistWork(work)}
                  >
                    {#if isSaving}
                      <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                    {:else}
                      <Bookmark size={13} aria-hidden="true" />
                    {/if}
                    <span>Shortlist</span>
                  </button>
                </div>
              {:else if work.local_status === "shortlist" && recentShortlist}
                <div class="flex shrink-0 items-center">
                  <button
                    type="button"
                    data-series-backlist-undo={work.work_id}
                    aria-label={`Undo shortlisting ${work.title}`}
                    aria-disabled={isUndoing || undefined}
                    aria-busy={isUndoing}
                    class="btn btn-xs btn-reflow focus-ring min-h-9 px-2.5 text-xs preset-tonal-primary"
                    onclick={() => void undoShortlist(work, recentShortlist)}
                  >
                    {#if isUndoing}
                      <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                    {:else}
                      <RotateCcw size={13} aria-hidden="true" />
                    {/if}
                    <span>Undo</span>
                  </button>
                </div>
              {/if}
            </li>
          {/each}
        </ol>

        {#if loadMoreError}
          <div class="mt-2" data-series-backlist-load-more-error>
            <InlineAlert message={loadMoreError} size="sm" />
          </div>
        {/if}

        {#if hasMore}
          <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
            <button
              type="button"
              data-series-backlist-load-more
              aria-disabled={loadingMore || undefined}
              aria-busy={loadingMore}
              class="btn btn-xs btn-reflow focus-ring min-h-9 px-3 text-xs preset-tonal-surface"
              onclick={() => void loadMoreWorks()}
            >
              {#if loadingMore}
                <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                <span>Loading more…</span>
              {:else}
                <span>Load more works</span>
              {/if}
            </button>
            {#if totalWorks > orderedWorks.length}
              <span class="text-xs text-surface-700-300 tabular-nums">
                Showing {orderedWorks.length} of {totalWorks}
              </span>
            {/if}
          </div>
        {/if}
      {/if}
    </section>
  </div>
</ModalDialog>
