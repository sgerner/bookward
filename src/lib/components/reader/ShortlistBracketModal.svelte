<script lang="ts">
  import { tick } from "svelte";
  import {
    ArrowUpToLine,
    BookOpen,
    Check,
    ListOrdered,
    RefreshCw,
    RotateCcw,
    Shuffle,
    TriangleAlert,
    Trophy,
    Undo2,
    X,
  } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import {
    formatBookComparison,
    type BookComparisonEntry,
    type ComparableBook,
  } from "#lib/book-compare.js";
  import {
    MAX_BRACKET_BOOKS,
    MIN_BRACKET_BOOKS,
    createBracketState,
    getBracketProgress,
    getBracketSizeOptions,
    getCurrentMatch,
    nextPowerOfTwoBracketSize,
    pickMatchWinner,
    undoLastPick,
    type BracketSeedMode,
    type BracketState,
  } from "#lib/shortlist-bracket.js";
  import {
    DEFAULT_READING_SPEED_PREFERENCES,
    type ReadingSpeedPreferences,
  } from "#lib/reading-time.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";

  let {
    open = false,
    shortlistBooks = [],
    initialSelectedBooks = [],
    launchMode = "toolbar",
    shortlistPositionsById = undefined,
    today = undefined,
    speedPreferences = DEFAULT_READING_SPEED_PREFERENCES,
    pendingPosition = false,
    actionError = "",
    statusAnnouncement = "",
    statusAnnouncementKey = undefined,
    opener = undefined,
    fallback = undefined,
    onMoveToTop = undefined,
    onMarkRead = undefined,
    onClose,
  }: {
    open?: boolean;
    shortlistBooks: readonly ComparableBook[];
    initialSelectedBooks?: readonly ComparableBook[];
    launchMode?: "toolbar" | "selection";
    shortlistPositionsById?: ReadonlyMap<number, number>;
    today?: string;
    speedPreferences?: ReadingSpeedPreferences;
    pendingPosition?: boolean;
    actionError?: string | null;
    statusAnnouncement?: string | null;
    statusAnnouncementKey?: string;
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    onMoveToTop?: (book: ComparableBook) => void | Promise<void>;
    onMarkRead?: (book: ComparableBook) => void;
    onClose: () => void;
  } = $props();

  let modalContentEl = $state<HTMLDivElement | null>(null);
  let closeButton = $state<HTMLButtonElement | null>(null);

  let bracket = $state<BracketState | null>(null);
  let selectedSize = $state<number>(4);
  let seedMode = $state<BracketSeedMode>("shortlist_order");
  let bookSnapshotById = $state<Record<number, ComparableBook>>({});
  let bracketAnnouncement = $state("");
  let bracketAnnouncementSeq = $state(0);
  let wasOpen = false;

  const sizeOptions = $derived(getBracketSizeOptions(shortlistBooks.length));

  const liveBooksById = $derived.by(() => {
    const map: Record<number, ComparableBook> = { ...bookSnapshotById };
    for (const book of initialSelectedBooks) {
      map[book.id] = book;
    }
    for (const book of shortlistBooks) {
      map[book.id] = book;
    }
    return map;
  });

  function resolveBook(bookId: number | null): ComparableBook | null {
    if (bookId === null) return null;
    return liveBooksById[bookId] ?? null;
  }

  function formatEntry(book: ComparableBook): BookComparisonEntry {
    return formatBookComparison(book, {
      shortlistPosition: shortlistPositionsById?.get(book.id) ?? null,
      today,
      speedPreferences,
    });
  }

  function announceBracket(message: string) {
    bracketAnnouncement = message;
    bracketAnnouncementSeq += 1;
  }

  function describeMatchup(state: BracketState): string {
    const match = getCurrentMatch(state);
    const progress = getBracketProgress(state);
    if (!match || !progress) return "";
    const left = resolveBook(match.leftBookId);
    const right = resolveBook(match.rightBookId);
    if (!left || !right) return progress.label;
    return `${progress.label}: ${left.title} versus ${right.title}.`;
  }

  function snapshotBooks(books: readonly ComparableBook[]) {
    const next: Record<number, ComparableBook> = {};
    for (const book of books) {
      next[book.id] = book;
    }
    bookSnapshotById = next;
  }

  function startBracketFromBooks(
    books: readonly ComparableBook[],
    size: number,
    mode: BracketSeedMode,
  ) {
    snapshotBooks(books);
    const nextState = createBracketState(books, {
      size,
      seedMode: mode,
    });
    bracket = nextState;
    const matchupSummary = describeMatchup(nextState);
    announceBracket(
      `Started ${nextState.seededBookIds.length}-book bracket. ${matchupSummary}`,
    );
  }

  $effect(() => {
    if (open && !wasOpen) {
      wasOpen = true;
      bracketAnnouncement = "";
      const defaultSize =
        shortlistBooks.length >= 8
          ? 8
          : shortlistBooks.length >= 4
            ? 4
            : Math.max(MIN_BRACKET_BOOKS, shortlistBooks.length);
      selectedSize = defaultSize;
      seedMode = "shortlist_order";

      if (
        launchMode === "selection" &&
        initialSelectedBooks.length >= MIN_BRACKET_BOOKS
      ) {
        startBracketFromBooks(
          initialSelectedBooks,
          Math.min(initialSelectedBooks.length, MAX_BRACKET_BOOKS),
          "shortlist_order",
        );
      } else {
        bracket = null;
      }
    } else if (!open && wasOpen) {
      wasOpen = false;
      bracket = null;
    }
  });

  $effect(() => {
    if (sizeOptions.length > 0 && !sizeOptions.includes(selectedSize)) {
      selectedSize = sizeOptions[sizeOptions.length - 1];
    }
  });

  const currentMatch = $derived(bracket ? getCurrentMatch(bracket) : null);
  const progress = $derived(bracket ? getBracketProgress(bracket) : null);
  const canUndo = $derived(Boolean(bracket && bracket.pickHistory.length > 0));

  const leftContender = $derived.by(() => {
    if (!currentMatch || currentMatch.leftBookId === null) return null;
    const book = resolveBook(currentMatch.leftBookId);
    if (!book) return null;
    return {
      book,
      seed: bracket?.seedByBookId[book.id] ?? null,
      formatted: formatEntry(book),
    };
  });

  const rightContender = $derived.by(() => {
    if (!currentMatch || currentMatch.rightBookId === null) return null;
    const book = resolveBook(currentMatch.rightBookId);
    if (!book) return null;
    return {
      book,
      seed: bracket?.seedByBookId[book.id] ?? null,
      formatted: formatEntry(book),
    };
  });

  const championEntry = $derived.by(() => {
    if (!bracket || bracket.championBookId === null) return null;
    const book = resolveBook(bracket.championBookId);
    if (!book) return null;
    return {
      book,
      seed: bracket.seedByBookId[book.id] ?? null,
      formatted: formatEntry(book),
    };
  });

  const phase = $derived<"setup" | "matchup" | "champion">(
    !bracket ? "setup" : championEntry ? "champion" : "matchup",
  );

  const setupByeCount = $derived(
    selectedSize >= MIN_BRACKET_BOOKS
      ? nextPowerOfTwoBracketSize(selectedSize) - selectedSize
      : 0,
  );
  const setupRoundCount = $derived(
    selectedSize >= MIN_BRACKET_BOOKS
      ? Math.log2(nextPowerOfTwoBracketSize(selectedSize))
      : 0,
  );

  function ensureFocusInsideDialog(preferredSelector?: string) {
    if (!open || typeof document === "undefined") return;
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
      if (preferredSelector) {
        const preferred =
          modalContentEl?.querySelector<HTMLElement>(preferredSelector);
        if (preferred && !(preferred instanceof HTMLButtonElement && preferred.disabled)) {
          preferred.focus({ preventScroll: true });
          return;
        }
      }
      closeButton?.focus({ preventScroll: true });
    }
  }

  async function handleStartSetupBracket() {
    if (shortlistBooks.length < MIN_BRACKET_BOOKS) return;
    startBracketFromBooks(shortlistBooks, selectedSize, seedMode);
    await tick();
    const firstPick = modalContentEl?.querySelector<HTMLButtonElement>(
      '[data-bracket-pick="left"]',
    );
    firstPick?.focus({ preventScroll: true });
  }

  async function handlePickWinner(side: "left" | "right") {
    if (!bracket || !currentMatch) return;
    const winnerId =
      side === "left" ? currentMatch.leftBookId : currentMatch.rightBookId;
    if (winnerId === null) return;
    const winnerBook = resolveBook(winnerId);
    const nextState = pickMatchWinner(bracket, currentMatch.id, winnerId);
    if (nextState === bracket) return;
    bracket = nextState;

    if (nextState.championBookId !== null) {
      const champ = resolveBook(nextState.championBookId);
      announceBracket(
        champ
          ? `Bracket complete! Champion: ${champ.title} by ${champ.author}.`
          : "Bracket complete!",
      );
      await tick();
      ensureFocusInsideDialog("[data-bracket-move-top], [data-bracket-mark-read], [data-bracket-restart-btn]");
    } else {
      const nextSummary = describeMatchup(nextState);
      announceBracket(
        winnerBook
          ? `Picked ${winnerBook.title}. Next up, ${nextSummary}`
          : `Next up, ${nextSummary}`,
      );
      await tick();
      ensureFocusInsideDialog('[data-bracket-pick="left"]');
    }
  }

  async function handleUndo() {
    if (!bracket || bracket.pickHistory.length === 0 || pendingPosition) return;
    const nextState = undoLastPick(bracket);
    if (nextState === bracket) return;
    bracket = nextState;
    const restoredSummary = describeMatchup(nextState);
    announceBracket(`Undid last pick. Returned to ${restoredSummary}`);
    await tick();
    ensureFocusInsideDialog('[data-bracket-pick="left"]');
  }

  async function handleStartNewBracket() {
    if (pendingPosition) return;
    bracket = null;
    if (sizeOptions.length > 0 && !sizeOptions.includes(selectedSize)) {
      selectedSize = sizeOptions[sizeOptions.length - 1];
    }
    announceBracket("Returned to bracket setup.");
    await tick();
    const startBtn = modalContentEl?.querySelector<HTMLButtonElement>(
      "[data-bracket-start-btn]",
    );
    startBtn?.focus({ preventScroll: true });
  }

  async function moveChampionToTop(
    book: ComparableBook,
    isPinnedFirst: boolean,
  ) {
    if (pendingPosition || isPinnedFirst) return;
    try {
      await onMoveToTop?.(book);
    } finally {
      await tick();
      ensureFocusInsideDialog(
        "[data-bracket-mark-read], [data-bracket-restart-btn]",
      );
    }
  }

  function handleWindowKeydown(event: KeyboardEvent) {
    if (!open || event.defaultPrevented || event.isComposing) return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;

    const target = event.target as HTMLElement | null;
    if (
      target &&
      (target.tagName === "INPUT" ||
        target.tagName === "TEXTAREA" ||
        target.tagName === "SELECT" ||
        target.isContentEditable)
    ) {
      return;
    }

    if (phase === "matchup" && currentMatch) {
      if (event.key === "ArrowLeft" || event.key === "1") {
        event.preventDefault();
        void handlePickWinner("left");
        return;
      }
      if (event.key === "ArrowRight" || event.key === "2") {
        event.preventDefault();
        void handlePickWinner("right");
        return;
      }
    }

    if (
      (phase === "matchup" || phase === "champion") &&
      canUndo &&
      !pendingPosition &&
      (event.key === "z" || event.key === "Z" || event.key === "Backspace")
    ) {
      event.preventDefault();
      void handleUndo();
    }
  }

  function shortTitle(bookId: number | null): string {
    if (bookId === null) return "TBD";
    const book = resolveBook(bookId);
    if (!book) return `#${bookId}`;
    return book.title;
  }
</script>

<svelte:window onkeydown={handleWindowKeydown} />

<ModalDialog
  {open}
  ariaLabelledby="shortlist-bracket-modal-title"
  ariaDescribedby="shortlist-bracket-modal-subtitle"
  {opener}
  {fallback}
  {onClose}
  class="card w-[min(68rem,calc(100vw-1.5rem))] preset-filled-surface-100-900 p-4 shadow-2xl sm:p-6"
>
  <div
    bind:this={modalContentEl}
    data-shortlist-bracket-modal
    data-bracket-phase={phase}
    class="flex flex-col gap-4"
  >
    <StatusRegion
      message={bracketAnnouncement}
      immediate={true}
      contextKey={`bracket-${bracketAnnouncementSeq}`}
      announceOnMount={true}
      paused={!open}
    />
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
          Shortlist bracket
        </p>
        <h2
          id="shortlist-bracket-modal-title"
          class="text-reflow mt-0.5 text-xl font-semibold text-surface-950-50 sm:text-2xl"
        >
          {#if phase === "setup"}
            Pick your next read head-to-head
          {:else if phase === "champion"}
            Your bracket champion
          {:else if progress}
            {progress.label}
          {:else}
            Head-to-head matchup
          {/if}
        </h2>
        <p
          id="shortlist-bracket-modal-subtitle"
          class="mt-1 text-sm text-surface-700-300"
        >
          {#if phase === "setup"}
            Choose how many shortlisted books enter the bracket and how to seed them.
          {:else if phase === "champion"}
            Pin your winner to #1 on your shortlist, mark it read, or start a fresh bracket.
          {:else if progress}
            Pick the book you would rather read next ({progress.completedMatches + 1} of {progress.totalPlayableMatches} matchups).
          {/if}
        </p>
      </div>
      <button
        type="button"
        bind:this={closeButton}
        data-bracket-close
        class="btn-icon btn-icon-sm min-h-10 min-w-10 shrink-0 preset-tonal-surface"
        aria-label="Close shortlist bracket"
        onclick={onClose}
      >
        <X size={18} aria-hidden="true" />
      </button>
    </div>

    {#if actionError}
      <div
        data-bracket-error
        class="sticky top-0 z-10 rounded-xl preset-filled-surface-100-900"
      >
        <InlineAlert message={actionError} size="sm" />
      </div>
    {/if}

    {#if phase === "setup"}
      <div
        data-bracket-setup
        class="flex flex-col gap-5 rounded-2xl border border-surface-300-700/60 preset-filled-surface-50-950 p-4 sm:p-5"
      >
        <div class="space-y-2">
          <p class="text-xs font-semibold uppercase tracking-[0.12em] text-surface-600-400">
            Bracket size
          </p>
          <div
            role="group"
            aria-label="Bracket size"
            class="flex flex-wrap gap-2"
          >
            {#each sizeOptions as size (size)}
              {@const active = selectedSize === size}
              {@const isPreset = size === 4 || size === 8 || size === 16}
              <button
                type="button"
                data-bracket-size-option={size}
                aria-pressed={active}
                class={`btn btn-sm btn-reflow min-h-10 border ${
                  active
                    ? "border-primary-500/70 preset-filled-primary-500"
                    : "border-surface-400-600/40 preset-tonal-surface"
                }`}
                onclick={() => (selectedSize = size)}
              >
                {#if isPreset}
                  {size} books
                {:else}
                  All {size} books
                {/if}
              </button>
            {/each}
          </div>
        </div>

        <div class="space-y-2">
          <p class="text-xs font-semibold uppercase tracking-[0.12em] text-surface-600-400">
            Seeding
          </p>
          <div
            role="group"
            aria-label="Bracket seeding mode"
            class="grid grid-cols-1 gap-2.5 sm:grid-cols-2"
          >
            <button
              type="button"
              data-bracket-seed-mode="shortlist_order"
              aria-pressed={seedMode === "shortlist_order"}
              class={`flex min-h-14 flex-col items-start gap-1 rounded-xl border p-3 text-left transition-colors ${
                seedMode === "shortlist_order"
                  ? "border-primary-500/70 preset-tonal-primary"
                  : "border-surface-300-700/60 preset-filled-surface-100-900"
              }`}
              onclick={() => (seedMode = "shortlist_order")}
            >
              <span class="flex items-center gap-2 text-sm font-semibold text-surface-950-50">
                <ListOrdered size={16} aria-hidden="true" />
                Top of shortlist
              </span>
              <span class="text-xs text-surface-700-300">
                Seed the first {selectedSize} books in your current shortlist order.
              </span>
            </button>

            <button
              type="button"
              data-bracket-seed-mode="random"
              aria-pressed={seedMode === "random"}
              class={`flex min-h-14 flex-col items-start gap-1 rounded-xl border p-3 text-left transition-colors ${
                seedMode === "random"
                  ? "border-primary-500/70 preset-tonal-primary"
                  : "border-surface-300-700/60 preset-filled-surface-100-900"
              }`}
              onclick={() => (seedMode = "random")}
            >
              <span class="flex items-center gap-2 text-sm font-semibold text-surface-950-50">
                <Shuffle size={16} aria-hidden="true" />
                Random draw
              </span>
              <span class="text-xs text-surface-700-300">
                Shuffle your shortlist and draw {selectedSize} books at random.
              </span>
            </button>
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-3 border-t border-surface-300-700/50 pt-4">
          <p class="text-xs text-surface-700-300" data-bracket-setup-summary>
            {selectedSize} books · {setupRoundCount} {setupRoundCount === 1 ? "round" : "rounds"} · {selectedSize - 1} {selectedSize - 1 === 1 ? "pick" : "picks"}{#if setupByeCount > 0} (top {setupByeCount} {setupByeCount === 1 ? "seed gets" : "seeds get"} a first-round bye){/if}
          </p>
          <button
            type="button"
            data-bracket-start-btn
            class="btn btn-reflow min-h-11 preset-filled-primary-500"
            disabled={shortlistBooks.length < MIN_BRACKET_BOOKS}
            onclick={handleStartSetupBracket}
          >
            <Trophy size={16} aria-hidden="true" />
            <span>Start bracket</span>
          </button>
        </div>
      </div>
    {:else if phase === "matchup" && currentMatch && progress && leftContender && rightContender}
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap items-center gap-2">
          <span
            data-bracket-round-badge
            class="badge badge-sm preset-filled-secondary-500 tabular-nums"
          >
            {progress.label}
          </span>
          <span class="text-xs text-surface-700-300 tabular-nums">
            {progress.completedMatches} of {progress.totalPlayableMatches} completed
          </span>
        </div>
        <button
          type="button"
          data-bracket-undo-btn
          class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
          disabled={!canUndo}
          onclick={handleUndo}
        >
          <Undo2 size={14} aria-hidden="true" />
          <span>Undo last pick</span>
        </button>
      </div>

      <div
        role="progressbar"
        aria-label="Bracket progress"
        aria-valuemin={0}
        aria-valuemax={progress.totalPlayableMatches}
        aria-valuenow={progress.completedMatches}
        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
      >
        <div
          class="h-full rounded-full bg-primary-500 transition-[width] duration-200 motion-reduce:transition-none"
          style={`width: ${Math.round((progress.completedMatches / Math.max(1, progress.totalPlayableMatches)) * 100)}%;`}
        ></div>
      </div>

      <div
        data-bracket-matchup={currentMatch.id}
        class="grid grid-cols-1 gap-4 md:grid-cols-2"
      >
        {#each [
          { side: "left" as const, keyHint: "1", contender: leftContender },
          { side: "right" as const, keyHint: "2", contender: rightContender },
        ] as slot (slot.side)}
          {@const formatted = slot.contender.formatted}
          <article
            data-bracket-contender={slot.side}
            data-bracket-book-id={formatted.id}
            aria-label={formatted.title}
            class="flex min-w-0 flex-col rounded-2xl border border-surface-300-700/60 preset-filled-surface-50-950 p-4 shadow-sm"
          >
            <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-1.5">
                {#if slot.contender.seed !== null}
                  <span class="badge badge-sm preset-tonal-primary tabular-nums">
                    Seed #{slot.contender.seed}
                  </span>
                {/if}
                {#if formatted.shortlistPosition !== null}
                  <span class="badge badge-sm preset-tonal-secondary tabular-nums">
                    Shortlist #{formatted.shortlistPosition}
                  </span>
                {/if}
              </div>
              <span
                class={`badge badge-sm tabular-nums ${formatted.fitScoreValue !== null ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
              >
                {formatted.fitScoreLabel}
              </span>
            </div>

            <div class="mb-3 flex items-start gap-3">
              {#if formatted.coverUrl}
                <img
                  src={formatted.coverUrl}
                  alt=""
                  class="h-20 w-14 shrink-0 rounded-lg border border-surface-300-700/50 object-cover"
                />
              {:else}
                <div
                  aria-hidden="true"
                  class="grid h-20 w-14 shrink-0 place-items-center rounded-lg border border-surface-300-700/50 preset-tonal-surface text-surface-600-400"
                >
                  <BookOpen size={20} />
                </div>
              {/if}
              <div class="min-w-0 flex-1">
                <h3
                  class="text-reflow text-base font-semibold leading-snug text-surface-950-50 sm:text-lg"
                >
                  {formatted.title}
                </h3>
                <p class="mt-0.5 text-sm text-surface-700-300">
                  {formatted.author}
                </p>
              </div>
            </div>

            <dl
              class="flex flex-1 flex-col divide-y divide-surface-300-700/40 text-xs"
            >
              <div class="py-2 first:pt-0">
                <dt class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400">
                  Length &amp; format
                </dt>
                <dd class="mt-1">
                  {#if formatted.lengthFallback}
                    <span class="text-surface-600-400">{formatted.lengthFallback}</span>
                  {:else}
                    <div class="flex flex-wrap gap-1.5">
                      {#if formatted.pageCountLabel}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">
                          {formatted.pageCountLabel}
                        </span>
                      {/if}
                      {#if formatted.estimatedReadTimeLabel}
                        <span class="badge badge-sm preset-tonal-primary tabular-nums">
                          {formatted.estimatedReadTimeLabel}
                        </span>
                      {/if}
                      {#if formatted.audioDurationLabel}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">
                          {formatted.audioDurationLabel}
                        </span>
                      {/if}
                      {#if formatted.estimatedListenTimeLabel}
                        <span class="badge badge-sm preset-tonal-primary tabular-nums">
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

              <div class="py-2">
                <dt class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400">
                  Moods &amp; pace
                </dt>
                <dd class="mt-1">
                  {#if formatted.moodPaceFallback}
                    <span class="text-surface-600-400">{formatted.moodPaceFallback}</span>
                  {:else}
                    <div class="flex flex-wrap gap-1.5">
                      {#if formatted.paceLabel}
                        <span class="badge badge-sm preset-tonal-primary">
                          {formatted.paceLabel} pace
                        </span>
                      {/if}
                      {#each formatted.moodLabels as mood}
                        <span class="badge badge-sm preset-tonal-surface">{mood}</span>
                      {/each}
                    </div>
                  {/if}
                </dd>
              </div>

              <div class="py-2">
                <dt class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400">
                  Why it matches
                </dt>
                <dd class="mt-1 leading-relaxed text-surface-800-200">
                  {#if formatted.explanationItems.length > 0}
                    <ul class="list-disc space-y-0.5 pl-4">
                      {#each formatted.explanationItems.slice(0, 3) as item}
                        <li>{item}</li>
                      {/each}
                    </ul>
                  {:else}
                    <span class="text-surface-600-400">{formatted.explanationFallback}</span>
                  {/if}
                </dd>
              </div>

              {#if formatted.genres.length > 0}
                <div class="py-2">
                  <dt class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400">
                    Genres
                  </dt>
                  <dd class="mt-1 flex flex-wrap gap-1.5">
                    {#each formatted.genres.slice(0, 4) as genre}
                      <span class="badge badge-sm preset-tonal-surface">{genre}</span>
                    {/each}
                  </dd>
                </div>
              {/if}

              <div class="py-2">
                <dt class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400">
                  Series &amp; availability
                </dt>
                <dd class="mt-1 flex flex-wrap items-center gap-1.5 text-surface-800-200">
                  <span>{formatted.seriesStatusLabel}</span>
                  {#if formatted.isSeriesContinuation}
                    <span class="badge badge-sm preset-tonal-secondary">Next in series</span>
                  {/if}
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
                </dd>
              </div>

              {#if !formatted.contentWarningsFallback}
                <div class="py-2 last:pb-0">
                  <dt class="text-[0.7rem] font-semibold uppercase tracking-[0.12em] text-surface-600-400">
                    Content warnings
                  </dt>
                  <dd class="mt-1 space-y-1">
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
                  </dd>
                </div>
              {/if}
            </dl>

            <div class="mt-4 border-t border-surface-300-700/50 pt-3">
              <button
                type="button"
                data-bracket-pick={slot.side}
                class="btn btn-reflow min-h-11 w-full justify-between preset-filled-primary-500"
                onclick={() => void handlePickWinner(slot.side)}
              >
                <span class="truncate">Choose {formatted.title}</span>
                <kbd
                  aria-hidden="true"
                  class="rounded border border-white/25 bg-black/15 px-1.5 py-0.5 text-[0.7rem] font-semibold"
                >
                  {slot.keyHint}
                </kbd>
              </button>
            </div>
          </article>
        {/each}
      </div>

      <p class="text-center text-xs text-surface-600-400">
        Keyboard shortcuts: ← or 1 for left · → or 2 for right · Z to undo · Esc to close
      </p>
    {:else if phase === "champion" && championEntry}
      {@const formatted = championEntry.formatted}
      <article
        data-bracket-champion={formatted.id}
        aria-label={`Champion: ${formatted.title}`}
        class="flex flex-col gap-4 rounded-2xl border border-primary-500/40 preset-filled-surface-50-950 p-4 shadow-sm sm:p-5"
      >
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="badge badge-sm preset-filled-primary-500 gap-1">
              <Trophy size={13} aria-hidden="true" />
              Champion
            </span>
            {#if championEntry.seed !== null}
              <span class="badge badge-sm preset-tonal-primary tabular-nums">
                Seed #{championEntry.seed}
              </span>
            {/if}
            {#if formatted.shortlistPosition !== null}
              <span
                data-bracket-champion-rank
                class="badge badge-sm preset-tonal-secondary tabular-nums"
              >
                Shortlist #{formatted.shortlistPosition}
              </span>
            {/if}
          </div>
          <span
            class={`badge badge-sm tabular-nums ${formatted.fitScoreValue !== null ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
          >
            {formatted.fitScoreLabel}
          </span>
        </div>

        <div class="flex items-start gap-4">
          {#if formatted.coverUrl}
            <img
              src={formatted.coverUrl}
              alt=""
              class="h-24 w-16 shrink-0 rounded-lg border border-surface-300-700/50 object-cover"
            />
          {:else}
            <div
              aria-hidden="true"
              class="grid h-24 w-16 shrink-0 place-items-center rounded-lg border border-surface-300-700/50 preset-tonal-surface text-surface-600-400"
            >
              <BookOpen size={22} />
            </div>
          {/if}
          <div class="min-w-0 flex-1 space-y-1.5">
            <h3 class="text-reflow text-lg font-semibold text-surface-950-50 sm:text-xl">
              {formatted.title}
            </h3>
            <p class="text-sm text-surface-700-300">{formatted.author}</p>
            <div class="flex flex-wrap gap-1.5 pt-1">
              {#if formatted.pageCountLabel}
                <span class="badge badge-sm preset-tonal-surface tabular-nums">
                  {formatted.pageCountLabel}
                </span>
              {/if}
              {#if formatted.estimatedReadTimeLabel}
                <span class="badge badge-sm preset-tonal-primary tabular-nums">
                  {formatted.estimatedReadTimeLabel}
                </span>
              {/if}
              {#if formatted.paceLabel}
                <span class="badge badge-sm preset-tonal-primary">
                  {formatted.paceLabel} pace
                </span>
              {/if}
              {#each formatted.genres.slice(0, 3) as genre}
                <span class="badge badge-sm preset-tonal-surface">{genre}</span>
              {/each}
            </div>
          </div>
        </div>

        <div
          class="flex flex-wrap items-center gap-2 border-t border-surface-300-700/50 pt-4"
        >
          {#if onMoveToTop}
            <button
              type="button"
              data-bracket-move-top
              class="btn btn-sm btn-reflow min-h-10 preset-filled-primary-500 aria-disabled:cursor-not-allowed aria-disabled:opacity-50"
              disabled={formatted.isPinnedFirst}
              aria-disabled={pendingPosition || undefined}
              aria-busy={pendingPosition}
              onclick={() =>
                void moveChampionToTop(
                  championEntry.book,
                  formatted.isPinnedFirst,
                )}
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
              data-bracket-mark-read
              class="btn btn-sm btn-reflow min-h-10 preset-tonal-secondary"
              disabled={pendingPosition}
              onclick={() => onMarkRead(championEntry.book)}
            >
              <Check size={14} aria-hidden="true" />
              <span>Mark Read</span>
            </button>
          {/if}
          <button
            type="button"
            data-bracket-undo-btn
            class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
            disabled={!canUndo || pendingPosition}
            onclick={handleUndo}
          >
            <Undo2 size={14} aria-hidden="true" />
            <span>Undo last pick</span>
          </button>
          <button
            type="button"
            data-bracket-restart-btn
            class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
            disabled={pendingPosition}
            onclick={handleStartNewBracket}
          >
            <RotateCcw size={14} aria-hidden="true" />
            <span>Start new bracket</span>
          </button>
        </div>
      </article>
    {/if}

    {#if bracket}
      <section
        data-bracket-summary
        aria-label="Bracket summary"
        class="rounded-2xl border border-surface-300-700/50 preset-filled-surface-50-950 p-3"
      >
        <p class="mb-2 text-[0.7rem] font-semibold uppercase tracking-[0.14em] text-surface-600-400">
          Bracket summary ({bracket.seededBookIds.length} books)
        </p>
        <div class="bracket-summary-scroll overflow-x-auto pb-1">
          <div class="flex gap-3">
            {#each bracket.rounds as round (round.roundIndex)}
              <div class="min-w-[11.5rem] flex-1 space-y-1.5">
                <p class="text-xs font-semibold text-surface-800-200">
                  {round.name}
                </p>
                <ul class="space-y-1.5">
                  {#each round.matches as match (match.id)}
                    {@const isActive = currentMatch?.id === match.id}
                    <li
                      data-bracket-summary-match={match.id}
                      class={`rounded-lg border px-2 py-1.5 text-xs ${
                        isActive
                          ? "border-primary-500/70 preset-tonal-primary"
                          : "border-surface-300-700/50 preset-filled-surface-100-900"
                      }`}
                    >
                      {#if match.isBye}
                        <div class="flex items-center justify-between gap-1.5">
                          <span class="truncate font-medium text-surface-900-100">
                            {shortTitle(match.winnerBookId)}
                          </span>
                          <span class="badge badge-sm shrink-0 preset-tonal-surface text-[0.65rem]">
                            Bye
                          </span>
                        </div>
                      {:else}
                        <div class="space-y-0.5">
                          <div
                            class={`flex items-center justify-between gap-1 ${
                              match.winnerBookId !== null &&
                              match.winnerBookId === match.leftBookId
                                ? "font-semibold text-surface-950-50"
                                : "text-surface-700-300"
                            }`}
                          >
                            <span class="truncate">{shortTitle(match.leftBookId)}</span>
                            {#if match.winnerBookId !== null && match.winnerBookId === match.leftBookId}
                              <Check size={12} class="shrink-0 text-primary-500" aria-hidden="true" />
                            {/if}
                          </div>
                          <div
                            class={`flex items-center justify-between gap-1 ${
                              match.winnerBookId !== null &&
                              match.winnerBookId === match.rightBookId
                                ? "font-semibold text-surface-950-50"
                                : "text-surface-700-300"
                            }`}
                          >
                            <span class="truncate">{shortTitle(match.rightBookId)}</span>
                            {#if match.winnerBookId !== null && match.winnerBookId === match.rightBookId}
                              <Check size={12} class="shrink-0 text-primary-500" aria-hidden="true" />
                            {/if}
                          </div>
                        </div>
                      {/if}
                    </li>
                  {/each}
                </ul>
              </div>
            {/each}
          </div>
        </div>
      </section>
    {/if}
  </div>
</ModalDialog>

<style>
  .bracket-summary-scroll {
    max-width: 100%;
    overscroll-behavior-x: contain;
  }
</style>
