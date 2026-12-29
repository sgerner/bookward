<script lang="ts">
  import { tick } from "svelte";
  import {
    Bookmark,
    BookOpen,
    CornerDownLeft,
    LoaderCircle,
    NotebookPen,
    Quote,
    RefreshCw,
    Search,
    X,
  } from "@lucide/svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import {
    ALLOWED_LIBRARY_SEARCH_TYPES,
    LIBRARY_SEARCH_MIN_QUERY_LENGTH,
    createEmptyLibrarySearchResponse,
    formatMatchedFieldLabel,
    splitHighlightSegments,
    type LibrarySearchGroupKey,
    type LibrarySearchItem,
    type LibrarySearchResponse,
  } from "#lib/library-search.js";

  const GROUP_LABELS: Record<LibrarySearchGroupKey, string> = {
    books: "Books",
    quotes: "Quotes",
    notes: "Notes",
    lists: "Lists",
  };

  let {
    open = false,
    opener = null,
    profileHeaders = {},
    onClose,
    onSelect,
  }: {
    open: boolean;
    opener?: Element | null;
    profileHeaders?: Record<string, string>;
    onClose: () => void;
    onSelect: (item: LibrarySearchItem) => void;
  } = $props();

  let query = $state("");
  let response = $state<LibrarySearchResponse>(
    createEmptyLibrarySearchResponse(),
  );
  let loading = $state(false);
  let errorMessage = $state("");
  let activeIndex = $state(0);
  let inputEl = $state<HTMLInputElement | null>(null);
  let optionElements = new Map<string, HTMLButtonElement>();
  let retrySeq = $state(0);
  let fetchSeq = 0;

  const listboxId = "library-search-results-listbox";
  const titleId = "library-search-modal-title";

  type IndexedSection = {
    key: LibrarySearchGroupKey;
    label: string;
    total: number;
    entries: Array<{
      item: LibrarySearchItem;
      flatIndex: number;
      optionId: string;
    }>;
  };

  const sections = $derived.by<IndexedSection[]>(() => {
    const out: IndexedSection[] = [];
    let flatIndex = 0;
    for (const key of ALLOWED_LIBRARY_SEARCH_TYPES) {
      const group = response.groups[key];
      if (!group || group.items.length === 0) continue;
      const entries = group.items.map((item) => {
        const idx = flatIndex++;
        return {
          item,
          flatIndex: idx,
          optionId: `library-search-opt-${item.kind}-${item.id}`,
        };
      });
      out.push({
        key,
        label: GROUP_LABELS[key],
        total: group.total,
        entries,
      });
    }
    return out;
  });

  const flatItems = $derived(
    sections.flatMap((section) => section.entries),
  );

  const activeEntry = $derived(
    flatItems.length > 0
      ? flatItems[Math.min(activeIndex, flatItems.length - 1)] ?? null
      : null,
  );

  const trimmedQuery = $derived(query.trim());
  const isQueryLongEnough = $derived(
    trimmedQuery.length >= LIBRARY_SEARCH_MIN_QUERY_LENGTH,
  );
  const hasResults = $derived(
    isQueryLongEnough && !errorMessage && flatItems.length > 0,
  );

  const statusAnnouncement = $derived.by(() => {
    if (!open) return "";
    if (errorMessage) return errorMessage;
    if (loading) return "Searching library…";
    if (!isQueryLongEnough) return "";
    if (response.total === 0) {
      return `No library matches for ${trimmedQuery}.`;
    }
    return `${response.total} library ${response.total === 1 ? "match" : "matches"} for ${trimmedQuery}.`;
  });

  function attachOption(optionId: string) {
    return (node: HTMLButtonElement) => {
      optionElements.set(optionId, node);
      return () => {
        if (optionElements.get(optionId) === node) {
          optionElements.delete(optionId);
        }
      };
    };
  }

  function scrollActiveIntoView(index: number) {
    const entry = flatItems[index];
    if (!entry) return;
    optionElements.get(entry.optionId)?.scrollIntoView({ block: "nearest" });
  }

  function selectItem(item: LibrarySearchItem) {
    onSelect(item);
  }

  function retrySearch() {
    if (!errorMessage || !isQueryLongEnough) return;
    inputEl?.focus();
    retrySeq += 1;
  }

  function handleClearOrClose() {
    if (query) {
      query = "";
      response = createEmptyLibrarySearchResponse();
      errorMessage = "";
      loading = false;
      activeIndex = 0;
      inputEl?.focus();
    } else {
      onClose();
    }
  }

  function handleInputKeydown(event: KeyboardEvent) {
    if (event.isComposing) return;
    if (event.key === "ArrowDown") {
      if (flatItems.length === 0) return;
      event.preventDefault();
      activeIndex = (activeIndex + 1) % flatItems.length;
      scrollActiveIntoView(activeIndex);
      return;
    }
    if (event.key === "ArrowUp") {
      if (flatItems.length === 0) return;
      event.preventDefault();
      activeIndex = (activeIndex - 1 + flatItems.length) % flatItems.length;
      scrollActiveIntoView(activeIndex);
      return;
    }
    if (event.key === "Enter") {
      if (activeEntry) {
        event.preventDefault();
        selectItem(activeEntry.item);
      } else if (errorMessage && isQueryLongEnough) {
        event.preventDefault();
        retrySearch();
      }
    }
  }

  // Focus input and reset selection state each time the modal opens.
  $effect(() => {
    if (open) {
      activeIndex = 0;
      void tick().then(() => {
        inputEl?.focus();
        inputEl?.select();
      });
    } else {
      loading = false;
      errorMessage = "";
    }
  });

  // Debounced read-only search against /api/library/search.
  $effect(() => {
    if (!open) return;
    const term = trimmedQuery;
    const headers = profileHeaders;
    const currentRetry = retrySeq;
    void currentRetry;
    const seq = ++fetchSeq;

    if (term.length < LIBRARY_SEARCH_MIN_QUERY_LENGTH) {
      loading = false;
      errorMessage = "";
      response = createEmptyLibrarySearchResponse(term);
      activeIndex = 0;
      return;
    }

    const controller = new AbortController();
    loading = true;
    errorMessage = "";

    const timer = setTimeout(() => {
      void (async () => {
        try {
          const res = await fetch(
            `/api/library/search?q=${encodeURIComponent(term)}`,
            {
              headers: { ...headers },
              signal: controller.signal,
            },
          );
          if (seq !== fetchSeq) return;
          const payload = (await res.json().catch(() => ({}))) as Partial<LibrarySearchResponse> & {
            message?: string;
          };
          if (!res.ok) {
            throw new Error(payload.message || "Library could not be searched.");
          }
          const empty = createEmptyLibrarySearchResponse(term);
          response = {
            query: typeof payload.query === "string" ? payload.query : term,
            min_query_length:
              typeof payload.min_query_length === "number"
                ? payload.min_query_length
                : empty.min_query_length,
            groups: {
              books: payload.groups?.books ?? empty.groups.books,
              quotes: payload.groups?.quotes ?? empty.groups.quotes,
              notes: payload.groups?.notes ?? empty.groups.notes,
              lists: payload.groups?.lists ?? empty.groups.lists,
            },
            total: typeof payload.total === "number" ? payload.total : 0,
          };
          activeIndex = 0;
          loading = false;
        } catch (err) {
          if (controller.signal.aborted || seq !== fetchSeq) return;
          loading = false;
          response = createEmptyLibrarySearchResponse(term);
          errorMessage =
            err instanceof Error
              ? err.message
              : "Library could not be searched.";
        }
      })();
    }, 150);

    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  });
</script>

<ModalDialog
  {open}
  ariaLabelledby={titleId}
  {opener}
  {onClose}
  class="mt-[min(10vh,6.5rem)] mb-auto w-[min(40rem,calc(100vw-2rem))] overflow-hidden rounded-xl border border-surface-300-700/60 preset-filled-surface-50-950 p-0 text-left shadow-2xl"
>
  <div data-library-search-modal class="flex flex-col">
    <h2 id={titleId} class="sr-only">Search library</h2>

    <div
      class="flex items-center gap-3 border-b border-surface-300-700/50 bg-surface-100-900/70 px-4 py-3 sm:px-5"
    >
      {#if loading}
        <LoaderCircle
          size={20}
          class="shrink-0 animate-spin text-primary-500"
          aria-hidden="true"
        />
      {:else}
        <Search size={20} class="shrink-0 text-primary-500" aria-hidden="true" />
      {/if}
      <input
        bind:this={inputEl}
        bind:value={query}
        type="text"
        role="combobox"
        autocomplete="off"
        spellcheck="false"
        aria-label="Search library"
        aria-autocomplete="list"
        aria-expanded={hasResults}
        aria-controls={hasResults ? listboxId : undefined}
        aria-activedescendant={hasResults ? activeEntry?.optionId : undefined}
        placeholder="Search books, quotes, notes, and lists…"
        onkeydown={handleInputKeydown}
        class="min-h-8 w-full min-w-0 flex-1 border-none bg-transparent p-0 text-base text-surface-950-50 placeholder:text-surface-500 focus:outline-none focus:ring-0"
      />
      <button
        type="button"
        class="flex size-8 shrink-0 items-center justify-center rounded-full text-surface-600-400 transition-colors hover:bg-surface-200-800 hover:text-surface-950-50"
        aria-label={query ? "Clear search" : "Close library search"}
        onclick={handleClearOrClose}
      >
        <X size={18} aria-hidden="true" />
      </button>
    </div>

    <StatusRegion
      role={errorMessage ? "alert" : "status"}
      message={statusAnnouncement}
    />

    <div
      class="max-h-[min(28.75rem,calc(100dvh-14rem))] overflow-y-auto px-2 py-2.5"
    >
      {#if !isQueryLongEnough}
        <p class="px-3 py-6 text-center text-sm text-surface-600-400">
          Type at least {LIBRARY_SEARCH_MIN_QUERY_LENGTH} characters to search across books, quotes, notes, and lists.
        </p>
      {:else if errorMessage}
        <div
          class="flex flex-col items-center justify-center gap-3 px-3 py-6 text-center"
        >
          <p role="alert" class="text-sm text-error-600-400">
            {errorMessage}
          </p>
          <button
            type="button"
            class="btn btn-sm focus-ring min-h-9 preset-tonal-surface"
            onclick={retrySearch}
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Retry</span>
          </button>
        </div>
      {:else if loading && flatItems.length === 0}
        <p class="px-3 py-6 text-center text-sm text-surface-600-400">
          Searching your library…
        </p>
      {:else if flatItems.length === 0}
        <p class="px-3 py-6 text-center text-sm text-surface-600-400">
          No library matches for “{trimmedQuery}”.
        </p>
      {:else}
        <div
          id={listboxId}
          role="listbox"
          aria-label="Library search results"
          class="space-y-3"
        >
          {#each sections as section (section.key)}
            <div role="group" aria-label={`${section.label} (${section.total})`}>
              <div
                aria-hidden="true"
                class="px-3 py-1 text-[11px] font-medium uppercase tracking-wider text-surface-600-400"
              >
                {section.label} ({section.total})
              </div>
              <div class="mt-0.5 space-y-0.5">
                {#each section.entries as entry (entry.optionId)}
                  {const isActive = $derived(activeEntry?.optionId === entry.optionId)}
                  {const item = $derived(entry.item)}
                  {const fieldLabel = $derived(formatMatchedFieldLabel(item))}
                  <button
                    type="button"
                    id={entry.optionId}
                    role="option"
                    aria-selected={isActive}
                    data-library-search-result={item.kind}
                    {@attach attachOption(entry.optionId)}
                    class={`flex w-full min-w-0 items-start gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                      isActive
                        ? "border-primary-500/40 bg-primary-500/15"
                        : "border-transparent hover:bg-surface-200-800/70"
                    }`}
                    onmouseenter={() => (activeIndex = entry.flatIndex)}
                    onclick={() => selectItem(item)}
                  >
                    <span
                      class={`mt-0.5 shrink-0 ${isActive ? "text-primary-500" : "text-surface-600-400"}`}
                      aria-hidden="true"
                    >
                      {#if section.key === "books"}
                        <BookOpen size={18} />
                      {:else if section.key === "quotes"}
                        <Quote size={18} />
                      {:else if section.key === "notes"}
                        <NotebookPen size={18} />
                      {:else}
                        <Bookmark size={18} />
                      {/if}
                    </span>
                    <div class="min-w-0 flex-1">
                      {#if section.key === "books"}
                        <div class="flex min-w-0 flex-wrap items-baseline gap-x-1.5">
                          <span class="truncate text-sm font-semibold text-surface-950-50">
                            {#each splitHighlightSegments(item.title, trimmedQuery) as seg, segIdx (segIdx)}
                              {#if seg.match}<mark class="bg-transparent font-semibold text-primary-600-400">{seg.text}</mark>{:else}{seg.text}{/if}
                            {/each}
                          </span>
                          {#if item.subtitle}
                            <span class="truncate text-xs text-surface-600-400">
                              by {#each splitHighlightSegments(item.subtitle, trimmedQuery) as seg, segIdx (segIdx)}
                                {#if seg.match}<mark class="bg-transparent font-medium text-primary-600-400">{seg.text}</mark>{:else}{seg.text}{/if}
                              {/each}
                            </span>
                          {/if}
                        </div>
                        {#if item.snippet}
                          <p class="mt-0.5 truncate text-xs text-surface-700-300">
                            {fieldLabel}: “{#each splitHighlightSegments(item.snippet, trimmedQuery) as seg, segIdx (segIdx)}{#if seg.match}<mark class="bg-transparent font-medium text-primary-600-400">{seg.text}</mark>{:else}{seg.text}{/if}{/each}”
                          </p>
                        {/if}
                      {:else if section.key === "quotes"}
                        <p class="truncate text-sm text-surface-950-50">
                          {#each splitHighlightSegments(item.title, trimmedQuery) as seg, segIdx (segIdx)}
                            {#if seg.match}<mark class="bg-transparent font-medium text-primary-600-400">{seg.text}</mark>{:else}{seg.text}{/if}
                          {/each}
                        </p>
                        <p class="mt-0.5 truncate text-xs text-surface-600-400">
                          {item.subtitle}{#if item.snippet} · {item.snippet}{/if}
                        </p>
                      {:else}
                        <div class="flex min-w-0 items-baseline gap-1.5">
                          <span class="truncate text-sm font-semibold text-surface-950-50">
                            {#each splitHighlightSegments(item.title, trimmedQuery) as seg, segIdx (segIdx)}
                              {#if seg.match}<mark class="bg-transparent font-semibold text-primary-600-400">{seg.text}</mark>{:else}{seg.text}{/if}
                            {/each}
                          </span>
                          {#if item.kind === "custom_list_item" && item.subtitle}
                            <span class="truncate text-xs text-surface-600-400">
                              · {item.subtitle}
                            </span>
                          {/if}
                        </div>
                        {#if item.snippet}
                          <p class="mt-0.5 truncate text-xs text-surface-700-300">
                            {fieldLabel}: “{#each splitHighlightSegments(item.snippet, trimmedQuery) as seg, segIdx (segIdx)}{#if seg.match}<mark class="bg-transparent font-medium text-primary-600-400">{seg.text}</mark>{:else}{seg.text}{/if}{/each}”
                          </p>
                        {/if}
                      {/if}
                    </div>
                    {#if isActive}
                      <CornerDownLeft
                        size={16}
                        class="shrink-0 self-center text-primary-500"
                        aria-hidden="true"
                      />
                    {/if}
                  </button>
                {/each}
              </div>
            </div>
          {/each}
        </div>
      {/if}
    </div>

    <div
      class="flex flex-wrap items-center justify-between gap-2 border-t border-surface-300-700/50 bg-surface-100-900/70 px-4 py-2 text-xs text-surface-600-400 sm:px-5"
    >
      <div class="flex items-center gap-4">
        <span class="flex items-center gap-1.5">
          <kbd
            class="rounded border border-surface-300-700/70 bg-surface-200-800 px-1.5 py-0.5 font-sans text-[11px] font-medium text-surface-800-200"
            >↑↓</kbd
          >
          <span>Navigate</span>
        </span>
        <span class="flex items-center gap-1.5">
          <kbd
            class="rounded border border-surface-300-700/70 bg-surface-200-800 px-1.5 py-0.5 font-sans text-[11px] font-medium text-surface-800-200"
            >Enter</kbd
          >
          <span>{errorMessage ? "Retry" : "Open"}</span>
        </span>
      </div>
      <span class="flex items-center gap-1.5">
        <kbd
          class="rounded border border-surface-300-700/70 bg-surface-200-800 px-1.5 py-0.5 font-sans text-[11px] font-medium text-surface-800-200"
          >Esc</kbd
        >
        <span>Close</span>
      </span>
    </div>
  </div>
</ModalDialog>
