<script lang="ts">
  import { tick, untrack } from "svelte";
  import { Image, RotateCcw, Search, X } from "@lucide/svelte";
  import {
    MAX_COVER_URL_LENGTH,
    validateCoverUrlInput,
    type AlternateCoverOption,
  } from "#lib/cover-url.js";

  type Props = {
    itemId: number;
    scope: "recommendation" | "history";
    bookTitle: string;
    bookAuthor?: string;
    isbn?: string | null;
    openlibraryWorkId?: string | null;
    coverUrl?: string | null;
    pending?: boolean;
    error?: string;
    profileHeaders?: Record<string, string>;
    open?: boolean;
    showTrigger?: boolean;
    triggerClass?: string;
    onOpenChange?: (open: boolean) => void;
    onSave: (coverUrl: string | null) => Promise<boolean>;
  };

  let {
    itemId,
    scope,
    bookTitle,
    bookAuthor = "",
    isbn = null,
    openlibraryWorkId = null,
    coverUrl = null,
    pending = false,
    error = "",
    profileHeaders = {},
    open = $bindable(false),
    showTrigger = true,
    triggerClass = "",
    onOpenChange,
    onSave,
  }: Props = $props();

  let searchQuery = $state("");
  let customUrlDraft = $state("");
  let searchResults = $state<AlternateCoverOption[]>([]);
  let searching = $state(false);
  let hasSearched = $state(false);
  let searchError = $state("");
  let localError = $state("");
  let previewFailedUrl = $state("");
  let searchAbort: AbortController | null = null;
  let lastOpenedKey = "";

  const panelId = $derived(`cover-picker-${scope}-${itemId}`);
  const searchInputId = $derived(`cover-search-${scope}-${itemId}`);
  const customUrlInputId = $derived(`cover-url-${scope}-${itemId}`);
  const effectiveError = $derived(localError || error);

  const previewValidation = $derived.by(() => {
    const trimmed = customUrlDraft.trim();
    if (!trimmed) return null;
    return validateCoverUrlInput(trimmed);
  });

  const livePreviewUrl = $derived(
    previewValidation && previewValidation.ok && previewValidation.value
      ? previewValidation.value
      : "",
  );

  function setOpen(next: boolean) {
    open = next;
    onOpenChange?.(next);
  }

  function defaultSearchQuery(): string {
    const cleanIsbn = String(isbn ?? "").trim();
    if (cleanIsbn) return cleanIsbn;
    return [bookTitle, bookAuthor]
      .map((part) => String(part ?? "").trim())
      .filter(Boolean)
      .join(" ");
  }

  async function runCoverSearch(overrideQuery?: string) {
    if (searchAbort) {
      searchAbort.abort();
    }
    const controller = new AbortController();
    searchAbort = controller;
    searching = true;
    searchError = "";

    const params = new URLSearchParams();
    const explicitQuery = (overrideQuery ?? searchQuery).trim();
    if (explicitQuery) {
      params.set("q", explicitQuery);
    } else {
      if (bookTitle.trim()) params.set("title", bookTitle.trim());
      if (bookAuthor.trim()) params.set("author", bookAuthor.trim());
      if (isbn?.trim()) params.set("isbn", isbn.trim());
    }
    if (!overrideQuery && openlibraryWorkId?.trim()) {
      params.set("openlibrary_work_id", openlibraryWorkId.trim());
    }
    params.set("limit", "12");

    try {
      const response = await fetch(`/api/covers/search?${params.toString()}`, {
        headers: { ...profileHeaders },
        signal: controller.signal,
      });
      const payload = (await response.json().catch(() => ({}))) as {
        results?: AlternateCoverOption[];
        message?: string;
        detail?: string;
      };
      if (controller.signal.aborted) return;
      if (!response.ok) {
        throw new Error(
          payload.message ||
            payload.detail ||
            "Alternate covers could not be loaded.",
        );
      }
      searchResults = Array.isArray(payload.results) ? payload.results : [];
      hasSearched = true;
    } catch (err) {
      if (controller.signal.aborted) return;
      searchResults = [];
      hasSearched = true;
      searchError =
        err instanceof Error
          ? err.message
          : "Alternate covers could not be loaded.";
    } finally {
      if (searchAbort === controller) {
        searching = false;
      }
    }
  }

  function initializeAndSearch() {
    localError = "";
    searchError = "";
    previewFailedUrl = "";
    searchQuery = defaultSearchQuery();
    customUrlDraft =
      coverUrl && !coverUrl.startsWith("https://placehold.co/")
        ? coverUrl
        : "";
    void runCoverSearch("");
  }

  $effect(() => {
    const key = `${scope}-${itemId}`;
    if (open && lastOpenedKey !== key) {
      lastOpenedKey = key;
      untrack(() => {
        initializeAndSearch();
      });
    } else if (!open && lastOpenedKey === key) {
      lastOpenedKey = "";
      searchAbort?.abort();
    }
  });

  $effect(() => {
    return () => {
      searchAbort?.abort();
    };
  });

  async function restoreTriggerFocus() {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    document
      .querySelector<HTMLElement>(
        `[data-cover-picker-trigger="${scope}-${itemId}"]`,
      )
      ?.focus();
  }

  function openPicker() {
    if (pending) return;
    setOpen(true);
  }

  async function closePicker() {
    if (pending) return;
    localError = "";
    setOpen(false);
    await restoreTriggerFocus();
  }

  function handleRootKeydown(event: KeyboardEvent) {
    if (
      !open ||
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (pending) return;
    void closePicker();
  }

  async function selectAlternateCover(url: string) {
    if (pending) return;
    localError = "";
    const saved = await onSave(url);
    if (saved) {
      setOpen(false);
      await restoreTriggerFocus();
    }
  }

  async function submitCustomUrl(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    localError = "";
    const trimmed = customUrlDraft.trim();
    if (!trimmed) {
      localError = "Enter an https:// image URL or use Reset to restore automatic covers.";
      return;
    }
    const parsed = validateCoverUrlInput(trimmed);
    if (!parsed.ok) {
      localError = parsed.message;
      return;
    }
    const saved = await onSave(parsed.value);
    if (saved) {
      setOpen(false);
      await restoreTriggerFocus();
    }
  }

  async function handleResetCover() {
    if (pending) return;
    localError = "";
    const saved = await onSave(null);
    if (saved) {
      customUrlDraft = "";
      setOpen(false);
      await restoreTriggerFocus();
    }
  }
</script>

<!-- svelte-ignore a11y_no_static_element_interactions -->
<div
  class="contents"
  data-book-cover-picker-root={`${scope}-${itemId}`}
  onkeydown={handleRootKeydown}
>
  {#if showTrigger}
    <button
      type="button"
      data-cover-picker-trigger={`${scope}-${itemId}`}
      aria-label={`Change cover for ${bookTitle}`}
      aria-expanded={open}
      aria-controls={panelId}
      aria-busy={pending}
      aria-disabled={pending}
      class={`btn btn-xs btn-reflow min-h-9 preset-tonal-surface inline-flex items-center gap-1.5 ${triggerClass}`.trim()}
      onclick={() => (open ? void closePicker() : openPicker())}
    >
      <Image size={14} aria-hidden="true" />
      <span>Cover</span>
    </button>
  {/if}

  {#if open}
    <section
      id={panelId}
      data-cover-picker-panel={`${scope}-${itemId}`}
      aria-label={`Cover picker for ${bookTitle}`}
      class="mt-2 w-full basis-full rounded-container p-3 preset-filled-surface-50-950 shadow-sm"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h3 class="text-xs font-semibold text-surface-700-300">
          Choose edition cover
        </h3>
        <button
          type="button"
          data-cover-picker-close={`${scope}-${itemId}`}
          aria-label={`Close cover picker for ${bookTitle}`}
          class="btn btn-xs min-h-8 min-w-8 preset-tonal-surface"
          aria-disabled={pending}
          onclick={() => void closePicker()}
        >
          <X size={14} aria-hidden="true" />
        </button>
      </div>

      <form
        class="mt-2 flex flex-wrap items-end gap-2"
        onsubmit={(event) => {
          event.preventDefault();
          if (pending || searching) return;
          void runCoverSearch(searchQuery);
        }}
      >
        <label class="min-w-0 flex-1 text-xs font-medium text-surface-800-200" for={searchInputId}>
          <span>Search by title, author, or ISBN</span>
          <input
            id={searchInputId}
            data-cover-search-input={`${scope}-${itemId}`}
            type="search"
            maxlength="300"
            placeholder="Title, author, or ISBN…"
            class="input mt-1 min-h-9 w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
            bind:value={searchQuery}
            readonly={pending}
          />
        </label>
        <button
          type="submit"
          data-cover-search-submit={`${scope}-${itemId}`}
          class="btn btn-xs btn-reflow min-h-9 shrink-0 preset-tonal-primary inline-flex items-center gap-1"
          aria-disabled={pending || searching}
          aria-busy={searching}
        >
          <Search size={13} aria-hidden="true" />
          <span>{searching ? "Searching…" : "Find covers"}</span>
        </button>
      </form>

      {#if searchError}
        <p role="alert" class="mt-2 text-xs font-medium text-error-700-300">
          {searchError}
        </p>
      {:else if searching}
        <p class="mt-2 text-xs text-surface-700-300">
          Searching Open Library and Google Books…
        </p>
      {:else if hasSearched && searchResults.length === 0}
        <p class="mt-2 text-xs text-surface-700-300">
          No alternate catalog covers found. Try another ISBN or paste a custom HTTPS URL below.
        </p>
      {:else if searchResults.length > 0}
        <div
          class={`mt-2.5 grid gap-2 ${
            scope === "history"
              ? "grid-cols-3"
              : "grid-cols-3 sm:grid-cols-4 md:grid-cols-6"
          }`}
          data-cover-picker-results={`${scope}-${itemId}`}
        >
          {#each searchResults as option, idx (option.cover_url)}
            {const isSelected = $derived(coverUrl === option.cover_url)}
            <button
              type="button"
              data-cover-option={`${scope}-${itemId}-${idx}`}
              aria-pressed={isSelected}
              aria-label={`Use ${option.label || option.provider} cover ${idx + 1} for ${bookTitle}`}
              aria-disabled={pending}
              class={`group relative flex flex-col items-center overflow-hidden rounded-container p-1 text-left transition focus-ring ${
                isSelected
                  ? "border-primary-500 ring-2 ring-primary-500/40 preset-tonal-primary"
                  : "border-surface-300-700/60 preset-tonal-surface hover:border-primary-500/60"
              }`}
              onclick={() => void selectAlternateCover(option.cover_url)}
            >
              <div class="aspect-[2/3] w-full overflow-hidden rounded bg-surface-200-800">
                <img
                  src={option.cover_url}
                  alt=""
                  loading="lazy"
                  decoding="async"
                  class="h-full w-full object-cover"
                />
              </div>
              <span class="mt-1 line-clamp-1 w-full text-xs text-surface-700-300">
                {option.label || option.provider}
                {#if option.publish_year} · {option.publish_year}{/if}
              </span>
            </button>
          {/each}
        </div>
      {/if}

      <form
        class="mt-3 border-t border-surface-300-700/60 pt-3"
        onsubmit={submitCustomUrl}
      >
        <label class="block text-xs font-medium text-surface-800-200" for={customUrlInputId}>
          <span>Custom HTTPS cover URL</span>
          <input
            id={customUrlInputId}
            data-cover-custom-url-input={`${scope}-${itemId}`}
            type="url"
            inputmode="url"
            maxlength={MAX_COVER_URL_LENGTH}
            placeholder="https://example.org/book-cover.jpg"
            class="input mt-1 min-h-9 w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
            bind:value={customUrlDraft}
            oninput={() => {
              if (pending) return;
              localError = "";
              previewFailedUrl = "";
            }}
            readonly={pending}
          />
        </label>

        {#if livePreviewUrl && previewFailedUrl !== livePreviewUrl}
          <div class="mt-2 flex items-center gap-2.5" data-cover-custom-preview={`${scope}-${itemId}`}>
            <img
              src={livePreviewUrl}
              alt={`Preview cover for ${bookTitle}`}
              class="h-16 w-11 shrink-0 rounded-container object-cover bg-surface-500/10"
              onerror={() => {
                previewFailedUrl = livePreviewUrl;
              }}
            />
            <span class="text-xs text-surface-700-300">
              Live HTTPS cover preview
            </span>
          </div>
        {:else if livePreviewUrl && previewFailedUrl === livePreviewUrl}
          <p class="mt-1.5 text-xs text-surface-700-300" data-cover-custom-preview-fallback={`${scope}-${itemId}`}>
            Preview image could not load in the browser, but you can still save if the URL is valid.
          </p>
        {:else if previewValidation && !previewValidation.ok}
          <p role="alert" class="mt-1.5 text-xs font-medium text-error-700-300">
            {previewValidation.message}
          </p>
        {/if}

        {#if effectiveError}
          <p role="alert" data-cover-picker-error={`${scope}-${itemId}`} class="mt-1.5 text-xs font-medium text-error-700-300">
            {effectiveError}
          </p>
        {/if}

        <div class="mt-2.5 flex flex-wrap items-center justify-between gap-2">
          <button
            type="button"
            data-cover-reset-btn={`${scope}-${itemId}`}
            class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface inline-flex items-center gap-1"
            aria-disabled={pending}
            onclick={() => void handleResetCover()}
          >
            <RotateCcw size={13} aria-hidden="true" />
            <span>Reset to automatic cover</span>
          </button>
          <button
            type="submit"
            data-cover-custom-save-btn={`${scope}-${itemId}`}
            class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
            aria-disabled={pending}
            aria-busy={pending}
          >
            Save custom URL
          </button>
        </div>
      </form>
    </section>
  {/if}
</div>
