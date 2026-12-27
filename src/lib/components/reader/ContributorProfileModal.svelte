<script lang="ts">
  import { tick } from "svelte";
  import {
    BookOpen,
    Bookmark,
    Calendar,
    Filter,
    Headphones,
    Languages,
    Pencil,
    RefreshCw,
    X,
  } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import StarRatingBadge from "#lib/components/StarRatingBadge.svelte";
  import {
    MAX_ENTITY_NOTE_LENGTH,
    parseEntityNote,
  } from "#lib/reading-history-quotes.js";
  import type {
    ContributorRole,
    ContributorSummaryCandidateItem,
    ContributorSummaryResponse,
  } from "../../../routes/api/contributors/summary/+server.js";

  let {
    open = false,
    role = "narrator",
    name = "",
    contributorKey = null,
    opener = undefined,
    fallback = undefined,
    profileHeaders = {},
    announceActionError = undefined,
    onFilterCurrentTab = undefined,
    onFilterInView = undefined,
    onClose,
  }: {
    open?: boolean;
    role?: ContributorRole;
    name?: string;
    contributorKey?: string | null;
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    profileHeaders?: Record<string, string>;
    announceActionError?: (message: string) => void;
    onFilterCurrentTab?: (contributorName: string) => void;
    onFilterInView?: (
      target: "discover" | "saved" | "decisions" | "history",
      contributorName: string,
    ) => void;
    onClose: () => void;
  } = $props();

  let loading = $state(false);
  let error = $state("");
  let summary = $state<ContributorSummaryResponse | null>(null);
  let noteEditing = $state(false);
  let noteDraft = $state("");
  let noteSaving = $state(false);
  let noteError = $state("");
  let retrySeq = $state(0);
  let modalInstanceOpen = false;
  let modalSessionEpoch = 0;
  let modalContentEl = $state<HTMLDivElement | null>(null);
  let closeButton = $state<HTMLButtonElement | null>(null);

  const resolvedRole = $derived<ContributorRole>(summary?.role ?? role);
  const roleLabel = $derived(
    resolvedRole === "translator" ? "Translator" : "Narrator",
  );
  const roleLower = $derived(
    resolvedRole === "translator" ? "translator" : "narrator",
  );
  const resolvedName = $derived(
    summary?.display_name?.trim() ||
      name.trim() ||
      contributorKey?.trim() ||
      roleLabel,
  );
  const resolvedKey = $derived(
    summary?.canonical_key?.trim() || contributorKey?.trim().toLowerCase() || "",
  );

  const totalBookCount = $derived(
    summary
      ? summary.read.length +
          summary.shortlist.length +
          summary.discover.length +
          summary.past_decisions.length
      : 0,
  );

  $effect(() => {
    const isOpen = open;
    const currentRole = role;
    const trimmedName = name.trim();
    const trimmedKey = contributorKey?.trim() ?? "";
    void currentRole;
    void trimmedName;
    void trimmedKey;
    modalSessionEpoch += 1;
    modalInstanceOpen = isOpen;
    noteEditing = false;
    noteDraft = "";
    noteSaving = false;
    noteError = "";
    return () => {
      modalInstanceOpen = false;
    };
  });

  $effect(() => {
    const currentRole = role;
    const trimmedName = name.trim();
    const trimmedKey = contributorKey?.trim() ?? "";
    const currentRetry = retrySeq;
    const headers = profileHeaders;
    void currentRetry;

    if (!open || (!trimmedName && !trimmedKey)) {
      loading = false;
      error = "";
      return;
    }

    const controller = new AbortController();
    loading = true;
    error = "";

    const params = new URLSearchParams({ role: currentRole });
    if (trimmedName) params.set("name", trimmedName);
    if (trimmedKey) params.set("key", trimmedKey);

    void fetch(`/api/contributors/summary?${params.toString()}`, {
      headers,
      signal: controller.signal,
    })
      .then(async (response) => {
        const payload = await response.json().catch(() => null);
        if (!response.ok) {
          const message =
            payload &&
            typeof payload.message === "string" &&
            payload.message.trim()
              ? payload.message
              : "Contributor profile could not be loaded.";
          throw new Error(message);
        }
        summary = payload as ContributorSummaryResponse;
        loading = false;
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        error =
          err instanceof Error && err.message.trim()
            ? err.message
            : "Contributor profile could not be loaded.";
        loading = false;
      });

    return () => {
      controller.abort();
    };
  });

  function retryLoad() {
    retrySeq += 1;
  }

  async function openNoteEditor() {
    if (noteSaving) return;
    noteDraft = summary?.note ?? "";
    noteError = "";
    noteEditing = true;
    await tick();
    if (typeof document !== "undefined") {
      document.getElementById("contributor-modal-note-input")?.focus();
    }
  }

  async function cancelNoteEditor() {
    if (noteSaving) return;
    noteEditing = false;
    noteError = "";
    await tick();
    if (typeof document !== "undefined") {
      modalContentEl
        ?.querySelector<HTMLElement>("[data-contributor-modal-note-edit]")
        ?.focus({ preventScroll: true });
    }
  }

  async function saveNote(nextRawNote?: string) {
    if (noteSaving || !summary) return;
    const rawValue = nextRawNote !== undefined ? nextRawNote : noteDraft;
    const parsed = parseEntityNote(rawValue);
    if (!parsed.ok) {
      noteError = parsed.message;
      await tick();
      document.getElementById("contributor-modal-note-input")?.focus();
      return;
    }

    const requestEpoch = modalSessionEpoch;
    const entityKey = resolvedKey || resolvedName;
    noteSaving = true;
    noteError = "";

    try {
      const response = await fetch("/api/entity-notes", {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          entity_type: resolvedRole,
          entity_key: entityKey,
          display_name: resolvedName,
          note: parsed.value,
        }),
      });
      const payload = (await response.json().catch(() => null)) as {
        note?: string;
        updated_at?: string | null;
        message?: string;
        detail?: string;
      } | null;
      if (!response.ok) {
        const message =
          (payload &&
            typeof payload.message === "string" &&
            payload.message.trim()) ||
          (payload &&
            typeof payload.detail === "string" &&
            payload.detail.trim()) ||
          `${roleLabel} note could not be saved.`;
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const savedNote =
        typeof payload?.note === "string" ? payload.note : parsed.value;
      const savedUpdatedAt =
        typeof payload?.updated_at === "string" ? payload.updated_at : null;
      summary = {
        ...summary,
        note: savedNote,
        note_updated_at: savedUpdatedAt,
      };
      noteDraft = savedNote;
      noteEditing = false;
      noteSaving = false;
      await tick();
      modalContentEl
        ?.querySelector<HTMLElement>("[data-contributor-modal-note-edit]")
        ?.focus({ preventScroll: true });
    } catch (err: unknown) {
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const message =
        err instanceof Error && err.message.trim()
          ? err.message
          : `${roleLabel} note could not be saved.`;
      noteError = message;
      announceActionError?.(message);
      noteSaving = false;
    }
  }

  function formatPastDecisionStatus(status: string): string {
    if (status === "maybe_later") return "Snoozed";
    if (status === "dnf") return "Did not finish";
    if (status === "rejected") return "Passed";
    return status;
  }

  function formatReleaseDate(item: ContributorSummaryCandidateItem): string | null {
    if (item.release_date && item.date_kind !== "source") {
      return item.release_date;
    }
    if (item.first_publication_year) {
      return String(item.first_publication_year);
    }
    return null;
  }

  function handleFilterCurrentTab() {
    if (!onFilterCurrentTab) return;
    onFilterCurrentTab(resolvedName);
    onClose();
  }

  function handleFilterBucket(
    target: "discover" | "saved" | "decisions" | "history",
  ) {
    if (!onFilterInView) return;
    onFilterInView(target, resolvedName);
    onClose();
  }
</script>

<ModalDialog
  {open}
  ariaLabelledby="contributor-profile-modal-title"
  {opener}
  {fallback}
  {onClose}
  class="card w-[min(46rem,calc(100vw-1.5rem))] preset-filled-surface-100-900 p-5 shadow-2xl sm:p-6"
>
  <div
    bind:this={modalContentEl}
    data-contributor-profile-modal={resolvedRole}
    class="flex flex-col gap-4"
  >
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <span
            data-contributor-role-badge
            class="badge badge-sm preset-tonal-secondary inline-flex items-center gap-1 text-xs font-semibold"
          >
            {#if resolvedRole === "translator"}
              <Languages size={12} aria-hidden="true" />
            {:else}
              <Headphones size={12} aria-hidden="true" />
            {/if}
            <span>{roleLabel}</span>
          </span>
        </div>
        <h2
          id="contributor-profile-modal-title"
          class="text-reflow mt-1 text-xl font-semibold text-surface-950-50 sm:text-2xl"
        >
          {resolvedName}
        </h2>
        {#if summary}
          <div class="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
            <span
              class="badge badge-sm preset-tonal-success tabular-nums"
              data-contributor-summary-read-count
            >
              {summary.read_count} read
            </span>
            {#if summary.average_rating !== null}
              <span
                class="badge badge-sm preset-tonal-surface tabular-nums"
                data-contributor-summary-avg-rating
              >
                {summary.average_rating.toFixed(1)} ★ avg
              </span>
            {/if}
            {#if summary.counts.shortlist > 0}
              <span
                class="badge badge-sm preset-tonal-secondary tabular-nums"
                data-contributor-summary-shortlist-count
              >
                {summary.counts.shortlist} shortlist
              </span>
            {/if}
            {#if summary.counts.discover > 0}
              <span
                class="badge badge-sm preset-tonal-primary tabular-nums"
                data-contributor-summary-discover-count
              >
                {summary.counts.discover} discover
              </span>
            {/if}
            {#if summary.counts.past_decisions > 0}
              <span
                class="badge badge-sm preset-tonal-surface tabular-nums"
                data-contributor-summary-decisions-count
              >
                {summary.counts.past_decisions} past decisions
              </span>
            {/if}
          </div>
        {/if}
      </div>
      <button
        type="button"
        bind:this={closeButton}
        data-contributor-modal-close
        class="btn btn-icon btn-sm focus-ring min-h-10 min-w-10 shrink-0 preset-tonal-surface"
        aria-label={`Close ${roleLower} profile`}
        onclick={onClose}
      >
        <X size={16} aria-hidden="true" />
      </button>
    </div>

    {#if onFilterCurrentTab}
      <div class="flex flex-wrap items-center gap-2 border-y border-surface-300-700/40 py-2.5">
        <button
          type="button"
          data-contributor-modal-filter-tab
          class="btn btn-sm focus-ring min-h-10 px-3 text-xs preset-tonal-surface"
          onclick={handleFilterCurrentTab}
        >
          <Filter size={14} aria-hidden="true" />
          <span>Filter current tab</span>
        </button>
      </div>
    {/if}

    {#if loading}
      <div
        data-contributor-modal-loading
        aria-busy="true"
        class="flex min-h-40 items-center justify-center gap-3 rounded-lg preset-tonal-surface p-6 text-sm text-surface-700-300"
      >
        <RefreshCw size={16} class="animate-spin" aria-hidden="true" />
        <span>Loading {roleLower} profile…</span>
      </div>
    {:else if error}
      <div
        data-contributor-modal-error
        class="flex flex-col items-start gap-3 rounded-lg preset-tonal-surface p-4"
      >
        <InlineAlert message={error} />
        <button
          type="button"
          data-contributor-modal-retry
          class="btn btn-sm focus-ring min-h-10 preset-filled-primary-500"
          onclick={retryLoad}
        >
          <RefreshCw size={14} aria-hidden="true" />
          <span>Try again</span>
        </button>
      </div>
    {:else if summary}
      <div class="flex flex-col gap-5">
        <!-- Personal contributor note -->
        <section
          aria-labelledby="contributor-modal-note-heading"
          data-contributor-modal-note-section
          class="rounded-container bg-surface-500/10 p-3.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3
              id="contributor-modal-note-heading"
              class="text-xs font-semibold text-surface-700-300"
            >
              {roleLabel} note
            </h3>
            {#if !noteEditing}
              <button
                type="button"
                data-contributor-modal-note-edit
                aria-label={summary.note?.trim()
                  ? `Edit ${roleLower} note for ${resolvedName}`
                  : `Add ${roleLower} note for ${resolvedName}`}
                class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                onclick={() => void openNoteEditor()}
              >
                <Pencil size={12} aria-hidden="true" />
                <span>{summary.note?.trim() ? "Edit note" : "Add note"}</span>
              </button>
            {/if}
          </div>
          {#if noteEditing}
            <form
              novalidate
              data-contributor-modal-note-form
              aria-label={`Personal ${roleLower} note for ${resolvedName}`}
              class="mt-2.5 space-y-2"
              onsubmit={(event) => {
                event.preventDefault();
                void saveNote();
              }}
            >
              <label for="contributor-modal-note-input" class="sr-only">
                Personal {roleLower} note for {resolvedName}
              </label>
              <textarea
                id="contributor-modal-note-input"
                data-contributor-modal-note-input
                rows="3"
                maxlength={MAX_ENTITY_NOTE_LENGTH}
                placeholder={resolvedRole === "translator"
                  ? "Prose style, fidelity impressions, or favorite translated editions…"
                  : "Pacing, character voices, or audiobook impressions…"}
                value={noteDraft}
                readonly={noteSaving}
                aria-busy={noteSaving}
                oninput={(event) => {
                  if (noteSaving) return;
                  noteDraft = (event.currentTarget as HTMLTextAreaElement).value;
                  noteError = "";
                }}
                onkeydown={(event) => {
                  if (event.key === "Escape" && !noteSaving) {
                    event.preventDefault();
                    void cancelNoteEditor();
                  }
                }}
                class="textarea w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
              ></textarea>
              {#if noteError}
                <div data-contributor-modal-note-error>
                  <InlineAlert message={noteError} size="sm" />
                </div>
              {/if}
              <div class="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  data-contributor-modal-note-save
                  aria-disabled={noteSaving || undefined}
                  aria-busy={noteSaving}
                  class="btn btn-xs focus-ring min-h-8 px-3 text-xs preset-filled-primary-500"
                >
                  {#if noteSaving}
                    <RefreshCw size={12} class="animate-spin" aria-hidden="true" />
                  {/if}
                  <span>Save note</span>
                </button>
                {#if summary.note?.trim()}
                  <button
                    type="button"
                    data-contributor-modal-note-clear
                    aria-disabled={noteSaving || undefined}
                    aria-busy={noteSaving}
                    class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-error"
                    onclick={() => void saveNote("")}
                  >
                    Clear note
                  </button>
                {/if}
                <button
                  type="button"
                  data-contributor-modal-note-cancel
                  aria-disabled={noteSaving || undefined}
                  class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                  onclick={() => void cancelNoteEditor()}
                >
                  Cancel
                </button>
              </div>
            </form>
          {:else if summary.note?.trim()}
            <p
              data-contributor-modal-note-text
              class="text-reflow mt-2 whitespace-pre-wrap text-xs leading-5 text-surface-900-100"
            >
              {summary.note}
            </p>
          {:else}
            <p
              data-contributor-modal-note-empty
              class="mt-1.5 text-xs text-surface-700-300"
            >
              No personal note yet. Save impressions for {resolvedName} to see them across tabs.
            </p>
          {/if}
        </section>

        {#if totalBookCount === 0}
          <div
            data-contributor-modal-empty
            class="rounded-lg preset-tonal-surface p-6 text-center text-sm text-surface-700-300"
          >
            No books {resolvedRole === "translator" ? "translated" : "narrated"} by
            <strong class="font-semibold text-surface-950-50">{resolvedName}</strong>
            were found across your Reading History, Shortlist, Discover, or Past Decisions yet.
          </div>
        {:else}
          <!-- Reading History -->
          <section
            aria-labelledby="contributor-bucket-read-heading"
            data-contributor-bucket="read"
          >
            <div class="mb-2 flex items-center justify-between gap-2">
              <h3
                id="contributor-bucket-read-heading"
                class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
              >
                <BookOpen size={15} aria-hidden="true" />
                <span>Reading History</span>
                <span class="badge badge-sm preset-tonal-success tabular-nums">
                  {summary.read.length}
                </span>
              </h3>
              {#if onFilterInView && summary.read.length > 0}
                <button
                  type="button"
                  data-contributor-bucket-filter="history"
                  class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                  onclick={() => handleFilterBucket("history")}
                >
                  Filter History
                </button>
              {/if}
            </div>
            {#if summary.read.length > 0}
              <ul class="space-y-2">
                {#each summary.read as item (item.id)}
                  <li
                    class="flex flex-wrap items-start justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                  >
                    <div class="min-w-0 flex-1">
                      <p class="text-reflow text-sm font-medium text-surface-950-50">
                        {item.title}
                      </p>
                      {#if item.author}
                        <p class="text-reflow text-xs text-surface-700-300">
                          {item.author}
                        </p>
                      {/if}
                      <div
                        class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300"
                      >
                        {#if item.series_label}
                          <span class="badge badge-sm preset-tonal-surface tabular-nums">
                            {item.series_label}
                          </span>
                        {/if}
                        {#if item.read_at}
                          <span class="tabular-nums">Read {item.read_at}</span>
                        {/if}
                        {#if item.exclude_from_recommendations}
                          <span
                            class="badge badge-sm border border-warning-500/40 preset-tonal-warning"
                          >
                            Excluded from recs
                          </span>
                        {/if}
                      </div>
                    </div>
                    <div class="shrink-0">
                      {#if item.rating !== null && item.rating > 0}
                        <StarRatingBadge rating={item.rating} />
                      {:else}
                        <span class="badge badge-sm preset-tonal-surface">Unrated</span>
                      {/if}
                    </div>
                  </li>
                {/each}
              </ul>
            {:else}
              <p class="text-xs text-surface-700-300">No read books recorded yet.</p>
            {/if}
          </section>

          <!-- Shortlist -->
          <section
            aria-labelledby="contributor-bucket-shortlist-heading"
            data-contributor-bucket="shortlist"
          >
            <div class="mb-2 flex items-center justify-between gap-2">
              <h3
                id="contributor-bucket-shortlist-heading"
                class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
              >
                <Bookmark size={15} aria-hidden="true" />
                <span>Shortlist</span>
                <span class="badge badge-sm preset-tonal-secondary tabular-nums">
                  {summary.shortlist.length}
                </span>
              </h3>
              {#if onFilterInView && summary.shortlist.length > 0}
                <button
                  type="button"
                  data-contributor-bucket-filter="saved"
                  class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                  onclick={() => handleFilterBucket("saved")}
                >
                  Filter Shortlist
                </button>
              {/if}
            </div>
            {#if summary.shortlist.length > 0}
              <ul class="space-y-2">
                {#each summary.shortlist as book (book.id)}
                  {@const releaseText = formatReleaseDate(book)}
                  <li
                    data-contributor-book-id={book.id}
                    class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                  >
                    <div class="min-w-0 flex-1">
                      <p class="text-reflow text-sm font-medium text-surface-950-50">
                        {book.title}
                      </p>
                      {#if book.author}
                        <p class="text-reflow text-xs text-surface-700-300">
                          {book.author}
                        </p>
                      {/if}
                      <div
                        class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300"
                      >
                        {#if book.release_status === "upcoming"}
                          <span
                            class="badge badge-sm preset-tonal-secondary inline-flex items-center gap-1"
                          >
                            <Calendar size={12} aria-hidden="true" />
                            <span>Upcoming{releaseText ? ` · ${releaseText}` : ""}</span>
                          </span>
                        {:else if releaseText}
                          <span class="tabular-nums">{releaseText}</span>
                        {/if}
                        {#if book.series_label}
                          <span class="badge badge-sm preset-tonal-surface tabular-nums">
                            {book.series_label}
                          </span>
                        {/if}
                      </div>
                    </div>
                  </li>
                {/each}
              </ul>
            {:else}
              <p class="text-xs text-surface-700-300">No shortlisted books.</p>
            {/if}
          </section>

          <!-- Discover -->
          <section
            aria-labelledby="contributor-bucket-discover-heading"
            data-contributor-bucket="discover"
          >
            <div class="mb-2 flex items-center justify-between gap-2">
              <h3
                id="contributor-bucket-discover-heading"
                class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
              >
                <span>Discover</span>
                <span class="badge badge-sm preset-tonal-primary tabular-nums">
                  {summary.discover.length}
                </span>
              </h3>
              {#if onFilterInView && summary.discover.length > 0}
                <button
                  type="button"
                  data-contributor-bucket-filter="discover"
                  class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                  onclick={() => handleFilterBucket("discover")}
                >
                  Filter Discover
                </button>
              {/if}
            </div>
            {#if summary.discover.length > 0}
              <ul class="space-y-2">
                {#each summary.discover as book (book.id)}
                  {@const releaseText = formatReleaseDate(book)}
                  <li
                    data-contributor-book-id={book.id}
                    class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                  >
                    <div class="min-w-0 flex-1">
                      <p class="text-reflow text-sm font-medium text-surface-950-50">
                        {book.title}
                      </p>
                      {#if book.author}
                        <p class="text-reflow text-xs text-surface-700-300">
                          {book.author}
                        </p>
                      {/if}
                      <div
                        class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300"
                      >
                        {#if book.release_status === "upcoming"}
                          <span
                            class="badge badge-sm preset-tonal-secondary inline-flex items-center gap-1"
                          >
                            <Calendar size={12} aria-hidden="true" />
                            <span>Upcoming{releaseText ? ` · ${releaseText}` : ""}</span>
                          </span>
                        {:else if releaseText}
                          <span class="tabular-nums">{releaseText}</span>
                        {/if}
                        {#if book.series_label}
                          <span class="badge badge-sm preset-tonal-surface tabular-nums">
                            {book.series_label}
                          </span>
                        {/if}
                      </div>
                    </div>
                  </li>
                {/each}
              </ul>
            {:else}
              <p class="text-xs text-surface-700-300">No active Discover recommendations.</p>
            {/if}
          </section>

          <!-- Past Decisions -->
          <section
            aria-labelledby="contributor-bucket-decisions-heading"
            data-contributor-bucket="past_decisions"
          >
            <div class="mb-2 flex items-center justify-between gap-2">
              <h3
                id="contributor-bucket-decisions-heading"
                class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
              >
                <span>Past Decisions</span>
                <span class="badge badge-sm preset-tonal-surface tabular-nums">
                  {summary.past_decisions.length}
                </span>
              </h3>
              {#if onFilterInView && summary.past_decisions.length > 0}
                <button
                  type="button"
                  data-contributor-bucket-filter="decisions"
                  class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                  onclick={() => handleFilterBucket("decisions")}
                >
                  Filter Decisions
                </button>
              {/if}
            </div>
            {#if summary.past_decisions.length > 0}
              <ul class="space-y-2">
                {#each summary.past_decisions as book (book.id)}
                  <li
                    data-contributor-book-id={book.id}
                    class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                  >
                    <div class="min-w-0 flex-1">
                      <p class="text-reflow text-sm font-medium text-surface-950-50">
                        {book.title}
                      </p>
                      {#if book.author}
                        <p class="text-reflow text-xs text-surface-700-300">
                          {book.author}
                        </p>
                      {/if}
                      <div
                        class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300"
                      >
                        <span class="badge badge-sm preset-tonal-surface">
                          {formatPastDecisionStatus(book.status)}
                        </span>
                        {#if book.series_label}
                          <span class="badge badge-sm preset-tonal-surface tabular-nums">
                            {book.series_label}
                          </span>
                        {/if}
                      </div>
                    </div>
                  </li>
                {/each}
              </ul>
            {:else}
              <p class="text-xs text-surface-700-300">
                No past decisions for this {roleLower}.
              </p>
            {/if}
          </section>
        {/if}
      </div>
    {/if}
  </div>
</ModalDialog>
