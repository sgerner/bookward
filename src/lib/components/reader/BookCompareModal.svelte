<script lang="ts">
  import { tick } from "svelte";
  import {
    ArrowUpToLine,
    BookOpen,
    Check,
    RefreshCw,
    TriangleAlert,
    X,
  } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import {
    formatBookComparison,
    type ComparableBook,
  } from "#lib/book-compare.js";
  import {
    AUDIO_PLAYBACK_SPEED_PRESETS,
    DEFAULT_READING_SPEED_PREFERENCES,
    MAX_PAGES_PER_HOUR,
    MIN_PAGES_PER_HOUR,
    formatPlaybackSpeed,
    normalizePagesPerHour,
    normalizeReadingSpeedPreferences,
    type ReadingSpeedPreferences,
  } from "#lib/reading-time.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";

  let {
    open = false,
    books = [],
    shortlistPositionsById = undefined,
    today = undefined,
    speedPreferences = DEFAULT_READING_SPEED_PREFERENCES,
    pendingPosition = false,
    actionError = "",
    statusAnnouncement = "",
    statusAnnouncementKey = undefined,
    opener = undefined,
    fallback = undefined,
    onChangeSpeedPreferences = undefined,
    onMoveToTop = undefined,
    onMarkRead = undefined,
    onRemoveBook = undefined,
    onClose,
  }: {
    open?: boolean;
    books: readonly ComparableBook[];
    shortlistPositionsById?: ReadonlyMap<number, number>;
    today?: string;
    speedPreferences?: ReadingSpeedPreferences;
    pendingPosition?: boolean;
    actionError?: string | null;
    statusAnnouncement?: string | null;
    statusAnnouncementKey?: string;
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    onChangeSpeedPreferences?: (next: ReadingSpeedPreferences) => void;
    onMoveToTop?: (book: ComparableBook) => void | Promise<void>;
    onMarkRead?: (book: ComparableBook) => void;
    onRemoveBook?: (bookId: number) => void;
    onClose: () => void;
  } = $props();

  const controlIdPrefix = $props.id();
  const pagesInputId = $derived(`${controlIdPrefix}-compare-pages-per-hour`);
  const audioSelectId = $derived(`${controlIdPrefix}-compare-audio-speed`);

  let localSpeedOverride = $state<ReadingSpeedPreferences | null>(null);

  const effectiveSpeed = $derived(
    onChangeSpeedPreferences
      ? normalizeReadingSpeedPreferences(speedPreferences)
      : (localSpeedOverride ?? normalizeReadingSpeedPreferences(speedPreferences)),
  );

  const audioSpeedOptions = $derived.by(() => {
    const speeds = new Set<number>(AUDIO_PLAYBACK_SPEED_PRESETS);
    speeds.add(effectiveSpeed.audioPlaybackSpeed);
    return [...speeds].sort((a, b) => a - b);
  });

  function commitSpeed(patch: Partial<ReadingSpeedPreferences>) {
    const next = normalizeReadingSpeedPreferences({
      ...effectiveSpeed,
      ...patch,
    });
    if (onChangeSpeedPreferences) {
      onChangeSpeedPreferences(next);
    } else {
      localSpeedOverride = next;
    }
  }

  function handlePagesInput(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    const raw = target.value.trim();
    if (!raw) return;
    const parsed = Number(raw);
    if (
      Number.isFinite(parsed) &&
      parsed >= MIN_PAGES_PER_HOUR &&
      parsed <= MAX_PAGES_PER_HOUR
    ) {
      commitSpeed({ pagesPerHour: parsed });
    }
  }

  function handlePagesCommit(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    const next = normalizePagesPerHour(target.value);
    commitSpeed({ pagesPerHour: next });
    target.value = String(next);
  }

  function handleAudioSpeedChange(event: Event) {
    const target = event.currentTarget as HTMLSelectElement;
    commitSpeed({ audioPlaybackSpeed: Number(target.value) });
  }

  const entries = $derived(
    books.map((book) => ({
      book,
      formatted: formatBookComparison(book, {
        shortlistPosition: shortlistPositionsById?.get(book.id) ?? null,
        today,
        speedPreferences: effectiveSpeed,
      }),
    })),
  );

  let modalContentEl = $state<HTMLDivElement | null>(null);
  let closeButton = $state<HTMLButtonElement | null>(null);

  async function removeBook(bookId: number) {
    onRemoveBook?.(bookId);
    await tick();
    // The focused Remove button is gone; keep keyboard focus in the dialog.
    if (open) closeButton?.focus();
  }

  async function moveBookToTop(book: ComparableBook, isPinnedFirst: boolean) {
    if (pendingPosition || isPinnedFirst) return;
    try {
      await onMoveToTop?.(book);
    } finally {
      await tick();
      if (open && typeof document !== "undefined") {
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
        if (!focusInsideDialog) {
          const markReadBtn = modalContentEl?.querySelector<HTMLButtonElement>(
            `[data-compare-mark-read="${book.id}"]`,
          );
          if (markReadBtn && !markReadBtn.disabled) {
            markReadBtn.focus({ preventScroll: true });
          } else {
            closeButton?.focus({ preventScroll: true });
          }
        }
      }
    }
  }

  const columnCount = $derived(Math.max(2, Math.min(4, entries.length)));
</script>

<ModalDialog
  {open}
  ariaLabelledby="book-compare-modal-title"
  ariaDescribedby="book-compare-modal-subtitle"
  {opener}
  {fallback}
  {onClose}
  class="card w-[min(78rem,calc(100vw-1.5rem))] preset-filled-surface-100-900 p-4 shadow-2xl sm:p-6"
>
  <div
    bind:this={modalContentEl}
    data-book-compare-modal
    class="flex flex-col gap-4"
  >
    <StatusRegion
      message={statusAnnouncement}
      immediate={true}
      contextKey={statusAnnouncementKey}
      announceOnMount={true}
      paused={!open}
    />
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p
          class="text-xs font-semibold uppercase tracking-[0.16em] text-surface-600-400"
        >
          Shortlist comparison
        </p>
        <h2
          id="book-compare-modal-title"
          class="text-reflow mt-0.5 text-xl font-semibold text-surface-950-50 sm:text-2xl"
        >
          Compare {entries.length} shortlisted {entries.length === 1 ? "book" : "books"}
        </h2>
        <p
          id="book-compare-modal-subtitle"
          class="mt-1 text-sm text-surface-700-300"
        >
          Weigh fit, length, mood, warnings, and ownership side by side, then pick your next read.
        </p>
      </div>
      <button
        type="button"
        bind:this={closeButton}
        data-book-compare-close
        class="btn-icon btn-icon-sm min-h-10 min-w-10 shrink-0 preset-tonal-surface"
        aria-label="Close book comparison"
        onclick={onClose}
      >
        <X size={18} aria-hidden="true" />
      </button>
    </div>

    {#if actionError}
      <div
        data-book-compare-error
        class="sticky top-0 z-10 rounded-xl preset-filled-surface-100-900"
      >
        <InlineAlert message={actionError} size="sm" />
      </div>
    {/if}

    <div
      data-compare-speed-controls
      role="group"
      aria-label="Estimated finish-time speed controls"
      class="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-surface-300-700/50 preset-tonal-surface px-3 py-2 text-xs"
    >
      <span class="font-semibold text-surface-900-100">Estimate pace</span>
      <div class="flex items-center gap-1.5">
        <label for={pagesInputId} class="text-surface-700-300">Reading</label>
        <input
          id={pagesInputId}
          data-compare-pages-per-hour
          type="number"
          inputmode="numeric"
          min={MIN_PAGES_PER_HOUR}
          max={MAX_PAGES_PER_HOUR}
          step="5"
          value={effectiveSpeed.pagesPerHour}
          oninput={handlePagesInput}
          onchange={handlePagesCommit}
          onblur={handlePagesCommit}
          class="input min-h-9 w-20 px-2 py-1 text-xs tabular-nums preset-filled-surface-50-950"
        />
        <span class="text-surface-600-400">p/hr</span>
      </div>
      <div class="flex items-center gap-1.5">
        <label for={audioSelectId} class="text-surface-700-300">Audio</label>
        <select
          id={audioSelectId}
          data-compare-audio-speed
          value={String(effectiveSpeed.audioPlaybackSpeed)}
          onchange={handleAudioSpeedChange}
          class="select min-h-9 w-24 px-2 py-1 text-xs tabular-nums preset-filled-surface-50-950"
        >
          {#each audioSpeedOptions as speed (speed)}
            <option value={String(speed)}>{formatPlaybackSpeed(speed)}</option>
          {/each}
        </select>
      </div>
    </div>

    <div
      data-book-compare-scroll
      class="compare-scroll -mx-1 overflow-x-auto px-1 pb-2"
    >
      <div
        data-book-compare-grid
        class="compare-grid grid gap-4"
        style={`--compare-cols: ${columnCount};`}
      >
        {#each entries as { book, formatted } (formatted.id)}
          <article
            data-compare-book-column={formatted.id}
            aria-label={formatted.title}
            class="flex min-w-0 flex-col rounded-2xl border border-surface-300-700/60 preset-filled-surface-50-950 p-4 shadow-sm"
          >
            <div class="mb-3 flex items-center justify-between gap-2">
              {#if formatted.shortlistPosition !== null}
                <span
                  data-compare-rank={formatted.id}
                  class="badge badge-sm preset-tonal-secondary tabular-nums"
                >
                  Shortlist #{formatted.shortlistPosition}
                </span>
              {:else}
                <span class="badge badge-sm preset-tonal-surface">
                  Shortlisted
                </span>
              {/if}
              {#if onRemoveBook}
                <button
                  type="button"
                  data-compare-remove={formatted.id}
                  class="btn btn-sm min-h-9 shrink-0 preset-tonal-surface px-2.5 text-xs"
                  aria-label={`Remove ${formatted.title} from comparison`}
                  onclick={() => removeBook(formatted.id)}
                >
                  <X size={14} aria-hidden="true" />
                  <span>Remove</span>
                </button>
              {/if}
            </div>

            <div class="mb-3 flex items-start gap-3">
              {#if formatted.coverUrl}
                <img
                  src={formatted.coverUrl}
                  alt=""
                  class="h-18 w-12 shrink-0 rounded-lg border border-surface-300-700/50 object-cover"
                />
              {:else}
                <div
                  aria-hidden="true"
                  class="grid h-18 w-12 shrink-0 place-items-center rounded-lg border border-surface-300-700/50 preset-tonal-surface text-surface-600-400"
                >
                  <BookOpen size={18} />
                </div>
              {/if}
              <div class="min-w-0 flex-1">
                <h3
                  class="text-reflow text-base font-semibold leading-snug text-surface-950-50"
                >
                  {formatted.title}
                </h3>
                <p class="mt-0.5 text-sm text-surface-700-300">
                  {formatted.author}
                </p>
              </div>
            </div>

            <dl
              class="flex flex-1 flex-col divide-y divide-surface-300-700/40 text-sm"
            >
              <div class="py-2 first:pt-0" data-compare-row="fit-score">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Fit score
                </dt>
                <dd class="mt-1">
                  <span
                    class={`badge badge-sm tabular-nums ${formatted.fitScoreValue !== null ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
                  >
                    {formatted.fitScoreLabel}
                  </span>
                </dd>
              </div>

              <div class="py-2" data-compare-row="explanation">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Why it matches
                </dt>
                <dd class="mt-1 text-xs leading-relaxed text-surface-800-200">
                  {#if formatted.explanationItems.length > 0}
                    <ul class="list-disc space-y-1 pl-4">
                      {#each formatted.explanationItems as item}
                        <li>{item}</li>
                      {/each}
                    </ul>
                  {:else}
                    <span class="text-surface-600-400">
                      {formatted.explanationFallback}
                    </span>
                  {/if}
                </dd>
              </div>

              <div class="py-2" data-compare-row="length">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Length &amp; format
                </dt>
                <dd class="mt-1">
                  {#if formatted.lengthFallback}
                    <span class="text-xs text-surface-600-400">
                      {formatted.lengthFallback}
                    </span>
                  {:else}
                    <div class="flex flex-wrap gap-1.5">
                      {#if formatted.pageCountLabel}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">
                          {formatted.pageCountLabel}
                        </span>
                      {/if}
                      {#if formatted.estimatedReadTimeLabel}
                        <span
                          data-compare-est-read={formatted.id}
                          class="badge badge-sm preset-tonal-primary tabular-nums"
                        >
                          {formatted.estimatedReadTimeLabel}
                        </span>
                      {/if}
                      {#if formatted.audioDurationLabel}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">
                          {formatted.audioDurationLabel}
                        </span>
                      {/if}
                      {#if formatted.estimatedListenTimeLabel}
                        <span
                          data-compare-est-listen={formatted.id}
                          class="badge badge-sm preset-tonal-primary tabular-nums"
                        >
                          {formatted.estimatedListenTimeLabel}
                        </span>
                      {/if}
                      {#if formatted.formatLabel}
                        <span class="badge badge-sm preset-tonal-secondary">
                          {formatted.formatLabel}
                        </span>
                      {/if}
                    </div>
                  {/if}
                </dd>
              </div>

              <div class="py-2" data-compare-row="mood-pace">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Moods &amp; pace
                </dt>
                <dd class="mt-1">
                  {#if formatted.moodPaceFallback}
                    <span class="text-xs text-surface-600-400">
                      {formatted.moodPaceFallback}
                    </span>
                  {:else}
                    <div class="flex flex-wrap gap-1.5">
                      {#if formatted.paceLabel}
                        <span class="badge badge-sm preset-tonal-primary">
                          {formatted.paceLabel} pace
                        </span>
                      {/if}
                      {#each formatted.moodLabels as mood}
                        <span class="badge badge-sm preset-tonal-surface">
                          {mood}
                        </span>
                      {/each}
                    </div>
                  {/if}
                </dd>
              </div>

              <div class="py-2" data-compare-row="genres">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Genres
                </dt>
                <dd class="mt-1">
                  {#if formatted.genresFallback}
                    <span class="text-xs text-surface-600-400">
                      {formatted.genresFallback}
                    </span>
                  {:else}
                    <div class="flex flex-wrap gap-1.5">
                      {#each formatted.genres as genre}
                        <span class="badge badge-sm preset-tonal-surface">
                          {genre}
                        </span>
                      {/each}
                    </div>
                  {/if}
                </dd>
              </div>

              <div class="py-2" data-compare-row="content-warnings">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Content warnings
                </dt>
                <dd class="mt-1 space-y-1.5 text-xs">
                  {#if formatted.contentWarningsFallback}
                    <span class="text-surface-600-400">
                      {formatted.contentWarningsFallback}
                    </span>
                  {:else}
                    {#if formatted.matchedContentWarnings.length > 0}
                      <div class="flex flex-wrap gap-1.5">
                        {#each formatted.matchedContentWarnings as warning}
                          <span class="badge badge-sm preset-tonal-warning gap-1">
                            <TriangleAlert size={12} aria-hidden="true" />
                            {warning}
                          </span>
                        {/each}
                      </div>
                    {/if}
                    {#if formatted.contentWarningsText}
                      <p class="leading-relaxed text-surface-800-200">
                        {formatted.contentWarningsText}
                      </p>
                    {/if}
                  {/if}
                </dd>
              </div>

              <div class="py-2" data-compare-row="series">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Series status
                </dt>
                <dd class="mt-1 space-y-1 text-xs text-surface-800-200">
                  <div class="flex flex-wrap items-center gap-1.5">
                    <span>{formatted.seriesStatusLabel}</span>
                    {#if formatted.isSeriesContinuation}
                      <span class="badge badge-sm preset-tonal-secondary">
                        Next in series
                      </span>
                    {/if}
                  </div>
                  {#if formatted.seriesContext}
                    <p class="text-surface-600-400">{formatted.seriesContext}</p>
                  {/if}
                </dd>
              </div>

              <div class="py-2" data-compare-row="ownership-loan">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Ownership &amp; loan
                </dt>
                <dd class="mt-1 flex flex-wrap items-center gap-1.5 text-xs">
                  <span
                    class={`badge badge-sm ${formatted.ownershipLabel === "Owned" ? "preset-tonal-success" : "preset-tonal-surface"}`}
                  >
                    {formatted.ownershipLabel}
                  </span>
                  {#if formatted.loanBadgeText}
                    <span class="badge badge-sm preset-tonal-secondary">
                      {formatted.loanBadgeText}
                    </span>
                  {/if}
                  {#if formatted.loanDueText}
                    <span
                      class={`badge badge-sm ${
                        formatted.loanUrgency === "overdue"
                          ? "preset-tonal-error"
                          : formatted.loanUrgency === "due_soon"
                            ? "preset-tonal-warning"
                            : "preset-tonal-surface"
                      }`}
                    >
                      {formatted.loanDueText}
                    </span>
                  {/if}
                </dd>
              </div>

              <div class="py-2 last:pb-0" data-compare-row="recommender">
                <dt
                  class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400"
                >
                  Recommended by
                </dt>
                <dd
                  class={`mt-1 text-xs ${formatted.hasRecommender ? "text-surface-900-100" : "text-surface-600-400"}`}
                >
                  {formatted.recommenderLabel}
                </dd>
              </div>
            </dl>

            <div
              class="mt-3 flex flex-col gap-2 border-t border-surface-300-700/50 pt-3"
            >
              {#if onMoveToTop}
                <button
                  type="button"
                  data-compare-move-top={formatted.id}
                  class="btn btn-sm btn-reflow min-h-10 w-full preset-tonal-secondary aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
                  disabled={formatted.isPinnedFirst}
                  aria-disabled={pendingPosition || undefined}
                  aria-busy={pendingPosition}
                  onclick={() => moveBookToTop(book, formatted.isPinnedFirst)}
                >
                  {#if pendingPosition}
                    <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                  {:else}
                    <ArrowUpToLine size={14} aria-hidden="true" />
                  {/if}
                  <span>{formatted.isPinnedFirst ? "At #1" : "Move to #1"}</span>
                </button>
              {/if}
              {#if onMarkRead}
                <button
                  type="button"
                  data-compare-mark-read={formatted.id}
                  class="btn btn-sm btn-reflow min-h-10 w-full preset-filled-primary-500"
                  onclick={() => onMarkRead(book)}
                >
                  <Check size={14} aria-hidden="true" />
                  <span>Mark Read</span>
                </button>
              {/if}
            </div>
          </article>
        {/each}
      </div>
    </div>
  </div>
</ModalDialog>

<style>
  .compare-scroll {
    max-width: 100%;
    overflow-x: auto;
    overscroll-behavior-x: contain;
  }

  .compare-grid {
    display: grid;
    grid-template-columns: repeat(var(--compare-cols, 2), minmax(15.5rem, 1fr));
    gap: 1rem;
  }
</style>
