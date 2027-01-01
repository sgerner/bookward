<script lang="ts">
  import {
    BookCheck,
    Bookmark,
    BookOpen,
    Check,
    Plus,
    RefreshCw,
    RotateCcw,
    ScanBarcode,
    Trash2,
    TriangleAlert,
    X,
  } from "@lucide/svelte";
  import {
    BATCH_ISBN_RESOLVE_CONCURRENCY,
    MAX_BATCH_ISBN_QUEUE_SIZE,
    createBoundedConcurrencyQueue,
    createQueuedBatchIsbnItem,
    isLibraryStatusExisting,
    normalizeBookBatchIsbn,
    parseBatchIsbnInput,
    parseBatchTagsInput,
    type BatchIsbnCommitResponse,
    type BatchIsbnDefaults,
    type BatchIsbnDestination,
    type BatchIsbnQueueItem,
    type BatchIsbnResolvedPayload,
  } from "#lib/batch-isbn-queue.js";
  import { BOOK_FORMAT_OPTIONS, type BookFormat } from "#lib/book-format.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import {
    MAX_ACQUISITION_SOURCE_LENGTH,
    MAX_SHELF_LOCATION_LENGTH,
  } from "#lib/shelf-acquisition.js";
  import type { ActionResponseData, LibraryStatus } from "./types.js";

  export type BatchIsbnResolver = (
    isbn: string,
  ) => Promise<BatchIsbnResolvedPayload>;

  export type BatchIsbnCommitter = (payload: {
    destination: BatchIsbnDestination;
    defaults: {
      owned: boolean;
      book_format: BookFormat | null;
      shelf_location: string | null;
      acquisition_source: string | null;
      tags: string[];
    };
    items: Array<{
      isbn: string;
      candidate_id: number;
      skip: boolean;
    }>;
  }) => Promise<{
    message: string;
    responseData?: ActionResponseData;
    commit: BatchIsbnCommitResponse;
  }>;

  let {
    profileId = null,
    activeView = "sources",
    canScanIsbn = false,
    onOpenScanner,
    onQueueCountChange,
    onCommitSuccess,
    resolveIsbn = defaultResolveIsbn,
    commitBatch = defaultCommitBatch,
  }: {
    profileId?: string | null;
    activeView?: string;
    canScanIsbn?: boolean;
    onOpenScanner?: (opener: HTMLElement | null) => void;
    onQueueCountChange?: (count: number) => void;
    onCommitSuccess?: (data?: ActionResponseData) => void;
    resolveIsbn?: BatchIsbnResolver;
    commitBatch?: BatchIsbnCommitter;
  } = $props();

  let defaults = $state<BatchIsbnDefaults>({
    destination: "shortlist",
    owned: true,
    book_format: "print",
    shelf_location: "",
    acquisition_source: "",
    tagsInput: "",
  });

  let batchInputText = $state("");
  let batchInputEl = $state<HTMLTextAreaElement | null>(null);
  let queue = $state<BatchIsbnQueueItem[]>([]);
  let invalidEntries = $state<Array<{ raw: string; reason: string }>>([]);
  let duplicateNotice = $state("");
  let commitError = $state("");
  let commitSummary = $state("");
  let committing = $state(false);
  let statusMessage = $state("");
  let statusSeq = $state(0);

  const resolvePool = createBoundedConcurrencyQueue(BATCH_ISBN_RESOLVE_CONCURRENCY);
  let resolveGeneration = 0;
  let initializedProfile = false;
  let lastProfileId: string | null = null;

  $effect(() => {
    const nextProfileId = profileId ?? null;
    if (!initializedProfile) {
      initializedProfile = true;
      lastProfileId = nextProfileId;
      return;
    }
    if (nextProfileId !== lastProfileId) {
      lastProfileId = nextProfileId;
      resolveGeneration += 1;
      resolvePool.clearPending();
      queue = [];
      invalidEntries = [];
      duplicateNotice = "";
      commitError = "";
      commitSummary = "";
      statusMessage = "";
      committing = false;
    }
  });

  const normalizedTags = $derived(parseBatchTagsInput(defaults.tagsInput));
  const resolvingCount = $derived(
    queue.filter((item) => item.status === "queued" || item.status === "resolving").length,
  );
  const unresolvedCount = $derived(
    queue.filter((item) => item.status === "unresolved").length,
  );
  const failedCount = $derived(
    queue.filter((item) => item.status === "failed").length,
  );
  const committableItems = $derived(
    queue.filter(
      (item) =>
        (item.status === "resolved" || item.status === "failed") &&
        item.candidate_id !== null &&
        item.candidate_id > 0,
    ),
  );
  const activeCommitCount = $derived(
    committableItems.filter((item) => !item.skipIfInLibrary).length,
  );
  const skippedPlannedCount = $derived(
    committableItems.filter((item) => item.skipIfInLibrary).length,
  );
  const completedCount = $derived(
    queue.filter((item) => item.status === "added" || item.status === "skipped").length,
  );

  $effect(() => {
    onQueueCountChange?.(queue.length);
  });

  function announce(message: string) {
    statusMessage = message;
    statusSeq += 1;
  }

  function extractActionError(parsed: unknown, fallback: string): string {
    if (parsed && typeof parsed === "object") {
      const record = parsed as Record<string, unknown>;
      if (typeof record.message === "string" && record.message.trim()) {
        return record.message.trim();
      }
      if (record.data && typeof record.data === "object") {
        const dataRecord = record.data as Record<string, unknown>;
        if (typeof dataRecord.message === "string" && dataRecord.message.trim()) {
          return dataRecord.message.trim();
        }
      }
      if (record.error && typeof record.error === "object") {
        const errRecord = record.error as Record<string, unknown>;
        if (typeof errRecord.message === "string" && errRecord.message.trim()) {
          return errRecord.message.trim();
        }
      }
    }
    return fallback;
  }

  async function postSvelteKitAction<TData>(
    actionPath: string,
    fields: Record<string, string>,
    fallbackError: string,
  ): Promise<TData> {
    const body = new URLSearchParams();
    if (profileId) {
      body.set("__profile_id", profileId);
    }
    if (activeView) {
      body.set("view", activeView);
    }
    for (const [key, value] of Object.entries(fields)) {
      body.set(key, value);
    }

    const headers: Record<string, string> = {
      "content-type": "application/x-www-form-urlencoded",
      "x-sveltekit-action": "true",
    };
    if (profileId) {
      headers["x-bookward-profile"] = profileId;
    }

    const response = await fetch(actionPath, {
      method: "POST",
      headers,
      body,
    });
    const rawText = await response.text();
    let parsed: unknown = null;
    try {
      const { deserialize } = await import("$app/forms");
      if (typeof deserialize === "function") {
        parsed = deserialize(rawText);
      }
    } catch {
      parsed = null;
    }
    if (!parsed && rawText) {
      try {
        parsed = JSON.parse(rawText);
      } catch {
        parsed = null;
      }
    }

    if (!response.ok) {
      throw new Error(extractActionError(parsed, fallbackError));
    }

    if (parsed && typeof parsed === "object") {
      const actionResult = parsed as { type?: string; data?: TData };
      if (actionResult.type === "failure" || actionResult.type === "error") {
        throw new Error(extractActionError(parsed, fallbackError));
      }
      if (actionResult.type === "success" && actionResult.data) {
        return actionResult.data;
      }
    }

    throw new Error(fallbackError);
  }

  async function defaultResolveIsbn(isbn: string): Promise<BatchIsbnResolvedPayload> {
    const data = await postSvelteKitAction<{
      batchIsbnResolved?: BatchIsbnResolvedPayload;
      message?: string;
    }>(
      "?/resolveBatchIsbn",
      { isbn },
      "No catalog record was found for that ISBN.",
    );
    if (!data?.batchIsbnResolved) {
      throw new Error(data?.message || "No catalog record was found for that ISBN.");
    }
    return data.batchIsbnResolved;
  }

  async function defaultCommitBatch(payload: {
    destination: BatchIsbnDestination;
    defaults: {
      owned: boolean;
      book_format: BookFormat | null;
      shelf_location: string | null;
      acquisition_source: string | null;
      tags: string[];
    };
    items: Array<{
      isbn: string;
      candidate_id: number;
      skip: boolean;
    }>;
  }): Promise<{
    message: string;
    responseData?: ActionResponseData;
    commit: BatchIsbnCommitResponse;
  }> {
    const data = await postSvelteKitAction<{
      message?: string;
      reloadWorkspace?: boolean;
      delta?: ActionResponseData["delta"];
      batchIsbnCommit?: BatchIsbnCommitResponse;
    }>(
      "?/commitBatchIsbn",
      { payload: JSON.stringify(payload) },
      "Could not commit the ISBN queue.",
    );
    if (!data?.batchIsbnCommit) {
      throw new Error(data?.message || "Could not commit the ISBN queue.");
    }
    return {
      message: data.message || "Batch ISBN queue committed.",
      responseData: {
        message: data.message,
        reloadWorkspace: data.reloadWorkspace,
        delta: data.delta,
      },
      commit: data.batchIsbnCommit,
    };
  }

  function updateQueueItem(
    isbn: string,
    updater: (item: BatchIsbnQueueItem) => BatchIsbnQueueItem,
  ) {
    let changed = false;
    const next = queue.map((item) => {
      if (item.isbn !== isbn) return item;
      changed = true;
      return updater(item);
    });
    if (changed) {
      queue = next;
    }
  }

  function startResolveItem(isbn: string) {
    const generation = resolveGeneration;
    updateQueueItem(isbn, (item) => ({
      ...item,
      status: "queued",
      error: null,
      commitMessage: null,
    }));

    void resolvePool
      .enqueue(async () => {
        if (generation !== resolveGeneration || !queue.some((entry) => entry.isbn === isbn)) return;
        updateQueueItem(isbn, (item) =>
          item.status === "queued" ? { ...item, status: "resolving", error: null } : item,
        );
        const resolved = await resolveIsbn(isbn);
        if (generation !== resolveGeneration || !queue.some((entry) => entry.isbn === isbn)) return;
        const alreadyInLibrary = isLibraryStatusExisting(resolved.library_status);
        updateQueueItem(isbn, (item) => ({
          ...item,
          status: "resolved",
          skipIfInLibrary: alreadyInLibrary,
          candidate_id: resolved.candidate_id,
          title: resolved.title,
          author: resolved.author,
          cover_url: resolved.cover_url,
          isbn13: resolved.isbn13 || item.isbn,
          isbn10: resolved.isbn10 || "",
          release_date: resolved.release_date,
          date_kind: resolved.date_kind || "unknown",
          library_status: resolved.library_status,
          library_rating: resolved.library_rating,
          score: resolved.score,
          verdict: resolved.verdict,
          error: null,
        }));
      })
      .catch((error: unknown) => {
        if (generation !== resolveGeneration || !queue.some((entry) => entry.isbn === isbn)) return;
        const errMessage =
          error instanceof Error && error.message.trim()
            ? error.message.trim()
            : "Could not resolve this ISBN from Open Library or Google Books.";
        updateQueueItem(isbn, (item) => ({
          ...item,
          status: "unresolved",
          error: errMessage,
        }));
      });
  }

  function stageRawIsbns(rawText: string) {
    commitError = "";
    commitSummary = "";
    const existingSet = new Set(queue.map((item) => item.isbn));
    const parsed = parseBatchIsbnInput(rawText, existingSet, MAX_BATCH_ISBN_QUEUE_SIZE);

    invalidEntries = parsed.invalid;
    if (parsed.duplicates.length > 0) {
      duplicateNotice = `Skipped ${parsed.duplicates.length} duplicate ISBN${parsed.duplicates.length === 1 ? "" : "s"} already in the queue.`;
    } else if (parsed.truncated > 0) {
      duplicateNotice = `Queue limit (${MAX_BATCH_ISBN_QUEUE_SIZE}) reached; ${parsed.truncated} extra ISBN${parsed.truncated === 1 ? "" : "s"} not added.`;
    } else {
      duplicateNotice = "";
    }

    if (parsed.accepted.length > 0) {
      const newItems = parsed.accepted.map(({ isbn, raw }) =>
        createQueuedBatchIsbnItem(isbn, raw),
      );
      queue = [...queue, ...newItems];
      for (const item of newItems) {
        startResolveItem(item.isbn);
      }
      announce(
        `Queued ${parsed.accepted.length} ISBN${parsed.accepted.length === 1 ? "" : "s"} for lookup.${parsed.invalid.length > 0 ? ` ${parsed.invalid.length} invalid line${parsed.invalid.length === 1 ? "" : "s"} rejected.` : ""}`,
      );
    } else if (parsed.invalid.length > 0) {
      announce(
        `Rejected ${parsed.invalid.length} invalid ISBN line${parsed.invalid.length === 1 ? "" : "s"}.`,
      );
    } else if (parsed.duplicates.length > 0) {
      announce(duplicateNotice);
    }
  }

  export function enqueueScannedIsbn(rawIsbn: string): {
    status: "queued" | "duplicate";
    count: number;
    message: string;
  } {
    const canonical = normalizeBookBatchIsbn(rawIsbn);
    if (!canonical) {
      return {
        status: "duplicate",
        count: queue.length,
        message: "Scanned barcode was not a valid book ISBN.",
      };
    }
    if (queue.some((item) => item.isbn === canonical)) {
      return {
        status: "duplicate",
        count: queue.length,
        message: `ISBN ${canonical} is already in the queue.`,
      };
    }
    if (queue.length >= MAX_BATCH_ISBN_QUEUE_SIZE) {
      return {
        status: "duplicate",
        count: queue.length,
        message: `Queue limit of ${MAX_BATCH_ISBN_QUEUE_SIZE} books reached.`,
      };
    }
    const newItem = createQueuedBatchIsbnItem(canonical, rawIsbn);
    queue = [...queue, newItem];
    startResolveItem(canonical);
    const nextCount = queue.length;
    announce(`Queued scanned ISBN ${canonical}. ${nextCount} in queue.`);
    return {
      status: "queued",
      count: nextCount,
      message: `Queued ISBN ${canonical}. ${nextCount} ${nextCount === 1 ? "book" : "books"} in queue. Ready for next barcode.`,
    };
  }

  function handleAddInputSubmit(event?: SubmitEvent) {
    event?.preventDefault();
    const raw = batchInputText.trim();
    if (!raw) return;
    stageRawIsbns(raw);
    batchInputText = "";
    batchInputEl?.focus();
  }

  function handleInputKeydown(event: KeyboardEvent) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      handleAddInputSubmit();
    }
  }

  function handleInputPaste(event: ClipboardEvent) {
    const pasted = event.clipboardData?.getData("text") ?? "";
    if (!pasted.trim()) return;
    if (/[\r\n,;]/.test(pasted)) {
      event.preventDefault();
      const combined = batchInputText.trim()
        ? `${batchInputText.trim()}\n${pasted}`
        : pasted;
      stageRawIsbns(combined);
      batchInputText = "";
    }
  }

  function removeItem(isbn: string) {
    const target = queue.find((item) => item.isbn === isbn);
    queue = queue.filter((item) => item.isbn !== isbn);
    if (target) {
      announce(`Removed ${target.title || `ISBN ${isbn}`} from the queue.`);
    }
  }

  function clearCompleted() {
    queue = queue.filter(
      (item) => item.status !== "added" && item.status !== "skipped",
    );
    commitSummary = "";
    announce("Cleared completed items from the queue.");
  }

  function clearAll() {
    resolveGeneration += 1;
    resolvePool.clearPending();
    queue = [];
    invalidEntries = [];
    duplicateNotice = "";
    commitError = "";
    commitSummary = "";
    announce("Cleared the batch ISBN queue.");
  }

  async function commitSelectedItems(itemsToCommit: BatchIsbnQueueItem[]) {
    const validTargets = itemsToCommit.filter(
      (item) => item.candidate_id !== null && item.candidate_id > 0,
    );
    if (validTargets.length === 0 || committing) return;

    const generation = resolveGeneration;
    committing = true;
    commitError = "";
    commitSummary = "";

    const targetIsbns = new Set(validTargets.map((item) => item.isbn));
    queue = queue.map((item) =>
      targetIsbns.has(item.isbn)
        ? { ...item, status: "committing", error: null, commitMessage: null }
        : item,
    );

    try {
      const response = await commitBatch({
        destination: defaults.destination,
        defaults: {
          owned: defaults.owned,
          book_format: defaults.book_format ? defaults.book_format : null,
          shelf_location: defaults.shelf_location.trim() || null,
          acquisition_source: defaults.acquisition_source.trim() || null,
          tags: normalizedTags,
        },
        items: validTargets.map((item) => ({
          isbn: item.isbn,
          candidate_id: item.candidate_id as number,
          skip: item.skipIfInLibrary,
        })),
      });

      if (generation !== resolveGeneration) return;

      const byIsbn = new Map(
        response.commit.results.map((entry) => [entry.isbn, entry]),
      );

      queue = queue.map((item) => {
        const result = byIsbn.get(item.isbn);
        if (!result) {
          if (!targetIsbns.has(item.isbn)) return item;
          const fallbackMessage = "No commit result was returned for this ISBN.";
          return {
            ...item,
            status: "failed",
            error: fallbackMessage,
            commitMessage: fallbackMessage,
          };
        }
        return {
          ...item,
          status: result.status,
          library_status:
            result.library_status !== undefined
              ? result.library_status
              : item.library_status,
          error: result.status === "failed" ? result.message : null,
          commitMessage: result.message,
        };
      });

      commitSummary = response.message;
      announce(response.message);
      if (response.commit.addedCount > 0) {
        onCommitSuccess?.(response.responseData);
      }
    } catch (error) {
      if (generation !== resolveGeneration) return;
      const errMessage =
        error instanceof Error && error.message.trim()
          ? error.message.trim()
          : "Could not commit the ISBN queue.";
      commitError = errMessage;
      queue = queue.map((item) =>
        targetIsbns.has(item.isbn)
          ? { ...item, status: "failed", error: errMessage, commitMessage: errMessage }
          : item,
      );
      announce(errMessage);
    } finally {
      if (generation === resolveGeneration) {
        committing = false;
      }
    }
  }

  function libraryStatusLabel(
    status: LibraryStatus | null | undefined,
    rating?: number | null,
  ): string {
    switch (status) {
      case "read":
        return rating != null && rating > 0
          ? `Already read (${rating}★)`
          : "Already read";
      case "currently-reading":
        return "Currently reading";
      case "did-not-finish":
      case "dnf":
        return "Did not finish";
      case "to-read":
        return "On reading list";
      case "saved":
      case "imported":
        return "In Shortlist";
      case "maybe_later":
        return "Snoozed";
      case "rejected":
        return "Passed";
      default:
        return "";
    }
  }

  function libraryStatusBadgeClass(status: LibraryStatus | null | undefined): string {
    switch (status) {
      case "read":
        return "preset-filled-success-500";
      case "currently-reading":
      case "to-read":
      case "saved":
      case "imported":
        return "preset-filled-primary-500";
      case "maybe_later":
        return "preset-filled-warning-500";
      case "did-not-finish":
      case "dnf":
      case "rejected":
        return "preset-tonal-surface";
      default:
        return "preset-tonal-surface";
    }
  }

  function formatYear(releaseDate: string | null, dateKind: string): string {
    const raw = (releaseDate ?? "").trim();
    if (!raw) return "";
    if (dateKind === "year" || /^\d{4}$/.test(raw) || raw.endsWith("-01-01")) {
      return raw.slice(0, 4);
    }
    return raw;
  }
</script>

<div class="space-y-4" data-batch-isbn-queue>
  <StatusRegion
    message={statusMessage}
    contextKey={statusSeq > 0 ? `batch-isbn-${statusSeq}` : undefined}
    immediate={true}
  />

  <fieldset
    class="space-y-3 rounded-container border border-surface-300-700/70 bg-surface-500/5 p-4"
    data-batch-prefill-defaults
  >
    <legend class="px-1 text-xs font-semibold uppercase tracking-wide text-surface-700-300">
      Pre-fill defaults for this batch
    </legend>
    <div class="grid min-w-0 gap-3 sm:grid-cols-2 lg:grid-cols-3">
      <label class="block min-w-0 text-xs font-medium text-surface-800-200">
        Destination
        <select
          class="select mt-1 w-full min-w-0"
          name="batch_destination"
          data-batch-default="destination"
          bind:value={defaults.destination}
        >
          <option value="shortlist">Shortlist</option>
          <option value="read">Mark Read</option>
        </select>
      </label>

      <label class="block min-w-0 text-xs font-medium text-surface-800-200">
        Format
        <select
          class="select mt-1 w-full min-w-0"
          name="batch_book_format"
          data-batch-default="book_format"
          bind:value={defaults.book_format}
        >
          <option value="">Unspecified</option>
          {#each BOOK_FORMAT_OPTIONS as opt (opt.value)}
            <option value={opt.value}>{opt.label}</option>
          {/each}
        </select>
      </label>

      <label class="block min-w-0 text-xs font-medium text-surface-800-200">
        Shelf location
        <input
          class="input mt-1 w-full min-w-0"
          type="text"
          name="batch_shelf_location"
          data-batch-default="shelf_location"
          maxlength={MAX_SHELF_LOCATION_LENGTH}
          placeholder="e.g. Living room > Shelf 2"
          bind:value={defaults.shelf_location}
        />
      </label>

      <label class="block min-w-0 text-xs font-medium text-surface-800-200">
        Acquisition source
        <input
          class="input mt-1 w-full min-w-0"
          type="text"
          name="batch_acquisition_source"
          data-batch-default="acquisition_source"
          maxlength={MAX_ACQUISITION_SOURCE_LENGTH}
          placeholder="e.g. Powell's, Library sale"
          bind:value={defaults.acquisition_source}
        />
      </label>

      <label class="block min-w-0 text-xs font-medium text-surface-800-200 sm:col-span-2 lg:col-span-1">
        Personal tags
        <input
          class="input mt-1 w-full min-w-0"
          type="text"
          name="batch_tags"
          data-batch-default="tags"
          placeholder="Comma-separated, e.g. sci-fi, signed"
          bind:value={defaults.tagsInput}
        />
      </label>

      <div class="flex items-end pb-1">
        <label class="inline-flex min-h-10 cursor-pointer items-center gap-2 text-sm font-medium text-surface-900-100">
          <input
            type="checkbox"
            class="checkbox"
            name="batch_owned"
            data-batch-default="owned"
            bind:checked={defaults.owned}
          />
          <span>Owned copy</span>
        </label>
      </div>
    </div>

    {#if normalizedTags.length > 0}
      <div class="flex flex-wrap items-center gap-1.5" aria-label="Pre-filled personal tags">
        <span class="text-xs text-surface-700-300">Tags to apply:</span>
        {#each normalizedTags as tag (tag)}
          <span class="badge preset-tonal-primary text-xs">{tag}</span>
        {/each}
      </div>
    {/if}
  </fieldset>

  <form
    class="space-y-2.5"
    aria-label="Add ISBNs to batch queue"
    onsubmit={handleAddInputSubmit}
    novalidate
  >
    <p id="batch-isbn-guidance" class="text-xs text-surface-700-300">
      Scan barcodes continuously with your camera or USB scanner (press Enter after each ISBN), or paste a multi-line list of 10-digit or 13-digit ISBNs.
    </p>
    <div class="flex flex-col gap-2 sm:flex-row sm:items-end">
      <label class="block min-w-0 flex-1 text-sm font-medium text-surface-800-200">
        ISBNs to stage
        <textarea
          bind:this={batchInputEl}
          class="textarea mt-1.5 w-full min-w-0 max-w-full"
          rows={2}
          name="batch_isbns"
          data-batch-isbn-input
          placeholder="Scan or type an ISBN and press Enter, or paste one ISBN per line"
          bind:value={batchInputText}
          onkeydown={handleInputKeydown}
          onpaste={handleInputPaste}
          aria-describedby="batch-isbn-guidance"
        ></textarea>
      </label>
      <div class="flex flex-wrap gap-2 sm:shrink-0">
        {#if canScanIsbn && onOpenScanner}
          <button
            type="button"
            data-batch-scan-stack
            class="btn btn-reflow min-h-11 preset-tonal-secondary"
            onclick={(event) => onOpenScanner?.(event.currentTarget)}
          >
            <ScanBarcode size={16} />
            Scan stack
          </button>
        {/if}
        <button
          type="submit"
          data-batch-add-isbns
          class="btn btn-reflow min-h-11 preset-filled-primary-500"
        >
          <Plus size={16} />
          Add ISBNs
        </button>
      </div>
    </div>
  </form>

  {#if invalidEntries.length > 0}
    <div
      role="alert"
      data-batch-invalid-alert
      class="space-y-1.5 rounded-container border border-warning-500/40 bg-warning-500/10 p-3 text-xs text-warning-900-100"
    >
      <div class="flex items-start justify-between gap-2">
        <p class="font-semibold">
          {invalidEntries.length} invalid ISBN{invalidEntries.length === 1 ? "" : "s"} skipped:
        </p>
        <button
          type="button"
          class="btn btn-icon btn-sm min-h-8 min-w-8 preset-tonal-surface"
          aria-label="Dismiss invalid ISBN warning"
          onclick={() => (invalidEntries = [])}
        >
          <X size={14} />
        </button>
      </div>
      <ul class="space-y-0.5">
        {#each invalidEntries.slice(0, 6) as entry, idx (`${entry.raw}-${idx}`)}
          <li class="text-reflow">
            <span class="font-mono">{entry.raw}</span> — {entry.reason}
          </li>
        {/each}
        {#if invalidEntries.length > 6}
          <li>…and {invalidEntries.length - 6} more invalid entries.</li>
        {/if}
      </ul>
    </div>
  {/if}

  {#if duplicateNotice}
    <p class="text-xs text-surface-700-300" data-batch-duplicate-notice>
      {duplicateNotice}
    </p>
  {/if}

  {#if commitError}
    <InlineAlert size="sm" message={commitError} />
  {/if}

  {#if commitSummary}
    <div
      data-batch-commit-summary
      role={failedCount > 0 ? "alert" : "status"}
      class={`flex items-center gap-2 rounded-container border px-3 py-2 text-xs font-medium ${
        failedCount > 0
          ? "border-warning-500/40 bg-warning-500/10 text-warning-900-100"
          : "border-success-500/40 bg-success-500/10 text-success-900-100"
      }`}
    >
      {#if failedCount > 0}
        <TriangleAlert size={15} aria-hidden="true" />
      {:else}
        <Check size={15} aria-hidden="true" />
      {/if}
      <span>{commitSummary}</span>
    </div>
  {/if}

  {#if queue.length > 0}
    <div class="space-y-3" data-batch-queue-section>
      <div class="flex flex-wrap items-center justify-between gap-2">
        <p class="text-xs font-semibold text-surface-700-300" data-batch-queue-counts>
          Staged queue ({queue.length})
          {#if resolvingCount > 0}
            · {resolvingCount} looking up
          {/if}
          {#if activeCommitCount > 0}
            · {activeCommitCount} ready
          {/if}
          {#if skippedPlannedCount > 0}
            · {skippedPlannedCount} set to skip
          {/if}
          {#if unresolvedCount + failedCount > 0}
            · {unresolvedCount + failedCount} need attention
          {/if}
        </p>
        <div class="flex flex-wrap items-center gap-2">
          {#if completedCount > 0}
            <button
              type="button"
              data-batch-clear-completed
              class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
              onclick={clearCompleted}
            >
              Clear completed
            </button>
          {/if}
          <button
            type="button"
            data-batch-clear-all
            class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
            onclick={clearAll}
          >
            <Trash2 size={14} />
            Clear queue
          </button>
        </div>
      </div>

      <ul class="space-y-2" aria-label="Staged ISBN queue">
        {#each queue as item (item.isbn)}
          {const yearDisplay = $derived(formatYear(item.release_date, item.date_kind))}
          <li
            data-batch-queue-row={item.isbn}
            data-row-status={item.status}
            class="flex min-w-0 flex-col gap-3 rounded-container border border-surface-300-700/70 bg-surface-50-950/60 p-3 sm:flex-row sm:items-start"
          >
            {#if item.cover_url}
              <img
                src={item.cover_url}
                alt={`Cover of ${item.title || item.isbn}`}
                class="h-16 w-11 shrink-0 rounded object-cover shadow-sm"
              />
            {:else}
              <div
                class="flex h-16 w-11 shrink-0 items-center justify-center rounded-container bg-surface-500/10 text-surface-700-300"
                aria-hidden="true"
              >
                {#if item.status === "queued" || item.status === "resolving"}
                  <RefreshCw size={16} class="animate-spin motion-reduce:animate-none" />
                {:else if item.status === "unresolved" || item.status === "failed"}
                  <TriangleAlert size={16} class="text-warning-600-400" />
                {:else}
                  <BookOpen size={16} />
                {/if}
              </div>
            {/if}

            <div class="min-w-0 flex-1 space-y-1">
              <div class="flex flex-wrap items-start justify-between gap-2">
                <div class="min-w-0">
                  <p class="text-reflow text-sm font-semibold text-surface-950-50">
                    {#if item.title}
                      {item.title}
                    {:else if item.status === "queued" || item.status === "resolving"}
                      Looking up ISBN {item.isbn}…
                    {:else}
                      Unresolved ISBN {item.isbn}
                    {/if}
                  </p>
                  {#if item.author}
                    <p class="text-xs text-surface-700-300">
                      {item.author}{#if yearDisplay}{" · "}{yearDisplay}{/if}
                    </p>
                  {/if}
                  <p class="font-mono text-xs text-surface-700-300">
                    ISBN {item.isbn13 || item.isbn}
                  </p>
                </div>

                <div class="flex flex-wrap items-center gap-1.5">
                  {#if item.library_status}
                    <span
                      data-batch-library-status={item.library_status}
                      class={`badge text-xs font-medium ${libraryStatusBadgeClass(item.library_status)}`}
                    >
                      {libraryStatusLabel(item.library_status, item.library_rating)}
                    </span>
                  {/if}

                  {#if item.status === "queued" || item.status === "resolving"}
                    <span class="badge preset-tonal-surface text-xs">Resolving…</span>
                  {:else if item.status === "committing"}
                    <span class="badge preset-tonal-primary text-xs">Saving…</span>
                  {:else if item.status === "added"}
                    <span class="badge preset-filled-success-500 text-xs">Added</span>
                  {:else if item.status === "skipped"}
                    <span class="badge preset-tonal-surface text-xs">Skipped</span>
                  {:else if item.status === "unresolved"}
                    <span class="badge preset-filled-warning-500 text-xs">Unresolved</span>
                  {:else if item.status === "failed"}
                    <span class="badge preset-filled-error-500 text-xs">Failed</span>
                  {:else}
                    <span class="badge preset-tonal-primary text-xs">Ready</span>
                  {/if}
                </div>
              </div>

              {#if item.error}
                <p class="text-reflow text-xs font-medium text-warning-700-300" role="alert">
                  {item.error}
                </p>
              {:else if item.commitMessage && (item.status === "added" || item.status === "skipped")}
                <p class="text-xs text-surface-700-300">{item.commitMessage}</p>
              {/if}

              <div class="flex flex-wrap items-center gap-2 pt-1">
                {#if item.library_status && (item.status === "resolved" || item.status === "failed")}
                  <label class="inline-flex min-h-9 cursor-pointer items-center gap-1.5 text-xs text-surface-800-200">
                    <input
                      type="checkbox"
                      class="checkbox"
                      data-batch-skip-toggle={item.isbn}
                      checked={item.skipIfInLibrary}
                      onchange={(event) => {
                        const checked = event.currentTarget.checked;
                        updateQueueItem(item.isbn, (entry) => ({
                          ...entry,
                          skipIfInLibrary: checked,
                        }));
                      }}
                    />
                    <span>Skip (already in library)</span>
                  </label>
                {/if}

                {#if item.status === "unresolved"}
                  <button
                    type="button"
                    data-batch-retry-resolve={item.isbn}
                    class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                    onclick={() => startResolveItem(item.isbn)}
                  >
                    <RotateCcw size={14} />
                    Retry lookup
                  </button>
                {:else if item.status === "failed"}
                  <button
                    type="button"
                    data-batch-retry-commit={item.isbn}
                    class="btn btn-sm btn-reflow min-h-9 preset-tonal-secondary"
                    disabled={committing}
                    onclick={() => void commitSelectedItems([item])}
                  >
                    <RotateCcw size={14} />
                    Retry save
                  </button>
                {/if}

                <button
                  type="button"
                  data-batch-remove={item.isbn}
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                  aria-label={`Remove ${item.title || `ISBN ${item.isbn}`} from queue`}
                  onclick={() => removeItem(item.isbn)}
                >
                  <X size={14} />
                  Remove
                </button>
              </div>
            </div>
          </li>
        {/each}
      </ul>

      <div class="flex flex-wrap items-center justify-between gap-3 border-t border-surface-300-700/70 pt-3">
        <p class="text-xs text-surface-700-300">
          {#if defaults.destination === "shortlist"}
            Ready books will be shortlisted with your pre-fill defaults.
          {:else}
            Ready books will be marked as Read with your pre-fill defaults.
          {/if}
        </p>
        <button
          type="button"
          data-batch-commit-btn
          class="btn btn-reflow min-h-11 preset-filled-primary-500"
          disabled={committing || committableItems.length === 0}
          aria-busy={committing}
          onclick={() => void commitSelectedItems(committableItems)}
        >
          {#if committing}
            <RefreshCw size={16} class="animate-spin motion-reduce:animate-none" />
            Saving batch…
          {:else if defaults.destination === "shortlist"}
            <Bookmark size={16} />
            {#if activeCommitCount > 0}
              Add {activeCommitCount} {activeCommitCount === 1 ? "book" : "books"} to Shortlist
            {:else}
              Apply queue ({committableItems.length})
            {/if}
          {:else}
            <BookCheck size={16} />
            {#if activeCommitCount > 0}
              Mark {activeCommitCount} {activeCommitCount === 1 ? "book" : "books"} Read
            {:else}
              Apply queue ({committableItems.length})
            {/if}
          {/if}
        </button>
      </div>
    </div>
  {:else}
    <p class="rounded-container bg-surface-500/10 p-4 text-sm text-surface-700-300">
      No ISBNs staged yet. Scan a stack with your camera, scan with a USB barcode reader, or paste ISBNs above.
    </p>
  {/if}
</div>
