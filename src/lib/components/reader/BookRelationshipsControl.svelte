<script lang="ts">
  import { tick } from "svelte";
  import { Link2, Plus, X } from "@lucide/svelte";
  import {
    BOOK_RELATIONSHIP_OPTIONS,
    filterLinkableBooks,
    MAX_BOOK_RELATIONSHIP_NOTE_LENGTH,
    resolveRelationshipsForBook,
    type BookRelationshipBookRef,
    type BookRelationshipRecord,
    type BookRelationshipTarget,
    type BookRelationshipType,
    type LinkableBookOption,
  } from "#lib/book-relationships.js";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";

  type Props = {
    target: BookRelationshipTarget;
    relationships: readonly BookRelationshipRecord[];
    profileHeaders: Record<string, string>;
    onRelationshipsChanged: () => Promise<void> | void;
    onNavigateToBook?: (book: BookRelationshipBookRef) => void;
  };

  let {
    target,
    relationships,
    profileHeaders,
    onRelationshipsChanged,
    onNavigateToBook,
  }: Props = $props();

  let open = $state(false);
  let busyKey = $state<string | null>(null);
  let errorMessage = $state("");
  let relationshipType = $state<BookRelationshipType>("contains");
  let searchQuery = $state("");
  let selectedBook = $state<LinkableBookOption | null>(null);
  let note = $state("");
  let availableBooks = $state<LinkableBookOption[]>([]);
  let booksState = $state<"loading" | "ready" | "failed">("loading");

  async function loadLinkableBooks() {
    booksState = "loading";
    try {
      const response = await fetch("/api/relationships/books", {
        headers: { ...profileHeaders },
      });
      if (!response.ok) throw new Error();
      const payload = (await response.json()) as { books?: LinkableBookOption[] };
      availableBooks = (payload.books ?? []).map((book) => ({
        ...book,
        author: book.author ?? "",
      }));
      booksState = "ready";
    } catch {
      booksState = "failed";
    }
  }

  const resolvedRelationships = $derived(
    resolveRelationshipsForBook(relationships, target),
  );

  const filteredBooks = $derived(
    filterLinkableBooks(availableBooks, target, searchQuery, 12),
  );

  const selectedBookKey = $derived(
    selectedBook ? `${selectedBook.kind}:${selectedBook.id}` : "",
  );

  function canOpen(book: BookRelationshipBookRef) {
    return (
      book.book_type === "read" ||
      book.status === "saved" ||
      book.status === "imported"
    );
  }

  function isBusy() {
    return busyKey !== null;
  }

  async function handleRetryLoadLinkableBooks() {
    const controlKey = `${target.kind}-${target.id}`;
    const searchInput = document.querySelector<HTMLElement>(
      `[data-book-relationship-search="${controlKey}"]`,
    );
    const loadPromise = loadLinkableBooks();
    await tick();
    let parkedOnSearch = false;
    if (
      open &&
      searchInput &&
      (!document.activeElement || document.activeElement === document.body)
    ) {
      searchInput.focus();
      parkedOnSearch = true;
    }
    await loadPromise;
    await tick();
    if (!open) return;
    const canRestore =
      !document.activeElement ||
      document.activeElement === document.body ||
      (parkedOnSearch && document.activeElement === searchInput);
    if (!canRestore) return;
    if (booksState === "failed") {
      document
        .querySelector<HTMLElement>(
          `[data-book-relationships-retry="${controlKey}"]`,
        )
        ?.focus();
      return;
    }
    const nextTarget =
      document.querySelector<HTMLElement>(
        `[data-book-relationships-panel="${controlKey}"] [data-book-relationship-option]`,
      ) ?? searchInput;
    nextTarget?.focus();
  }

  function toggleOpen() {
    if (isBusy()) return;
    open = !open;
    errorMessage = "";
    if (open) {
      void loadLinkableBooks();
    } else {
      searchQuery = "";
      selectedBook = null;
      note = "";
    }
  }

  async function closePanel() {
    open = false;
    errorMessage = "";
    searchQuery = "";
    selectedBook = null;
    note = "";
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    document
      .querySelector<HTMLElement>(
        `[data-book-relationships-toggle="${target.kind}-${target.id}"]`,
      )
      ?.focus();
  }

  function handlePanelKeydown(event: KeyboardEvent) {
    if (
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented ||
      isBusy()
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    void closePanel();
  }

  async function handleAddRelationship(event: SubmitEvent) {
    event.preventDefault();
    if (isBusy()) return;
    errorMessage = "";

    if (!selectedBook) {
      errorMessage = "Select a book from your library or shortlist to link.";
      return;
    }

    const trimmedNote = note.trim();
    if (trimmedNote.length > MAX_BOOK_RELATIONSHIP_NOTE_LENGTH) {
      errorMessage = `Relationship note must be ${MAX_BOOK_RELATIONSHIP_NOTE_LENGTH} characters or fewer.`;
      return;
    }

    busyKey = "create";
    try {
      const payloadBody = {
        source_candidate_id: target.kind === "candidate" ? target.id : null,
        source_read_id: target.kind === "read" ? target.id : null,
        target_candidate_id:
          selectedBook.kind === "candidate" ? selectedBook.id : null,
        target_read_id: selectedBook.kind === "read" ? selectedBook.id : null,
        relationship_type: relationshipType,
        note: trimmedNote,
      };
      const response = await fetch("/api/relationships", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(payloadBody),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        errorMessage = payloadErrorMessage(
          payload,
          `Could not link ${target.title} to ${selectedBook.title}.`,
        );
        return;
      }
      await onRelationshipsChanged();
      await closePanel();
    } catch (error) {
      errorMessage = clientFetchErrorMessage(
        error,
        `Could not link ${target.title} to ${selectedBook.title}.`,
      );
    } finally {
      busyKey = null;
    }
  }

  async function handleDeleteRelationship(
    relId: number,
    relatedTitle: string,
  ) {
    if (isBusy()) return;
    const controlKey = `${target.kind}-${target.id}`;
    const getDeleteButtons = () => [
      ...document.querySelectorAll<HTMLElement>(
        `[data-book-relationships-control="${controlKey}"] [data-book-relationship-delete]`,
      ),
    ];
    const index = getDeleteButtons().findIndex(
      (el) => el.dataset.bookRelationshipDelete === String(relId),
    );
    busyKey = `delete-${relId}`;
    errorMessage = "";
    try {
      const response = await fetch(`/api/relationships/${relId}`, {
        method: "DELETE",
        headers: { ...profileHeaders },
      });
      const payload = (await response.json().catch(() => ({}))) as {
        message?: string;
        detail?: string;
      };
      if (!response.ok) {
        errorMessage = payloadErrorMessage(
          payload,
          `Could not remove link to ${relatedTitle}.`,
        );
        return;
      }
      await onRelationshipsChanged();
      await tick();
      if (!document.activeElement || document.activeElement === document.body) {
        const remaining = getDeleteButtons();
        const nextTarget =
          (index >= 0
            ? remaining[Math.min(index, remaining.length - 1)]
            : remaining[0]) ??
          document.querySelector<HTMLElement>(
            `[data-book-relationship-search="${controlKey}"]`,
          ) ??
          document.querySelector<HTMLElement>(
            `[data-book-relationships-toggle="${controlKey}"]`,
          );
        nextTarget?.focus();
      }
    } catch (error) {
      errorMessage = clientFetchErrorMessage(
        error,
        `Could not remove link to ${relatedTitle}.`,
      );
    } finally {
      busyKey = null;
    }
  }
</script>

<div
  class="flex flex-col gap-1.5 pt-1"
  data-book-relationships-control={`${target.kind}-${target.id}`}
>
  <div class="flex flex-wrap items-center gap-1.5">
    {#each resolvedRelationships as rel (rel.id)}
      <span
        data-book-relationship-pill={rel.id}
        data-relationship-display-type={rel.display_type}
        class="inline-flex max-w-full items-center gap-1 rounded-full border border-secondary-500/40 preset-tonal-secondary pl-2.5 pr-1 py-0.5 text-xs"
      >
        {#if canOpen(rel.related_book)}
          <button
            type="button"
            data-book-relationship-nav={rel.id}
            aria-label={`Open ${rel.display_label} link ${rel.related_book.title}${rel.note ? ` (${rel.note})` : ""}`}
            title={rel.note || `${rel.display_label}: ${rel.related_book.title}`}
            class="inline-flex min-h-7 max-w-56 items-center gap-1 truncate text-left hover:underline focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-500"
            onclick={() => onNavigateToBook?.(rel.related_book)}
          >
            <span class="font-semibold">{rel.display_label}:</span>
            <span class="truncate">{rel.related_book.title}</span>
          </button>
        {:else}
          <span
            title={rel.note || "No longer on your shortlist"}
            class="inline-flex min-h-7 max-w-56 items-center gap-1 truncate"
          >
            <span class="font-semibold">{rel.display_label}:</span>
            <span class="truncate">{rel.related_book.title}</span>
          </span>
        {/if}
        <button
          type="button"
          data-book-relationship-delete={rel.id}
          aria-label={`Remove ${rel.display_label} link to ${rel.related_book.title} from ${target.title}`}
          aria-busy={busyKey === `delete-${rel.id}`}
          aria-disabled={isBusy()}
          class="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full hover:preset-tonal-error focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-primary-500"
          onclick={() =>
            void handleDeleteRelationship(rel.id, rel.related_book.title)}
        >
          <X size={12} aria-hidden="true" />
        </button>
      </span>
    {/each}

    <button
      type="button"
      data-book-relationships-toggle={`${target.kind}-${target.id}`}
      aria-expanded={open}
      aria-label={resolvedRelationships.length > 0
        ? `Manage ${resolvedRelationships.length} book links for ${target.title}`
        : `Add book link for ${target.title}`}
      class="btn btn-xs btn-reflow min-h-9 gap-1 border border-surface-400-600/40 preset-tonal-surface"
      onclick={toggleOpen}
    >
      <Link2 size={13} aria-hidden="true" />
      <span>
        {resolvedRelationships.length > 0
          ? `Links (${resolvedRelationships.length})`
          : "Link book"}
      </span>
    </button>
  </div>

  {#if errorMessage && !open}
    <p role="alert" class="text-xs font-medium text-error-600-400">
      {errorMessage}
    </p>
  {/if}

  {#if open}
    <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
    <form
      aria-label={`Add book link for ${target.title}`}
      data-book-relationships-panel={`${target.kind}-${target.id}`}
      class="mt-1 flex flex-col gap-2 rounded-xl border border-surface-400-600/40 preset-tonal-surface p-3 text-xs"
      onkeydown={handlePanelKeydown}
      onsubmit={handleAddRelationship}
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <span class="font-semibold text-surface-900-100">
          Link related book
        </span>
        <button
          type="button"
          aria-disabled={isBusy()}
          aria-label={`Close book link editor for ${target.title}`}
          class="btn btn-xs min-h-8 preset-tonal-surface"
          onclick={() => {
            if (!isBusy()) void closePanel();
          }}
        >
          <X size={12} aria-hidden="true" />
          <span>Close</span>
        </button>
      </div>

      <div class="grid gap-2 sm:grid-cols-2">
        <label class="flex flex-col gap-1">
          <span class="text-[11px] font-medium text-surface-700-300">
            Relationship type
          </span>
          <select
            data-book-relationship-type-select={`${target.kind}-${target.id}`}
            aria-label={`Relationship type for ${target.title}`}
            bind:value={relationshipType}
            class="select min-h-9 rounded-lg px-2 py-1 text-xs preset-tonal-surface"
          >
            {#each BOOK_RELATIONSHIP_OPTIONS as opt (opt.value)}
              <option value={opt.value}>{opt.label}</option>
            {/each}
          </select>
        </label>

        <label class="flex flex-col gap-1">
          <span class="text-[11px] font-medium text-surface-700-300">
            Search library &amp; shortlist
          </span>
          <input
            type="search"
            data-book-relationship-search={`${target.kind}-${target.id}`}
            aria-label={`Search books to link with ${target.title}`}
            placeholder="Title or author…"
            bind:value={searchQuery}
            class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
          />
        </label>
      </div>

      <div
        role="group"
        aria-label={`Matching books to link with ${target.title}`}
        class="flex max-h-36 flex-col gap-1 overflow-y-auto rounded-lg border border-surface-400-600/30 p-1.5"
      >
        {#if booksState === "loading"}
          <p role="status" class="px-2 py-1 text-[11px] text-surface-600-400">
            Loading books…
          </p>
        {:else if booksState === "failed"}
          <div class="flex flex-wrap items-center justify-between gap-2 px-2 py-1">
            <p role="alert" class="text-[11px] font-medium text-error-600-400">
              Books could not be loaded.
            </p>
            <button
              type="button"
              data-book-relationships-retry={`${target.kind}-${target.id}`}
              aria-label={`Retry loading books to link with ${target.title}`}
              class="btn btn-xs min-h-8 border border-surface-400-600/40 preset-tonal-surface"
              onclick={() => void handleRetryLoadLinkableBooks()}
            >
              Retry
            </button>
          </div>
        {:else if filteredBooks.length === 0}
          <p class="px-2 py-1 text-[11px] text-surface-600-400">
            No matching books in your library or shortlist.
          </p>
        {:else}
          {#each filteredBooks as option (`${option.kind}:${option.id}`)}
            {@const optionKey = `${option.kind}:${option.id}`}
            {@const isSelected = selectedBookKey === optionKey}
            <button
              type="button"
              data-book-relationship-option={optionKey}
              aria-pressed={isSelected}
              aria-label={`Select ${option.title}${option.author ? ` by ${option.author}` : ""} (${option.kind === "read" ? "Read" : "Shortlist"}) for ${target.title}`}
              class={`flex w-full items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left transition-colors ${
                isSelected
                  ? "border border-primary-500/60 preset-tonal-primary font-semibold"
                  : "hover:preset-tonal-secondary/40"
              }`}
              onclick={() => {
                selectedBook = option;
                errorMessage = "";
              }}
            >
              <span class="min-w-0 truncate">
                <span class="truncate">{option.title}</span>
                {#if option.author}
                  <span class="text-surface-600-400"> · {option.author}</span>
                {/if}
              </span>
              <span class="shrink-0 rounded-full border border-surface-400-600/40 px-1.5 py-0.5 text-[10px]">
                {option.kind === "read" ? "Read" : "Shortlist"}
              </span>
            </button>
          {/each}
        {/if}
      </div>

      <label class="flex flex-col gap-1">
        <span class="text-[11px] font-medium text-surface-700-300">
          Optional note (up to {MAX_BOOK_RELATIONSHIP_NOTE_LENGTH} characters)
        </span>
        <input
          type="text"
          data-book-relationship-note={`${target.kind}-${target.id}`}
          aria-label={`Relationship note for ${target.title}`}
          maxlength={MAX_BOOK_RELATIONSHIP_NOTE_LENGTH}
          placeholder="e.g., Book 1 in the trilogy omnibus"
          bind:value={note}
          class="input min-h-9 rounded-lg px-2.5 py-1 text-xs preset-tonal-surface"
        />
      </label>

      {#if errorMessage}
        <p role="alert" class="text-xs font-medium text-error-600-400">
          {errorMessage}
        </p>
      {/if}

      <div class="flex flex-wrap items-center justify-end gap-2">
        <button
          type="button"
          aria-disabled={isBusy()}
          aria-label={`Cancel adding book link for ${target.title}`}
          class="btn btn-xs min-h-9 preset-tonal-surface"
          onclick={() => {
            if (!isBusy()) void closePanel();
          }}
        >
          Cancel
        </button>
        <button
          type="submit"
          data-book-relationship-submit={`${target.kind}-${target.id}`}
          aria-label={`Save book link for ${target.title}`}
          aria-busy={busyKey === "create"}
          aria-disabled={isBusy()}
          class="btn btn-xs min-h-9 gap-1 preset-filled-primary-500"
        >
          <Plus size={13} aria-hidden="true" />
          <span>{busyKey === "create" ? "Saving…" : "Add link"}</span>
        </button>
      </div>
    </form>
  {/if}
</div>
